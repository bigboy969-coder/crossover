"""SportyBet adapter against a FAKE SportyBet (httpx.MockTransport). No test calls sportybet.com.

The fake answers follow the shapes in the project brief:
  GET  /api/{region}/orders/share/{code} -> {"bizCode": 10000, "data": {shareCode, deadline,
                                             outcomes: [...], unavailableOutcomes: [...]}}
  POST /api/{region}/orders/share         -> same envelope with the new shareCode
  GET  /api/{region}/factsCenter/pcEvents -> events nested somewhere in "data"
"""
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import main
from app.adapters import LIVE_ADAPTERS, build_registry, get_adapter
from app.adapters.fake import FakeCompany
from app.adapters.sportybet_adapter import SportyBetAdapter, SportyBetError
from app.companies import get_company
from app.config import settings
from app.picks import CodeExpired, CodeNotFound, Pick, Reason, UnsupportedPicks

from .conftest import TOLERANCE

BASE = "https://sportybet.test"
NOW = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
KICKOFF = NOW + timedelta(days=1)


def ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def share_outcome(home="Manchester United", away="Liverpool", market="1", spec="", outcome="1",
                  odds="2.10", desc="1X2", selected="Home", active=1, kickoff=KICKOFF):
    return {"eventId": "sr:match:111", "homeTeamName": home, "awayTeamName": away,
            "estimateStartTime": ms(kickoff), "marketId": market, "specifier": spec,
            "outcomeId": outcome, "odds": odds, "marketDesc": desc, "selectedOutcome": selected,
            "isActive": active}


def event(eid, home, away, kickoff, ou_under_active=1, with_ou=True):
    markets = [{"id": "1", "specifier": "", "outcomes": [
        {"id": "1", "odds": "2.05", "isActive": 1},
        {"id": "2", "odds": "3.30", "isActive": 1},
        {"id": "3", "odds": "3.40", "isActive": 1}]}]
    if with_ou:
        markets.append({"id": "18", "specifier": "total=2.5", "outcomes": [
            {"id": "12", "odds": "1.90", "isActive": 1},
            {"id": "13", "odds": "1.95", "isActive": ou_under_active}]})
    return {"eventId": eid, "homeTeamName": home, "awayTeamName": away,
            "estimateStartTime": ms(kickoff), "markets": markets}


class FakeSportyBet:
    def __init__(self):
        self.shares: dict[tuple[str, str], dict] = {}   # (region, code) -> data
        self.events = [
            event("sr:match:111", "Manchester United", "Liverpool", KICKOFF),
            event("sr:match:222", "Arsenal", "Tottenham Hotspur", KICKOFF + timedelta(hours=2),
                  ou_under_active=0),
            event("sr:match:333", "Chelsea", "Everton", KICKOFF + timedelta(days=1), with_ou=False),
        ]
        self.posted: list[dict] = []
        self.post_unavailable: list[dict] = []
        self.status_queue: list[int] = []  # force these HTTP statuses first (e.g. 429)
        self.calls: list[tuple[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path))
        if self.status_queue:
            status = self.status_queue.pop(0)
            return httpx.Response(status, headers={"Retry-After": "1"}, json={})
        parts = request.url.path.strip("/").split("/")  # api, region, ...
        region = parts[1]
        if request.method == "GET" and parts[2:4] == ["orders", "share"]:
            data = self.shares.get((region, parts[4]))
            if data is None:
                return httpx.Response(200, json={"bizCode": 4200, "message": "Invalid code", "data": None})
            return httpx.Response(200, json={"bizCode": 10000, "message": "0#0", "data": data})
        if request.method == "POST" and parts[2:4] == ["orders", "share"]:
            body = __import__("json").loads(request.content)
            self.posted.append(body)
            return httpx.Response(200, json={"bizCode": 10000, "data": {
                "shareCode": "NEWCD1", "shareURL": "https://sportybet.test/?shareCode=NEWCD1",
                "deadline": ms(KICKOFF), "outcomes": [], "unavailableOutcomes": self.post_unavailable}})
        if parts[2:4] == ["factsCenter", "pcEvents"]:
            assert dict(request.url.params) == {"sportId": "sr:sport:1", "marketId": "1,18"}
            return httpx.Response(200, json={"bizCode": 10000, "data": [
                {"name": "Premier League", "tournaments": [{"events": self.events}]}]})
        return httpx.Response(404, json={})

    def count(self, method, suffix):
        return sum(1 for m, p in self.calls if m == method and p.endswith(suffix))


class Clock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def sb():
    return FakeSportyBet()


def make(sb, regions=("tz",), clock=None, waits=None):
    http = httpx.Client(base_url=BASE, transport=httpx.MockTransport(sb.handler))
    return SportyBetAdapter(get_company("sportybet"), list(regions), BASE, http=http,
                            now=clock or Clock(), sleep=(waits.append if waits is not None else lambda s: None))


def add_share(sb, code="W5EGLZ", region="tz", outcomes=None, unavailable=None, deadline=KICKOFF):
    sb.shares[(region, code)] = {
        "shareCode": code, "shareURL": f"https://sportybet.test/?shareCode={code}",
        "deadline": ms(deadline),
        "outcomes": outcomes if outcomes is not None else [
            share_outcome(),
            share_outcome(home="Arsenal", away="Tottenham Hotspur", market="18", spec="total=2.5",
                          outcome="12", odds="1.85", desc="Over/Under", selected="Over 2.5",
                          kickoff=KICKOFF + timedelta(hours=2)),
        ],
        "unavailableOutcomes": unavailable or [],
    }


# ---- read_code ------------------------------------------------------------------------

def test_read_code_turns_outcomes_into_picks(sb):
    add_share(sb)
    picks = make(sb).read_code(" w5eglz ")
    assert picks == [
        Pick("Manchester United", "Liverpool", KICKOFF, "1X2", "HOME", 2.10),
        Pick("Arsenal", "Tottenham Hotspur", KICKOFF + timedelta(hours=2), "OU_2.5", "OVER", 1.85),
    ]


def test_read_code_text_fallback_when_ids_are_missing(sb):
    o = share_outcome(selected="Draw")
    for k in ("marketId", "outcomeId", "specifier"):
        o.pop(k)
    u = share_outcome(desc="Over/Under 2.5", selected="Under")
    for k in ("marketId", "outcomeId", "specifier"):
        u.pop(k)
    add_share(sb, outcomes=[o, u])
    picks = make(sb).read_code("W5EGLZ")
    assert [(p.market, p.outcome) for p in picks] == [("1X2", "DRAW"), ("OU_2.5", "UNDER")]


def test_unknown_code(sb):
    with pytest.raises(CodeNotFound, match="no booking code"):
        make(sb).read_code("NOPE12")


def test_code_that_doesnt_look_like_a_code(sb):
    with pytest.raises(CodeNotFound, match="doesn't look like"):
        make(sb).read_code("abc/../x")
    assert sb.calls == []  # nothing sent


def test_region_fallback_tz_then_ng(sb):
    add_share(sb, region="ng")
    adapter = make(sb, regions=("tz", "ng"))
    assert len(adapter.read_code("W5EGLZ")) == 2
    assert [p for _, p in sb.calls] == ["/api/tz/orders/share/W5EGLZ", "/api/ng/orders/share/W5EGLZ"]


def test_expired_code(sb):
    add_share(sb, deadline=NOW - timedelta(minutes=1))
    with pytest.raises(CodeExpired, match="has expired"):
        make(sb).read_code("W5EGLZ")


def test_started_or_suspended_picks_are_reported(sb):
    add_share(sb, unavailable=[share_outcome(home="Chelsea", away="Everton")])
    with pytest.raises(CodeExpired, match="1 of 3 picks .* Chelsea v Everton"):
        make(sb).read_code("W5EGLZ")
    add_share(sb, code="SUSP01", outcomes=[share_outcome(active=0)])
    with pytest.raises(CodeExpired, match="no longer available"):
        make(sb).read_code("SUSP01")


def test_unsupported_markets_are_refused_not_guessed(sb):
    btts = share_outcome(market="29", outcome="74", desc="GG/NG", selected="Yes")
    add_share(sb, outcomes=[share_outcome(), btts])
    with pytest.raises(UnsupportedPicks, match="GG/NG"):
        make(sb).read_code("W5EGLZ")


# ---- errors and rate limiting ---------------------------------------------------------

def test_429_waits_and_retries_once(sb):
    add_share(sb)
    sb.status_queue = [429]
    waits = []
    assert make(sb, waits=waits).read_code("W5EGLZ")
    assert waits == [1.0]
    assert sb.count("GET", "/W5EGLZ") == 2


def test_two_429s_give_a_clear_error(sb):
    sb.status_queue = [429, 429]
    with pytest.raises(SportyBetError, match="slow down"):
        make(sb).read_code("W5EGLZ")


def test_server_error(sb):
    sb.status_queue = [502]
    with pytest.raises(SportyBetError, match="having problems"):
        make(sb).read_code("W5EGLZ")


def test_network_failure():
    def boom(request):
        raise httpx.ConnectError("refused", request=request)

    http = httpx.Client(base_url=BASE, transport=httpx.MockTransport(boom))
    adapter = SportyBetAdapter(get_company("sportybet"), ["tz"], BASE, http=http, now=Clock())
    with pytest.raises(SportyBetError, match="Couldn't connect"):
        adapter.read_code("W5EGLZ")


def test_timeout():
    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    http = httpx.Client(base_url=BASE, transport=httpx.MockTransport(slow))
    adapter = SportyBetAdapter(get_company("sportybet"), ["tz"], BASE, http=http, now=Clock())
    with pytest.raises(SportyBetError, match="didn't answer in time"):
        adapter.read_code("W5EGLZ")


# ---- find_pick ------------------------------------------------------------------------

def demo_pick(home, away, kickoff, market="1X2", outcome="HOME"):
    return Pick(home, away, kickoff, market, outcome, 2.0)


def test_find_pick_uses_aliases_tolerance_and_real_odds(sb, names):
    adapter = make(sb)
    found = adapter.find_pick(demo_pick("Man Utd", "Liverpool", KICKOFF + timedelta(minutes=3)),
                              names, TOLERANCE)
    assert found == Pick("Manchester United", "Liverpool", KICKOFF, "1X2", "HOME", 2.05)
    over = adapter.find_pick(demo_pick("Arsenal", "Spurs", KICKOFF + timedelta(hours=2), "OU_2.5", "OVER"),
                             names, TOLERANCE)
    assert over.odds == 1.90


def test_find_pick_reasons(sb, names):
    adapter = make(sb)
    assert adapter.find_pick(demo_pick("Simba", "Yanga", KICKOFF), names, TOLERANCE) \
        is Reason.MATCH_NOT_OFFERED
    # suspended outcome
    under = demo_pick("Arsenal", "Spurs", KICKOFF + timedelta(hours=2), "OU_2.5", "UNDER")
    assert adapter.find_pick(under, names, TOLERANCE) is Reason.MARKET_NOT_OFFERED
    # market not listed on this event
    ou = demo_pick("Chelsea", "Everton", KICKOFF + timedelta(days=1), "OU_2.5", "OVER")
    assert adapter.find_pick(ou, names, TOLERANCE) is Reason.MARKET_NOT_OFFERED
    # BTTS isn't mapped for SportyBet (IDs unconfirmed): never guessed
    btts = demo_pick("Man Utd", "Liverpool", KICKOFF, "BTTS", "YES")
    assert adapter.find_pick(btts, names, TOLERANCE) is Reason.MARKET_NOT_OFFERED


def test_event_list_is_cached(sb, names):
    clock = Clock()
    adapter = make(sb, clock=clock)
    for _ in range(3):
        adapter.find_pick(demo_pick("Man Utd", "Liverpool", KICKOFF), names, TOLERANCE)
    assert sb.count("GET", "/pcEvents") == 1
    clock.t += timedelta(minutes=11)
    adapter.find_pick(demo_pick("Man Utd", "Liverpool", KICKOFF), names, TOLERANCE)
    assert sb.count("GET", "/pcEvents") == 2


# ---- build_code -----------------------------------------------------------------------

def test_build_code_posts_sportradar_selections(sb, names):
    adapter = make(sb)
    picks = [
        adapter.find_pick(demo_pick("Man Utd", "Liverpool", KICKOFF), names, TOLERANCE),
        adapter.find_pick(demo_pick("Arsenal", "Spurs", KICKOFF + timedelta(hours=2), "OU_2.5", "OVER"),
                          names, TOLERANCE),
    ]
    assert adapter.write_code(picks) == "NEWCD1"
    assert sb.posted == [{"selections": [
        {"eventId": "sr:match:111", "marketId": "1", "outcomeId": "1"},
        {"eventId": "sr:match:222", "marketId": "18", "outcomeId": "12", "specifier": "total=2.5"},
    ]}]
    assert sb.calls[-1] == ("POST", "/api/tz/orders/share")


def test_build_code_reports_picks_suspended_meanwhile(sb, names):
    adapter = make(sb)
    pick = adapter.find_pick(demo_pick("Man Utd", "Liverpool", KICKOFF), names, TOLERANCE)
    sb.post_unavailable = [share_outcome()]
    with pytest.raises(ValueError, match="suspended .* Manchester United v Liverpool"):
        adapter.build_code([pick])


def test_build_code_rejects_unknown_or_empty(sb):
    adapter = make(sb)
    with pytest.raises(ValueError):
        adapter.build_code([])
    with pytest.raises(ValueError, match="not offered"):
        adapter.build_code([Pick("Nobody", "Noone", KICKOFF, "1X2", "HOME", 2.0)])
    assert sb.count("POST", "/orders/share") == 0


# ---- switched off by default ------------------------------------------------------------

def test_sportybet_is_off_by_default():
    assert settings.sportybet_enabled is False
    assert isinstance(get_adapter("sportybet"), FakeCompany)
    assert LIVE_ADAPTERS["sportybet"](get_company("sportybet")) is None


def test_switching_it_on_uses_the_real_adapter(monkeypatch):
    monkeypatch.setattr(settings, "sportybet_enabled", True)
    registry = build_registry(None)  # building makes no network calls
    assert isinstance(registry["sportybet"], SportyBetAdapter)
    assert registry["sportybet"].has_real_odds is True
    assert registry["sportybet"].demo_codes() == []
    assert isinstance(registry["betpawa"], FakeCompany)


# ---- API --------------------------------------------------------------------------------

def patch_sportybet(monkeypatch, adapter):
    real = main.get_adapter
    monkeypatch.setattr(main, "get_adapter", lambda cid: adapter if cid == "sportybet" else real(cid))


def test_api_convert_real_sportybet_code(client, monkeypatch, sb):
    add_share(sb, outcomes=[share_outcome(kickoff=datetime.now(timezone.utc) + timedelta(days=1))],
              deadline=datetime.now(timezone.utc) + timedelta(days=1))
    patch_sportybet(monkeypatch, make(sb, clock=lambda: datetime.now(timezone.utc)))
    r = client.post("/api/convert", json={"code": "W5EGLZ", "source": "sportybet", "target": "betpawa"})
    assert r.status_code == 200, r.text
    assert r.json()["source"]["has_real_odds"] is True
    assert len(r.json()["matched"]) + len(r.json()["unmatched"]) == 1


def test_api_errors(client, monkeypatch, sb):
    patch_sportybet(monkeypatch, make(sb))
    body = {"code": "W5EGLZ", "source": "sportybet", "target": "betpawa"}
    sb.status_queue = [429, 429]
    r = client.post("/api/convert", json=body)
    assert r.status_code == 503 and "slow down" in r.json()["detail"]

    add_share(sb, outcomes=[share_outcome(market="29", outcome="74", desc="GG/NG")])
    r = client.post("/api/convert", json=body)
    assert r.status_code == 422 and "can't convert yet" in r.json()["detail"]

    r = client.post("/api/convert", json={**body, "code": "NOPE12"})
    assert r.status_code == 404
