"""Normal mode (CROSSOVER_DEMO_MODE=false): users only ever get real codes, only for
companies ManageBetCodes supports in Tanzania. ManageBetCodes and the conversion services
are mocked; nothing real is called."""
import httpx
import pytest

from app import main
from app.adapters.code_converters import ConversionError, RealConversion, describe_failure
from app.config import settings

from .test_converters import FakeMbc, catalog
from .test_real_codes import MBC_KEY, Recorder, Stub, mbc


@pytest.fixture
def strict(monkeypatch):
    """Normal mode with ManageBetCodes' Tanzania list (SportyBet, 1xBet, Betway supported)."""
    monkeypatch.setattr(settings, "demo_mode", False)
    fake = FakeMbc()
    cat = catalog(fake)
    monkeypatch.setattr(main, "get_catalog", lambda: cat)
    return fake


def use(monkeypatch, *converters):
    monkeypatch.setattr(main, "get_converters", lambda: list(converters))


def post(client, code="AB12CD", source="sportybet", target="1xbet"):
    return client.post("/api/convert", json={"code": code, "source": source, "target": target})


def test_demo_mode_is_off_by_default(monkeypatch):
    from app.config import Settings
    monkeypatch.delenv("CROSSOVER_DEMO_MODE")  # the test setup turns it on for other tests
    assert Settings(_env_file=None).demo_mode is False


# ---- which companies users can see ----------------------------------------------------------

def test_companies_lists_only_supported_ones_without_demo_codes(client, strict):
    data = client.get("/api/companies").json()
    assert sorted(c["id"] for c in data) == ["1xbet", "betpawa", "betway", "betwinner", "helabet",
                                             "sportybet"]
    assert "melbet" not in {c["id"] for c in data}
    assert all(c["demo_codes"] == [] for c in data)


def test_companies_when_support_list_is_unavailable(client, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", False)
    cat = catalog(FakeMbc(status=502))
    monkeypatch.setattr(main, "get_catalog", lambda: cat)
    r = client.get("/api/companies")
    assert r.status_code == 503 and "Try again later" in r.json()["detail"]


def test_fixtures_never_serve_made_up_odds(client, strict):
    r = client.get("/api/fixtures/sportybet")        # supported, but only made-up data here
    assert r.status_code == 404 and "No real odds" in r.json()["detail"]
    r = client.get("/api/fixtures/kingbet")          # not supported at all
    assert r.status_code == 400 and r.json()["detail"] == "King Bet isn’t supported."


def test_rebuild_is_off(client, strict):
    r = client.post("/api/rebuild", json={"target": "sportybet", "picks": [{
        "home": "A", "away": "B", "kickoff": "2030-01-01T12:00:00Z", "market": "1X2",
        "outcome": "HOME", "odds": 2.0}]})
    assert r.status_code == 404


# ---- conversions ---------------------------------------------------------------------------

def test_unsupported_pair_is_rejected_before_any_service_is_called(client, strict, monkeypatch):
    svc = Stub("ManageBetCodes")
    use(monkeypatch, svc)
    r = post(client, source="kingbet", target="1xbet")
    assert r.status_code == 400 and r.json()["detail"] == "Converting from King Bet isn’t supported."
    r = post(client, source="sportybet", target="melbet")
    assert r.status_code == 400 and r.json()["detail"] == "Converting to Melbet isn’t supported."
    assert svc.calls == 0


def test_direction_is_respected(client, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", False)
    books = {"count": 2, "bookmakers": [
        {"key": "sportybet_tz", "name": "SportyBet TZ", "conversion_mode": "source_only",
         "supports_conversion": True, "aliases": [], "countries": []},
        {"key": "onexbet_tz", "name": "1xBet TZ", "conversion_mode": "bidirectional",
         "supports_conversion": True, "aliases": [], "countries": []}]}
    cat = catalog(FakeMbc(body=books))
    monkeypatch.setattr(main, "get_catalog", lambda: cat)
    svc = Stub("ManageBetCodes")
    use(monkeypatch, svc)
    assert post(client, source="sportybet", target="1xbet").status_code == 200
    r = post(client, source="1xbet", target="sportybet")
    assert r.status_code == 400 and "to SportyBet" in r.json()["detail"]
    assert svc.calls == 1


def test_support_list_down_means_try_again_later_and_no_service_call(client, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", False)
    cat = catalog(FakeMbc(status=500))
    monkeypatch.setattr(main, "get_catalog", lambda: cat)
    svc = Stub("ManageBetCodes")
    use(monkeypatch, svc)
    r = post(client)
    assert r.status_code == 503 and "Try again later" in r.json()["detail"]
    assert svc.calls == 0


def test_crossover_codes_are_never_converted(client, strict, monkeypatch):
    svc = Stub("ManageBetCodes")
    use(monkeypatch, svc)
    for code in ("SPB-5QQ3UA", "BPW-M3ZCWE", "bwy-abc123"):
        r = post(client, code=code)
        assert r.status_code == 400 and "practice code" in r.json()["detail"]
        assert r.json().get("new_code") is None
    assert svc.calls == 0


def test_real_code_converted_by_mbc(client, strict, monkeypatch):
    rec = Recorder(httpx.Response(200, json={
        "success": True, "target": {"key": "onexbet_tz", "code": "1XNEW"},
        "counts": {"original": 2, "converted": 2, "unmappable": 0},
        "odds": {"source": 5.0, "target": 5.2}, "partial": False, "failures": []}))
    use(monkeypatch, mbc(rec))
    r = post(client)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["new_code"] == "1XNEW" and body["real"]["provider_name"] == "ManageBetCodes"
    assert body["real"]["missing"] == [] and body["matched"] == [] and body["unmatched"] == []
    assert rec.body() == {"code": "AB12CD", "from": "sportybet_tz", "to": "onexbet_tz"}


def test_partial_conversion_lists_missing_picks(client, strict, monkeypatch):
    rec = Recorder(httpx.Response(200, json={
        "success": True, "target": {"key": "onexbet_tz", "code": "1XPART"},
        "counts": {"original": 3, "converted": 1, "unmappable": 2},
        "odds": {"source": 9.0, "target": 2.1}, "partial": True,
        "failures": [{"home": "Simba SC", "away": "Young Africans", "market": "1X2",
                      "pick": "Draw", "reason": "market not available"},
                     "Arsenal v Chelsea: event not found"]}))
    use(monkeypatch, mbc(rec))
    real = post(client).json()["real"]
    assert real["partial"] is True and real["skipped"] == 2
    assert real["missing"] == ["Simba SC v Young Africans – 1X2 · Draw (market not available)",
                               "Arsenal v Chelsea: event not found"]


def test_failed_conversion_gives_an_error_and_no_code(client, strict, monkeypatch):
    use(monkeypatch, mbc(Recorder(httpx.Response(422, json={"error": {"code": "invalid_code", "message": "x"}}))))
    r = post(client)
    assert r.status_code == 422 and "doesn't exist, has expired or is settled" in r.json()["detail"]
    assert "new_code" not in r.json()


def test_no_service_configured_means_try_again_later(client, strict, monkeypatch):
    use(monkeypatch)  # no keys
    r = post(client)
    assert r.status_code == 503 and "Try again later" in r.json()["detail"]


def test_describe_failure_handles_unknown_shapes():
    assert describe_failure({"event": "Azam v Coastal", "reason": "suspended"}) == "Azam v Coastal (suspended)"
    assert describe_failure({}) == "A pick (no details given)"
    assert describe_failure(42) == "42"


def test_untested_companies_convert_through_mbc_with_its_own_keys(client, strict, monkeypatch):
    rec = Recorder(httpx.Response(200, json={
        "success": True, "target": {"key": "betwinner", "code": "BWNEW1"},
        "counts": {"original": 1, "converted": 1, "unmappable": 0},
        "odds": {"source": 2.0, "target": 2.1}, "partial": False, "failures": []}))
    use(monkeypatch, mbc(rec))
    r = post(client, source="betpawa", target="betwinner")
    assert r.status_code == 200, r.text
    assert rec.body() == {"code": "AB12CD", "from": "betpawa", "to": "betwinner"}
