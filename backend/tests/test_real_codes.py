"""BetRelay + ManageBetCodes converters and the fallback chain, against FAKE services.

No test calls betrelay.com.ng or managebetcodes.app (conftest also forces both keys empty).
"""
import json

import httpx
import pytest

from app import main
from app.adapters import build_converters, get_converters
from app.adapters.betrelay_adapter import BetRelayConverter
from app.adapters.code_converters import ConversionError, RealConversion
from app.adapters.mbc_adapter import MbcConverter
from app.config import settings
from app.convert import convert_real

BR_KEY = "br_live_secret123"
MBC_KEY = "mbc_live_secret456"


def client_for(handler, base):
    return httpx.Client(base_url=base, transport=httpx.MockTransport(handler))


class Recorder:
    """A fake service: answers from a queue of responses and records every request."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request):
        self.requests.append(request)
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]

    def body(self, i=0):
        return json.loads(self.requests[i].content)


def br_ok():
    return httpx.Response(200, json={"message": "success", "data": {
        "shareCode": "1XTZ99", "shareURL": "https://1xbet.test/?code=1XTZ99",
        "selections": [
            {"home": "Simba SC", "away": "Young Africans", "market": "1X2", "pick": "Home",
             "sourceOdds": "2.50", "targetOdds": "2.60"},
            {"home": "Arsenal", "away": "Chelsea", "market": "Over/Under 2.5", "pick": "Over",
             "sourceOdds": 1.80, "targetOdds": 1.75}]},
        "usage": {"plan": "free", "daily_remaining": 4}})


def mbc_ok(partial=False, unmappable=0):
    return httpx.Response(200, json={
        "success": True, "source": {"key": "sportybet_tz", "name": "SportyBet TZ", "code": "SB1234"},
        "target": {"key": "onexbet_tz", "name": "1xBet TZ", "code": "MBC777"},
        "counts": {"original": 3, "converted": 3 - unmappable, "unmappable": unmappable},
        "odds": {"source": 12.4, "target": 11.9}, "partial": partial, "verified": True,
        "failures": [], "billing": {"credits_used": 2}})


def betrelay(recorder, country="tz", waits=None, key=BR_KEY):
    return BetRelayConverter(key, country, http=client_for(recorder, "https://br.test/api/v1"),
                             sleep=(waits.append if waits is not None else lambda s: None))


def mbc(recorder, country="tz", waits=None, key=MBC_KEY):
    return MbcConverter(key, country, http=client_for(recorder, "https://mbc.test/v1"),
                        sleep=(waits.append if waits is not None else lambda s: None))


# ---- BetRelay ---------------------------------------------------------------------------

def test_betrelay_slugs_follow_the_country():
    tz, ng = betrelay(Recorder(br_ok())), betrelay(Recorder(br_ok()), country="ng")
    assert tz.supports("sportybet", "1xbet")
    assert ng.supports("sportybet", "1xbet")
    for country in ("ke", "za", "cm", "mz"):           # SportyBet countries from GET /bookmakers
        assert betrelay(Recorder(br_ok()), country=country).slug_for("sportybet") == "sportybet"
    assert betrelay(Recorder(br_ok()), country="ug").slug_for("sportybet") is None
    assert betrelay(Recorder(br_ok()), country="ug").slug_for("1xbet") == "1xbet"
    assert not ng.supports("sportybet", "22bet")       # 22bet isn't on BetRelay at all
    assert not tz.supports("sportybet", "betpawa")


def test_betrelay_convert_success():
    rec = Recorder(br_ok())
    result = betrelay(rec).convert_code("SB1234", "sportybet", "1xbet")
    assert rec.body() == {"code": "SB1234", "from": "sportybet", "to": "1xbet", "country": "tz"}
    req = rec.requests[0]
    assert req.method == "POST" and req.url.path == "/api/v1/convert"
    assert req.headers["X-API-Key"] == BR_KEY
    assert result.new_code == "1XTZ99" and result.provider_name == "BetRelay"
    assert result.share_url == "https://1xbet.test/?code=1XTZ99"
    assert result.converted == 2 and result.skipped is None
    assert result.source_total_odds == 4.5 and result.target_total_odds == 4.55
    assert result.selections[0].home == "Simba SC" and result.selections[1].source_odds == 1.80


def test_betrelay_without_key_is_skipped():
    c = BetRelayConverter("", "tz")
    assert not c.configured
    with pytest.raises(ConversionError, match="no API key"):
        c.convert_code("X", "sportybet", "1xbet")


@pytest.mark.parametrize("status, body, expected", [
    (422, {"message": "error", "error": "Booking code not found"}, "couldn't convert this code: Booking code not found"),
    (401, {"message": "error", "error": "Invalid API key"}, "rejected the API key"),
    (403, {"message": "error", "error": "Plan upgrade required"}, "refused the request: Plan upgrade required"),
    (500, {}, "having problems"),
])
def test_betrelay_errors(status, body, expected):
    with pytest.raises(ConversionError, match=expected):
        betrelay(Recorder(httpx.Response(status, json=body))).convert_code("SB1234", "sportybet", "1xbet")


def test_betrelay_per_minute_429_backs_off_then_succeeds():
    waits = []
    rec = Recorder(httpx.Response(429, json={"message": "error", "error": "Too many requests"},
                                  headers={"X-RateLimit-Minute-Remaining": "0"}),
                   httpx.Response(429, json={"message": "error", "error": "Too many requests"}),
                   br_ok())
    assert betrelay(rec, waits=waits).convert_code("SB1234", "sportybet", "1xbet").new_code == "1XTZ99"
    assert waits == [2.0, 4.0] and len(rec.requests) == 3


def test_betrelay_daily_limit_is_not_retried():
    waits = []
    rec = Recorder(httpx.Response(429, json={"message": "error", "error": "Daily limit reached"},
                                  headers={"X-RateLimit-Daily-Remaining": "0"}))
    with pytest.raises(ConversionError, match="usage limit reached \\(Daily limit reached\\)"):
        betrelay(rec, waits=waits).convert_code("SB1234", "sportybet", "1xbet")
    assert waits == [] and len(rec.requests) == 1


def test_betrelay_key_never_leaks():
    rec = Recorder(httpx.Response(422, json={"message": "error", "error": f"bad key {BR_KEY}"}))
    with pytest.raises(ConversionError) as err:
        betrelay(rec).convert_code("SB1234", "sportybet", "1xbet")
    assert BR_KEY not in str(err.value) and BR_KEY not in repr(betrelay(rec))


def test_betrelay_network_error():
    def boom(request):
        raise httpx.ConnectError("down", request=request)
    c = BetRelayConverter(BR_KEY, "tz", http=client_for(boom, "https://br.test/api/v1"))
    with pytest.raises(ConversionError, match="couldn't be reached"):
        c.convert_code("SB1234", "sportybet", "1xbet")


# ---- ManageBetCodes -----------------------------------------------------------------------

def test_mbc_slugs_follow_the_country():
    tz, ng = mbc(Recorder(mbc_ok())), mbc(Recorder(mbc_ok()), country="ng")
    assert tz.slug_for("1xbet") == "onexbet_tz" and tz.slug_for("betway") == "betway_tz"
    assert tz.slug_for("22bet") is None
    assert ng.slug_for("1xbet") == "onexbet" and ng.slug_for("melbet") == "melbet"


def test_mbc_convert_success():
    rec = Recorder(mbc_ok(partial=True, unmappable=1))
    result = mbc(rec).convert_code("SB1234", "sportybet", "1xbet")
    assert rec.body() == {"code": "SB1234", "from": "sportybet_tz", "to": "onexbet_tz"}
    assert rec.requests[0].headers["X-API-Key"] == MBC_KEY
    assert rec.requests[0].headers["Idempotency-Key"]
    assert result.new_code == "MBC777" and result.provider_name == "ManageBetCodes"
    assert (result.converted, result.skipped, result.partial) == (2, 1, True)
    assert (result.source_total_odds, result.target_total_odds) == (12.4, 11.9)
    assert result.selections == []


def test_mbc_rate_limit_retries_with_the_same_idempotency_key():
    waits = []
    rec = Recorder(httpx.Response(429, headers={"Retry-After": "1"},
                                  json={"error": {"code": "rate_limited", "message": "Slow down"}}),
                   mbc_ok())
    assert mbc(rec, waits=waits).convert_code("SB1234", "sportybet", "1xbet").new_code == "MBC777"
    assert waits == [1.0]
    keys = {r.headers["Idempotency-Key"] for r in rec.requests}
    assert len(keys) == 1  # a retried request is never billed twice


def test_mbc_out_of_credits_is_not_retried():
    waits = []
    rec = Recorder(httpx.Response(429, json={"error": {"code": "api_quota_exhausted",
                                                       "message": "Monthly API credits are finished"}}))
    with pytest.raises(ConversionError, match="out of credits: Monthly API credits are finished"):
        mbc(rec, waits=waits).convert_code("SB1234", "sportybet", "1xbet")
    assert waits == []


@pytest.mark.parametrize("status, code, expected", [
    (422, "invalid_code", "doesn't exist, has expired or is settled"),
    (422, "unsupported_bookmaker", "unsupported_bookmaker"),
    (502, "bookmaker_unavailable", "couldn't reach the bookmaker"),
    (401, "invalid_key", "rejected the API key"),
])
def test_mbc_errors(status, code, expected):
    rec = Recorder(httpx.Response(status, json={"error": {"code": code, "message": "msg"}}))
    with pytest.raises(ConversionError, match=expected):
        mbc(rec).convert_code("SB1234", "sportybet", "1xbet")


def test_mbc_success_false_is_an_error():
    rec = Recorder(httpx.Response(200, json={"success": False, "target": {}}))
    with pytest.raises(ConversionError, match="didn't return a new code"):
        mbc(rec).convert_code("SB1234", "sportybet", "1xbet")


# ---- the fallback chain ---------------------------------------------------------------------

class Stub:
    """A converter that succeeds or fails on demand, and counts calls."""

    def __init__(self, name, ok=True, configured=True, supported=True):
        self.provider = name.lower()
        self.provider_name = name
        self.ok, self._configured, self.supported = ok, configured, supported
        self.calls = 0

    @property
    def configured(self):
        return self._configured

    def slug_for(self, company_id):
        return company_id if self.supported else None

    def supports(self, a, b):
        return self.supported

    def convert_code(self, code, a, b):
        self.calls += 1
        if not self.ok:  # an explicit refusal (like a 4xx): nothing was charged
            raise ConversionError(self.provider_name, "couldn't convert this code: nope.", not_charged=True)
        return RealConversion(self.provider, self.provider_name, f"{self.provider_name.upper()}-1",
                              converted=2, skipped=0, source_total_odds=4.0, target_total_odds=4.2)


def test_chain_uses_the_first_service_that_works():
    br, m = Stub("BetRelay"), Stub("ManageBetCodes")
    attempt = convert_real("SB1234", "sportybet", "1xbet", [br, m])
    assert attempt.result.provider_name == "BetRelay" and m.calls == 0


def test_chain_falls_back_to_the_second_service():
    br, m = Stub("BetRelay", ok=False), Stub("ManageBetCodes")
    attempt = convert_real("SB1234", "sportybet", "1xbet", [br, m])
    assert attempt.result.provider_name == "ManageBetCodes"
    assert attempt.errors == ["BetRelay: couldn't convert this code: nope."]
    assert attempt.tried == ["BetRelay", "ManageBetCodes"]


def test_chain_both_fail():
    attempt = convert_real("SB1234", "sportybet", "1xbet",
                           [Stub("BetRelay", ok=False), Stub("ManageBetCodes", ok=False)])
    assert attempt.result is None and len(attempt.errors) == 2


def test_chain_skips_services_without_key_or_support():
    no_key, unsupported = Stub("BetRelay", configured=False), Stub("ManageBetCodes", supported=False)
    attempt = convert_real("SB1234", "sportybet", "1xbet", [no_key, unsupported])
    assert attempt.result is None and attempt.tried == [] and no_key.calls == unsupported.calls == 0


def test_build_converters_order_and_keys(monkeypatch):
    assert get_converters() == []  # tests run with both keys empty
    monkeypatch.setattr(settings, "betrelay_api_key", "br_live_x")
    monkeypatch.setattr(settings, "mbc_api_key", "mbc_live_y")
    assert [c.provider for c in build_converters()] == ["betrelay", "managebetcodes"]
    monkeypatch.setattr(settings, "conversion_backend", "managebetcodes")
    assert [c.provider for c in build_converters()] == ["managebetcodes", "betrelay"]
    monkeypatch.setattr(settings, "conversion_backend", "fake")
    assert build_converters() == []
    monkeypatch.setattr(settings, "conversion_backend", "betrelay")
    monkeypatch.setattr(settings, "mbc_api_key", "")
    assert [c.provider for c in build_converters()] == ["betrelay"]


# ---- API ----------------------------------------------------------------------------------

def use_converters(monkeypatch, *converters):
    monkeypatch.setattr(main, "get_converters", lambda: list(converters))
    monkeypatch.setattr(main, "has_real_codes",
                        lambda cid: any(c.configured and c.slug_for(cid) for c in converters))


def post(client, code, source="sportybet", target="1xbet"):
    return client.post("/api/convert", json={"code": code, "source": source, "target": target})


def test_api_real_code_is_converted_by_a_service(client, monkeypatch):
    br = betrelay(Recorder(br_ok()))
    use_converters(monkeypatch, br)
    r = post(client, "SB1234")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["new_code"] == "1XTZ99"
    assert body["real"]["provider_name"] == "BetRelay"
    assert body["real"]["share_url"] == "https://1xbet.test/?code=1XTZ99"
    assert len(body["real"]["selections"]) == 2
    assert (body["old_total_odds"], body["new_total_odds"]) == (4.5, 4.55)
    assert body["matched"] == [] and body["unmatched"] == []


def test_api_falls_back_from_betrelay_to_mbc(client, monkeypatch):
    use_converters(monkeypatch, betrelay(Recorder(httpx.Response(422, json={"error": "failed"}))),
                   mbc(Recorder(mbc_ok())))
    body = post(client, "SB1234").json()
    assert body["real"]["provider_name"] == "ManageBetCodes" and body["new_code"] == "MBC777"


def test_api_crossover_codes_never_call_the_services(client, monkeypatch):
    br = Stub("BetRelay")
    use_converters(monkeypatch, br)
    code = main.get_adapter("sportybet").demo_codes()[0]
    r = post(client, code)
    assert r.status_code == 200 and r.json()["real"] is None
    assert br.calls == 0  # demo code converted locally, no quota used


def test_api_both_services_fail(client, monkeypatch):
    use_converters(monkeypatch, Stub("BetRelay", ok=False), Stub("ManageBetCodes", ok=False))
    r = post(client, "SB1234")
    assert r.status_code == 422
    assert r.json()["detail"] == ("Couldn’t convert this code. BetRelay: couldn't convert this code: nope. "
                                  "ManageBetCodes: couldn't convert this code: nope.")


def test_api_without_services_unknown_code_is_404_as_before(client):
    r = post(client, "SB1234")
    assert r.status_code == 404 and "no booking code" in r.json()["detail"]


def test_api_status_becomes_live_with_real_odds_and_real_codes(client, monkeypatch):
    class RealOdds:
        has_real_odds = True
        id = "1xbet"
        name = "1xBet"

        def demo_codes(self):
            return []

    real = main.get_adapter
    monkeypatch.setattr(main, "get_adapter", lambda cid: RealOdds() if cid == "1xbet" else real(cid))
    use_converters(monkeypatch, Stub("BetRelay", supported=True))
    data = {c["id"]: c for c in client.get("/api/companies").json()}
    assert data["1xbet"]["status"] == "live"        # real odds + real codes
    assert data["sportybet"]["status"] == "demo"    # real codes, but no real odds
    assert data["kingbet"]["status"] == "demo"


# ---- routing by code prefix, time limit, logging, links --------------------------------

def test_prefixed_code_is_never_sent_to_a_service_even_if_unknown(client, monkeypatch):
    br = Stub("BetRelay")
    use_converters(monkeypatch, br)
    r = post(client, "SPB-ZZZZZZ")  # Crossover-style prefix, but not a real Crossover code
    assert r.status_code == 404 and "no booking code" in r.json()["detail"]
    assert br.calls == 0


def test_real_code_never_falls_back_to_crossover_codes(client, monkeypatch):
    use_converters(monkeypatch, Stub("BetRelay", ok=False))
    code = main.get_adapter("sportybet").demo_codes()[0].replace("SPB-", "")  # looks real now
    r = post(client, code)
    assert r.status_code == 422 and "Couldn’t convert this code" in r.json()["detail"]


def test_real_code_for_a_pair_no_service_supports(client, monkeypatch):
    use_converters(monkeypatch, Stub("BetRelay", supported=False))
    r = post(client, "SB1234", source="22bet", target="1xbet")  # 22bet has no adapter without a key
    assert r.status_code == 400 and r.json()["detail"] == "22bet isn’t available on Crossover yet."


def test_prefix_detection():
    assert main.looks_like_crossover_code("spb-5qq3ua") and main.looks_like_crossover_code(" BPW-M3ZCWE ")
    assert main.looks_like_crossover_code("22B-ABC123")
    assert not main.looks_like_crossover_code("W5EGLZ")
    assert not main.looks_like_crossover_code("XYZ-123456")


def test_open_on_site_link_for_sportybet_only():
    assert main.open_on_site_url("sportybet", "AB 1") == "https://www.sportybet.com/tz/?shareCode=AB%201"
    assert main.open_on_site_url("1xbet", "X") is None


def test_chain_stops_at_the_total_time_limit(caplog):
    ticks = iter([0.0, 80.0, 80.0, 80.0])
    br, m = Stub("BetRelay", ok=False), Stub("ManageBetCodes")
    attempt = convert_real("SB1234", "sportybet", "1xbet", [br, m], clock=lambda: next(ticks))
    assert attempt.result is None and m.calls == 0
    assert any("Stopped after 75 seconds" in e for e in attempt.errors)


def test_attempts_are_logged(caplog):
    import logging
    with caplog.at_level(logging.INFO, logger="crossover.convert"):
        convert_real("SB1234", "sportybet", "1xbet", [Stub("BetRelay", ok=False), Stub("ManageBetCodes")])
    text = caplog.text
    assert "trying BetRelay" in text and "BetRelay failed" in text and "ManageBetCodes succeeded" in text
    assert "SB1234" not in text  # the code itself isn't logged


def test_empty_keys_are_skipped_silently():
    attempt = convert_real("SB1234", "sportybet", "1xbet",
                           [BetRelayConverter("", "tz"), MbcConverter("", "tz")])
    assert attempt.result is None and attempt.tried == [] and attempt.errors == []
