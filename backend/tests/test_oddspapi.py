"""OddsPapi client, hybrid adapter, registry and endpoints, against a FAKE OddsPapi server.

The fake server (httpx.MockTransport) answers in the shape OddsPapi v4 documents:
  /v4/odds-by-tournaments -> fixtures with startTime + bookmakerOdds, no team names
  /v4/fixtures            -> fixtures with participant1Name / participant2Name etc.
  /v4/markets             -> market catalog (numeric market and outcome IDs)
No test here touches the internet.
"""
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import main
from app.adapters import build_registry, get_adapter
from app.adapters.fake import FakeCompany
from app.adapters.oddspapi_adapter import OddsPapiAdapter
from app.companies import get_company
from app.oddspapi import (BASE_URL, BOOKMAKER_SLUGS, MemoryBudget, OddsPapiClient, OddsPapiError, parse_odds,
                          parse_time)
from app.picks import CodeExpired, CodeNotFound, Pick, Reason

from .conftest import TOLERANCE

KEY = "test-secret-key-123"
NOW = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
OU25 = "1010"  # made-up market ID for "Over Under Full Time" at 2.5, served by /markets below


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def price(p, active=True):
    return {"players": {"0": {"price": p, "active": active, "limit": 500}}}


def bookmaker_odds(btts=True):
    markets = {
        "101": {"outcomes": {"101": price(2.15), "102": price(3.35), "103": price(3.20)}},
        OU25: {"outcomes": {"1010": price(1.80), "1011": price(2.00, active=False)}},
        "999": {"outcomes": {"1": price(9.99)}},  # a market Crossover doesn't support
    }
    if btts:
        markets["104"] = {"outcomes": {"104": price(1.72), "105": price(2.05)}}
    return {"bookmakerIsActive": True, "suspended": False, "markets": markets}


class FakeOddsPapi:
    """Pretends to be api.oddspapi.io for one test. Counts the calls it receives."""

    def __init__(self, kickoff: datetime = NOW + timedelta(days=1), bad_slugs=(), status=200,
                 body=None, empty_slugs=(), account_bookmakers=None):
        self.kickoff = kickoff
        self.bad_slugs = set(bad_slugs)
        self.empty_slugs = set(empty_slugs)
        self.account_bookmakers = account_bookmakers  # None -> /account answers 404
        self.status, self.body = status, body
        self.calls: list[tuple[str, dict]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v4")
        params = dict(request.url.params)
        self.calls.append((path, params))
        if self.status != 200:
            return httpx.Response(self.status, json=self.body or {})
        if params.get("apiKey") != KEY:
            return httpx.Response(401, json={"error": {"code": "INVALID_API_KEY"}})
        if path == "/account":
            if self.account_bookmakers is None:
                return httpx.Response(404, json={})
            return httpx.Response(200, json={  # the shape the real /v4/account returned
                "current_subscription_id": "sub1",
                "subscriptions": [{"subscription_id": "sub1", "plan": "free", "request_limit": 250,
                                   "bookmakers": {s: {"has_live_odds": False}
                                                  for s in self.account_bookmakers}}]})
        if path == "/markets":
            return httpx.Response(200, json=[
                {"marketId": 101, "marketName": "1X2", "marketType": "1x2", "period": "fulltime",
                 "handicap": 0, "playerProp": False, "sportId": 10,
                 "outcomes": [{"outcomeId": 101, "outcomeName": "1"},
                              {"outcomeId": 102, "outcomeName": "X"},
                              {"outcomeId": 103, "outcomeName": "2"}]},
                {"marketId": 106, "marketName": "Over Under Full Time", "marketType": "totals",
                 "period": "fulltime", "handicap": 0.5, "playerProp": False, "sportId": 10,
                 "outcomes": [{"outcomeId": 106, "outcomeName": "Over"},
                              {"outcomeId": 107, "outcomeName": "Under"}]},
                {"marketId": int(OU25), "marketName": "Over Under Full Time", "marketType": "totals",
                 "period": "fulltime", "handicap": 2.5, "playerProp": False, "sportId": 10,
                 "outcomes": [{"outcomeId": 1010, "outcomeName": "Over"},
                              {"outcomeId": 1011, "outcomeName": "Under"}]},
            ])
        if path == "/fixtures":
            return httpx.Response(200, json=[
                self._info("f1", "Manchester United", "Liverpool", self.kickoff),
                self._info("f2", "Arsenal", "Tottenham Hotspur", self.kickoff - timedelta(hours=3)),
                self._info("f3", "Chelsea", "Everton", self.kickoff + timedelta(days=1)),
                self._info("old", "Old FC", "Past United", self.kickoff - timedelta(days=30)),
            ])
        if path == "/odds-by-tournaments":
            slug = params["bookmaker"]
            if slug in self.bad_slugs:
                return httpx.Response(400, json={"error": {"code": "INVALID_BOOKMAKER",
                                                           "message": "Unknown bookmaker"}})
            if slug in self.empty_slugs:  # the message the real API sent for sportybet + 17
                return httpx.Response(404, json={"error": {"message": (
                    "No fixtures found for the specified tournament IDs and bookmaker.")}})
            k = self.kickoff
            return httpx.Response(200, json=[  # deliberately not in kickoff order
                {"fixtureId": "f3", "statusId": 0, "startTime": iso(k + timedelta(days=1)),
                 "bookmakerOdds": {slug: bookmaker_odds(btts=False)}},
                {"fixtureId": "f1", "statusId": 0, "startTime": iso(k),
                 "bookmakerOdds": {slug: bookmaker_odds()}},
                {"fixtureId": "f2", "statusId": 0, "startTime": iso(k - timedelta(hours=3)),
                 "bookmakerOdds": {slug: bookmaker_odds()}},
                {"fixtureId": "live", "statusId": 1, "startTime": iso(k),
                 "bookmakerOdds": {slug: bookmaker_odds()}},
                {"fixtureId": "old", "statusId": 0, "startTime": iso(self.kickoff - timedelta(days=30)),
                 "bookmakerOdds": {slug: bookmaker_odds()}},
            ])
        return httpx.Response(404, json={})

    @staticmethod
    def _info(fid, home, away, kickoff):
        return {"fixtureId": fid, "participant1Name": home, "participant2Name": away,
                "startTime": iso(kickoff), "statusId": 0, "tournamentName": "Premier League",
                "categoryName": "England"}

    def count(self, path: str) -> int:
        return sum(1 for p, _ in self.calls if p == path)


class Clock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


def make_client(server: FakeOddsPapi, budget=None, clock=None, ttl=300, ids=(17,)) -> OddsPapiClient:
    http = httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(server.handler))
    return OddsPapiClient(KEY, list(ids), ttl, budget or MemoryBudget(250), http=http,
                          now=clock or Clock(), sleep=lambda s: None)


# ---- client ---------------------------------------------------------------------------

def test_fixtures_get_names_odds_and_are_sorted():
    server = FakeOddsPapi()
    fixtures = make_client(server).fixtures_for("betway")

    # live ("live") and past ("old") fixtures are skipped; the rest sorted by kickoff
    assert [f.fixture_id for f in fixtures] == ["f2", "f1", "f3"]
    f1 = fixtures[1]
    assert (f1.home, f1.away) == ("Manchester United", "Liverpool")
    assert (f1.tournament, f1.category) == ("Premier League", "England")
    assert f1.kickoff == server.kickoff
    assert f1.odds == {
        ("1X2", "HOME"): 2.15, ("1X2", "DRAW"): 3.35, ("1X2", "AWAY"): 3.20,
        ("OU_2.5", "OVER"): 1.80,               # UNDER is inactive -> not offered
        ("BTTS", "YES"): 1.72, ("BTTS", "NO"): 2.05,
    }
    assert ("BTTS", "YES") not in fixtures[2].odds  # f3 has no BTTS market
    # documented parameters
    _, odds_params = next(c for c in server.calls if c[0] == "/odds-by-tournaments")
    assert odds_params["tournamentIds"] == "17" and odds_params["bookmaker"] == "betway"


def test_cache_reuses_odds_until_ttl():
    server, clock = FakeOddsPapi(), Clock()
    client = make_client(server, clock=clock, ttl=300)
    client.fixtures_for("betway")
    client.fixtures_for("betway")
    assert server.count("/odds-by-tournaments") == 1

    clock.t += timedelta(seconds=301)
    client.fixtures_for("betway")
    assert server.count("/odds-by-tournaments") == 2
    assert server.count("/fixtures") == 1   # names are cached for hours
    assert server.count("/markets") == 1    # market list about once a day


def test_leagues_are_sent_five_per_request():
    server = FakeOddsPapi()
    make_client(server, ids=[2436, 17, 8, 23, 35, 34, 1054]).fixtures_for("betway")
    batches = [p["tournamentIds"] for path, p in server.calls if path == "/odds-by-tournaments"]
    assert batches == ["2436,17,8,23,35", "34,1054"]


def test_names_come_from_one_call_for_all_leagues():
    server = FakeOddsPapi()
    make_client(server, ids=list(range(1, 14))).fixtures_for("betway")  # 13 leagues
    names_calls = [p for path, p in server.calls if path == "/fixtures"]
    assert len(names_calls) == 1
    p = names_calls[0]
    assert p["sportId"] == "10" and p["statusId"] == "0"
    gap = parse_time(p["to"]) - parse_time(p["from"])
    assert timedelta(days=1) < gap < timedelta(days=10)  # OddsPapi's limit for sportId + from/to


def test_far_future_games_without_names_do_not_refetch_names():
    """A game beyond the 9-day names window has no names yet: skip it, don't spend quota."""
    server, clock = FakeOddsPapi(), Clock()
    far = {"fixtureId": "far", "statusId": 0, "startTime": iso(NOW + timedelta(days=20)),
           "bookmakerOdds": {"betway": bookmaker_odds()}}
    original = server.handler

    def handler(request):
        res = original(request)
        if request.url.path.endswith("/odds-by-tournaments"):
            return httpx.Response(200, json=res.json() + [far])
        return res

    server.handler = handler
    client = make_client(server, clock=clock)
    assert "far" not in [f.fixture_id for f in client.fixtures_for("betway")]
    clock.t += timedelta(seconds=301)
    client.fixtures_for("betway")
    assert server.count("/fixtures") == 1


def _with_429s(server, times, retry_after="0"):
    """Wrap a fake server so its first `times` odds calls answer 429 Too Many Requests."""
    original, left = server.handler, {"n": times}

    def handler(request):
        if request.url.path.endswith("/odds-by-tournaments") and left["n"] > 0:
            left["n"] -= 1
            server.calls.append(("/odds-by-tournaments", dict(request.url.params)))
            return httpx.Response(429, headers={"Retry-After": retry_after},
                                  json={"error": {"code": "TOO_MANY_REQUESTS",
                                                  "message": "Please wait 1 second"}})
        return original(request)

    server.handler = handler
    return server


def test_429_waits_and_retries_once():
    server = _with_429s(FakeOddsPapi(), times=1, retry_after="1")
    waits = []
    http = httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(server.handler))
    client = OddsPapiClient(KEY, [17], 300, MemoryBudget(250), http=http, now=Clock(),
                            sleep=waits.append)
    assert client.fixtures_for("betway")
    assert server.count("/odds-by-tournaments") == 2  # the 429, then the retry
    assert 1.0 in waits                                # honoured Retry-After
    assert all(w > 0 for w in waits)


def test_two_429s_give_a_clear_error():
    server = _with_429s(FakeOddsPapi(), times=2)
    with pytest.raises(OddsPapiError, match="slow down: Please wait 1 second"):
        make_client(server).fixtures_for("betway")


def test_calls_are_spaced_out():
    server, waits = FakeOddsPapi(), []
    http = httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(server.handler))
    client = OddsPapiClient(KEY, [1, 2, 3, 4, 5, 6], 300, MemoryBudget(250), http=http,
                            now=Clock(), sleep=waits.append)
    client.fixtures_for("betway")  # markets, odds x2, names: 4 calls back to back
    assert len(waits) == 3 and all(w >= 1.0 for w in waits)


def test_cache_ttl_is_read_from_env_file(tmp_path, monkeypatch):
    from app.config import Settings
    monkeypatch.delenv("CROSSOVER_ODDSPAPI_CACHE_TTL", raising=False)
    env = tmp_path / ".env"
    env.write_text("CROSSOVER_ODDSPAPI_KEY = abc\nCROSSOVER_ODDSPAPI_CACHE_TTL=21600\n")
    assert Settings(_env_file=env).oddspapi_cache_ttl == 21600
    assert Settings(_env_file=tmp_path / "missing.env").oddspapi_cache_ttl == 300  # default


def test_client_gets_the_configured_cache_ttl(monkeypatch):
    import app.adapters as adapters
    monkeypatch.setattr(adapters.settings, "oddspapi_key", "abc")
    monkeypatch.setattr(adapters.settings, "oddspapi_cache_ttl", 21600)
    monkeypatch.setattr(OddsPapiClient, "restrict_to_plan", lambda self: None)  # no network
    client = adapters.make_oddspapi_client()
    assert client.cache_ttl == timedelta(seconds=21600)


def test_tournament_id_setting_keeps_all_ids():
    from app.config import Settings
    s = Settings(oddspapi_tournament_ids="2436, 17,8,23,35,34,1054,7,17")
    assert s.oddspapi_tournament_id_list == [2436, 17, 8, 23, 35, 34, 1054, 7]


def test_names_and_markets_are_shared_between_companies():
    server = FakeOddsPapi()
    client = make_client(server)
    client.fixtures_for("betway")
    client.fixtures_for("1xbet")
    assert server.count("/odds-by-tournaments") == 2
    assert server.count("/fixtures") == 1
    assert server.count("/markets") == 1


def test_bookmaker_slug_fallback_is_remembered():
    """A company can list several slugs; a rejected one is skipped and the working one kept."""
    server = FakeOddsPapi(bad_slugs={"betpawa.tz"})
    clock = Clock()
    client = make_client(server, clock=clock)
    client.slugs["betpawa"] = ["betpawa.tz", "betpawa.cm"]
    assert client.fixtures_for("betpawa")
    assert client.resolved_slug["betpawa"] == "betpawa.cm"
    assert client.bookmaker_for("betpawa") == "betpawa.cm"

    clock.t += timedelta(minutes=10)
    client.fixtures_for("betpawa")
    tried = [p["bookmaker"] for path, p in server.calls if path == "/odds-by-tournaments"]
    assert tried == ["betpawa.tz", "betpawa.cm", "betpawa.cm"]


def test_no_fixtures_found_is_an_empty_list_not_an_error(names):
    server = FakeOddsPapi(bad_slugs={"betpawa.tz"}, empty_slugs={"betpawa.cm"})
    client = make_client(server)
    client.slugs["betpawa"] = ["betpawa.tz", "betpawa.cm"]
    assert client.fixtures_for("betpawa") == []
    assert client.resolved_slug["betpawa"] == "betpawa.cm"  # valid slug, just nothing listed
    assert client.fixtures_for("betpawa") == []             # cached: no new request
    assert server.count("/odds-by-tournaments") == 2         # .tz rejected once, .cm once

    adapter = OddsPapiAdapter(get_company("betpawa"), client, "BPW", now=Clock())
    pick = Pick("Man Utd", "Liverpool", server.kickoff, "1X2", "HOME", 2.0)
    assert adapter.find_pick(pick, names, TOLERANCE) is Reason.MATCH_NOT_OFFERED


def test_bad_key_gives_safe_error():
    server = FakeOddsPapi(status=401, body={"error": {"code": "INVALID_API_KEY"}})
    with pytest.raises(OddsPapiError) as err:
        make_client(server).fixtures_for("betway")
    assert "rejected the API key" in str(err.value)
    assert KEY not in str(err.value)


def test_error_text_never_contains_the_key():
    server = FakeOddsPapi(status=500, body={"error": {"message": f"bad request apiKey={KEY}"}})
    with pytest.raises(OddsPapiError) as err:
        make_client(server).fixtures_for("betway")
    assert KEY not in str(err.value) and "***" in str(err.value)
    assert KEY not in repr(make_client(server))


def test_network_failure_gives_clear_error():
    def boom(request):
        raise httpx.ConnectError("connection refused", request=request)

    http = httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(boom))
    client = OddsPapiClient(KEY, [17], 300, MemoryBudget(250), http=http, now=Clock(),
                            sleep=lambda s: None)
    with pytest.raises(OddsPapiError, match="Couldn't connect"):
        client.fixtures_for("betway")


def test_monthly_budget_stops_calls_and_serves_cached_odds():
    server, clock = FakeOddsPapi(), Clock()
    budget = MemoryBudget(3)  # exactly enough for markets + odds + names once
    client = make_client(server, budget=budget, clock=clock)
    first = client.fixtures_for("betway")
    assert budget.used == 3

    clock.t += timedelta(minutes=10)  # cache expired, but the budget is used up
    assert client.fixtures_for("betway") == first  # stale odds rather than nothing
    assert len(server.calls) == 3                     # no new requests went out

    with pytest.raises(OddsPapiError, match="monthly OddsPapi request limit"):
        client.fixtures_for("1xbet")  # nothing cached for this company


def test_no_leagues_configured():
    client = OddsPapiClient(KEY, [], 300, MemoryBudget(250), now=Clock(), sleep=lambda s: None)
    with pytest.raises(OddsPapiError, match="No leagues"):
        client.fixtures_for("betway")


def test_name_keyed_markets_are_understood_too():
    bookmaker = {"markets": {
        "1x2": {"outcomes": {"home": {"price": 2.0}, "draw": {"price": 3.1}, "away": {"price": 3.6}}},
        "btts": {"outcomes": {"yes": {"price": 1.8}, "no": {"price": 1.9}}},
        "over_under_2.5": {"outcomes": {"over": {"price": 1.7}, "under": {"price": 2.1}}},
    }}
    odds = parse_odds(bookmaker, {})
    assert odds[("1X2", "DRAW")] == 3.1
    assert odds[("BTTS", "NO")] == 1.9
    assert odds[("OU_2.5", "UNDER")] == 2.1


def test_parse_time_accepts_iso_and_unix():
    assert parse_time("2026-04-13T19:00:00.000Z") == datetime(2026, 4, 13, 19, tzinfo=timezone.utc)
    assert parse_time(1767225600) == datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert parse_time("not a date") is None


# ---- hybrid adapter --------------------------------------------------------------------

@pytest.fixture
def real_betway():
    server = FakeOddsPapi()
    return OddsPapiAdapter(get_company("betway"), make_client(server), "BWY", now=Clock()), server


def demo_pick(home, away, kickoff, market="1X2", outcome="HOME", odds=2.0):
    return Pick(home, away, kickoff, market, outcome, odds)


def test_adapter_finds_real_odds_using_aliases_and_tolerance(real_betway, names):
    adapter, server = real_betway
    pick = demo_pick("Man Utd", "Liverpool", server.kickoff - timedelta(minutes=3))
    found = adapter.find_pick(pick, names, TOLERANCE)
    assert found == Pick("Manchester United", "Liverpool", server.kickoff, "1X2", "HOME", 2.15)


def test_adapter_reasons(real_betway, names):
    adapter, server = real_betway
    k = server.kickoff
    assert adapter.find_pick(demo_pick("Simba", "Yanga", k), names, TOLERANCE) \
        is Reason.MATCH_NOT_OFFERED
    chelsea_btts = demo_pick("Chelsea", "Everton", k + timedelta(days=1), "BTTS", "YES")
    assert adapter.find_pick(chelsea_btts, names, TOLERANCE) is Reason.MARKET_NOT_OFFERED
    spurs_under = demo_pick("Arsenal", "Spurs", k - timedelta(hours=3), "OU_2.5", "UNDER")
    assert adapter.find_pick(spurs_under, names, TOLERANCE) is Reason.MARKET_NOT_OFFERED


def test_adapter_codes_are_local(real_betway, names):
    adapter, server = real_betway
    found = adapter.find_pick(demo_pick("Man Utd", "Liverpool", server.kickoff), names, TOLERANCE)
    code = adapter.build_code([found])
    assert code.startswith("BWY-")
    assert adapter.read_code(code.lower()) == [found]
    assert adapter.demo_codes() == []
    assert adapter.has_real_odds is True
    with pytest.raises(CodeNotFound, match="only codes Crossover made"):
        adapter.read_code("BWY-NOPE99")
    with pytest.raises(ValueError):
        adapter.build_code([])


def test_adapter_code_expires_at_first_kickoff(names):
    server, clock = FakeOddsPapi(), Clock()
    adapter = OddsPapiAdapter(get_company("betway"), make_client(server, clock=clock), "BWY",
                              now=clock)
    found = adapter.find_pick(demo_pick("Man Utd", "Liverpool", server.kickoff), names, TOLERANCE)
    code = adapter.build_code([found])
    clock.t = server.kickoff
    with pytest.raises(CodeExpired):
        adapter.read_code(code)


# ---- registry --------------------------------------------------------------------------

def test_no_key_means_every_company_is_demo():
    assert all(isinstance(get_adapter(c), FakeCompany) for c in
               ("sportybet", "betpawa", "1xbet", "betway", "betika", "kingbet"))
    assert main.get_adapter("sportybet").has_real_odds is False


def test_only_slugs_that_returned_fixtures_are_mapped():
    assert BOOKMAKER_SLUGS == {
        "betpawa": ["betpawa.cm"], "1xbet": ["1xbet"], "betway": ["betway"], "betika": ["betika"],
        "22bet": ["22bet"], "mozzartbet": ["mozzartbet"], "melbet": ["melbet"],
    }
    for dead in ("sportybet", "meridianbet", "premierbet", "parimatch", "linebet"):
        assert dead not in BOOKMAKER_SLUGS


def test_plan_check_keeps_only_slugs_on_the_plan():
    """Like the real plan: betpawa.cm (not .tz), no meridianbet/premierbet/parimatch."""
    server = FakeOddsPapi(account_bookmakers={"betpawa.cm", "1xbet", "betway", "betika", "melbet"})
    client = make_client(server)
    assert client.restrict_to_plan() is not None
    assert client.usable_slugs("betpawa") == ["betpawa.cm"]
    assert client.usable_slugs("meridianbet") == []
    assert client.usable_slugs("sportybet") == []
    assert server.calls[-1][0] == "/account"

    registry = build_registry(client)
    real = {cid for cid, a in registry.items() if isinstance(a, OddsPapiAdapter)}
    assert real == {"betpawa", "1xbet", "betway", "betika", "melbet"}
    for stays_demo in ("meridianbet", "premierbet", "parimatch", "sportybet", "kingbet"):
        assert isinstance(registry[stays_demo], FakeCompany)

    client.fixtures_for("betpawa")  # no wasted request on betpawa.tz
    tried = [p["bookmaker"] for path, p in server.calls if path == "/odds-by-tournaments"]
    assert tried == ["betpawa.cm"]


def test_plan_check_failure_keeps_every_mapped_slug():
    server = FakeOddsPapi()  # answers 404 for /account
    client = make_client(server)
    assert client.restrict_to_plan() is None
    assert client.usable_slugs("betpawa") == ["betpawa.cm"]
    assert client.usable_slugs("melbet") == ["melbet"]


def test_with_a_client_mapped_companies_get_real_odds():
    registry = build_registry(make_client(FakeOddsPapi()))  # no plan check: all mapped slugs
    real = {cid for cid, a in registry.items() if isinstance(a, OddsPapiAdapter)}
    assert real == {"betpawa", "1xbet", "betway", "betika", "22bet", "melbet"}
    for stays_demo in ("meridianbet", "premierbet", "parimatch"):
        assert isinstance(registry[stays_demo], FakeCompany)
    assert isinstance(registry["sportybet"], FakeCompany)
    assert isinstance(registry["kingbet"], FakeCompany)
    assert len(registry) == 24
    assert registry["betpawa"].build_code(
        [Pick("A", "B", NOW + timedelta(days=1), "1X2", "HOME", 2.0)]).startswith("BPW-")


# ---- API -------------------------------------------------------------------------------

def test_companies_report_has_real_odds(client):
    data = client.get("/api/companies").json()
    assert all(c["has_real_odds"] is False for c in data)


def test_fixtures_endpoint_demo(client):
    r = client.get("/api/fixtures/betpawa")
    assert r.status_code == 200
    body = r.json()
    assert body["source"] == "demo" and body["bookmaker"] == "betpawa"
    assert len(body["fixtures"]) == 9  # betPawa's demo list leaves out one of 10 matches
    first = body["fixtures"][0]
    assert {"fixture_id", "home", "away", "kickoff", "tournament", "category", "odds"} <= first.keys()
    assert first["odds"][0] == {"market": "1X2", "outcome": "HOME", "odds": first["odds"][0]["odds"]}
    kickoffs = [f["kickoff"] for f in body["fixtures"]]
    assert kickoffs == sorted(kickoffs)


def test_fixtures_endpoint_unknown_company(client):
    r = client.get("/api/fixtures/nope")
    assert r.status_code == 400
    assert r.json()["detail"] == "Unknown betting company “nope”."


def patch_company(monkeypatch, company_id, adapter):
    real = main.get_adapter
    monkeypatch.setattr(main, "get_adapter", lambda cid: adapter if cid == company_id else real(cid))


def test_fixtures_endpoint_real(client, monkeypatch):
    server = FakeOddsPapi(kickoff=datetime.now(timezone.utc) + timedelta(days=1))
    adapter = OddsPapiAdapter(get_company("betway"),
                              make_client(server, clock=lambda: datetime.now(timezone.utc)), "BWY")
    patch_company(monkeypatch, "betway", adapter)

    body = client.get("/api/fixtures/betway").json()
    assert body["source"] == "oddspapi" and body["bookmaker"] == "betway"
    assert [f["fixture_id"] for f in body["fixtures"]] == ["f2", "f1", "f3"]
    assert body["fixtures"][1]["tournament"] == "Premier League"
    assert body["fixtures"][1]["category"] == "England"
    sporty = next(c for c in client.get("/api/companies").json() if c["id"] == "betway")
    assert sporty["has_real_odds"] is True and sporty["demo_codes"] == []


def test_convert_demo_code_to_real_odds_company(client, monkeypatch):
    """A betPawa demo slip whose first match also appears in the (fake) real feed."""
    betpawa = get_adapter("betpawa")
    code = betpawa.demo_codes()[0]
    first = betpawa.read_code(code)[0]  # Man Utd v Liverpool, demo kickoff
    server = FakeOddsPapi(kickoff=first.kickoff)
    adapter = OddsPapiAdapter(get_company("betway"),
                              make_client(server, clock=lambda: datetime.now(timezone.utc)), "BWY")
    patch_company(monkeypatch, "betway", adapter)

    r = client.post("/api/convert", json={"code": code, "source": "betpawa", "target": "betway"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["matched"][0]["converted"]["home"] == "Manchester United"
    assert body["matched"][0]["converted"]["odds"] == 2.15
    assert body["new_code"].startswith("BWY-")
    assert body["target"]["has_real_odds"] is True


def test_convert_when_oddspapi_is_down_is_503(client, monkeypatch):
    server = FakeOddsPapi(status=500, body={"error": {"message": "boom"}})
    adapter = OddsPapiAdapter(get_company("betway"), make_client(server), "BWY")
    patch_company(monkeypatch, "betway", adapter)
    code = get_adapter("betpawa").demo_codes()[0]
    r = client.post("/api/convert", json={"code": code, "source": "betpawa", "target": "betway"})
    assert r.status_code == 503
    assert r.json()["detail"].startswith("Real odds are unavailable right now.")
    assert client.get("/api/fixtures/betway").status_code == 503


# ---- failure backoff, partial batches, locking ---------------------------------------

def failing_after(server, fail_batches=(), fail_all=False):
    """Make chosen odds batches (or everything) answer 500."""
    original = server.handler

    def handler(request):
        params = dict(request.url.params)
        if request.url.path.endswith("/odds-by-tournaments") and (
                fail_all or params.get("tournamentIds") in fail_batches):
            server.calls.append(("/odds-by-tournaments", params))
            return httpx.Response(500, json={"error": {"message": "boom"}})
        return original(request)

    server.handler = handler
    return server


def test_failures_are_remembered_with_growing_backoff():
    server, clock = failing_after(FakeOddsPapi(), fail_all=True), Clock()
    client = make_client(server, clock=clock)
    with pytest.raises(OddsPapiError, match="500"):
        client.fixtures_for("betway")
    assert server.count("/odds-by-tournaments") == 1

    clock.t += timedelta(seconds=30)
    with pytest.raises(OddsPapiError, match="failed recently"):
        client.fixtures_for("betway")
    assert server.count("/odds-by-tournaments") == 1          # no request: still backing off

    clock.t += timedelta(seconds=31)                           # 1 minute passed
    with pytest.raises(OddsPapiError):
        client.fixtures_for("betway")
    assert server.count("/odds-by-tournaments") == 2          # retried, failed again: 2 min now

    clock.t += timedelta(seconds=90)
    with pytest.raises(OddsPapiError, match="failed recently"):
        client.fixtures_for("betway")
    assert server.count("/odds-by-tournaments") == 2
    clock.t += timedelta(seconds=31)
    with pytest.raises(OddsPapiError):
        client.fixtures_for("betway")
    assert server.count("/odds-by-tournaments") == 3


def test_failed_batch_does_not_throw_away_the_batches_that_worked():
    server, clock = failing_after(FakeOddsPapi(), fail_batches={"6,7"}), Clock()
    client = make_client(server, clock=clock, ids=[1, 2, 3, 4, 5, 6, 7])
    fixtures = client.fixtures_for("betway")
    assert [f.fixture_id for f in fixtures] == ["f2", "f1", "f3"]   # from the batch that worked
    calls = server.count("/odds-by-tournaments")
    assert calls == 2
    client.fixtures_for("betway")                                    # batch 1 cached, batch 2 backing off
    assert server.count("/odds-by-tournaments") == calls


def test_out_of_date_odds_are_used_while_oddspapi_is_failing():
    server, clock = FakeOddsPapi(), Clock()
    client = make_client(server, clock=clock)
    first = client.fixtures_for("betway")
    failing_after(server, fail_all=True)
    clock.t += timedelta(seconds=301)
    assert client.fixtures_for("betway") == first                    # stale, but available
    clock.t += timedelta(seconds=10)
    client.fixtures_for("betway")
    assert server.count("/odds-by-tournaments") == 2                 # failure remembered


def test_one_company_refreshing_does_not_block_another():
    import threading
    server = FakeOddsPapi()
    release, started = threading.Event(), threading.Event()
    original = server.handler

    def handler(request):
        if dict(request.url.params).get("bookmaker") == "1xbet":
            started.set()
            release.wait(5)                  # 1xBet's refresh hangs until we let it go
        return original(request)

    server.handler = handler
    client = make_client(server)
    client.fixtures_for("betway")            # betway now cached (markets + names too)
    worker = threading.Thread(target=client.fixtures_for, args=("1xbet",))
    worker.start()
    assert started.wait(5)
    done = threading.Event()
    threading.Thread(target=lambda: (client.fixtures_for("betway"), done.set())).start()
    assert done.wait(2), "cached company was blocked by another company's refresh"
    release.set()
    worker.join(5)
