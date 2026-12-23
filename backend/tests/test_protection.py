"""Protection of the paid services: per-visitor limit, success-only cache, daily/monthly caps
stored in the database (and surviving a restart), and ManageBetCodes' duplicate-request key.
All services are mocked; nothing real is called."""
import threading
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app import main
from app.adapters.code_converters import ConversionError, RealConversion
from app.adapters.mbc_adapter import idempotency_key
from app.config import settings
from app.db import (Base, DbProviderBudget, ProviderUsage, Reservation, SessionLocal,
                    database_is_temporary, make_engine, normalize_database_url)
from app.protection import ConversionCache, VisitorLimiter, client_ip, visitor_key

from .test_converters import FakeMbc, catalog
from .test_real_codes import MBC_KEY, Recorder, Stub, mbc


class Tick:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


# ---- per-visitor limit ----------------------------------------------------------------------

def test_visitor_limit_per_minute_and_hour():
    clock = Tick()
    lim = VisitorLimiter([(3, 60), (5, 3600)], clock=clock)
    assert [lim.hit("a") for _ in range(3)] == [None, None, None]
    wait = lim.hit("a")
    assert wait is not None and 1 <= wait <= 61
    assert lim.hit("b") is None                         # other visitors unaffected
    clock.t += 61
    assert lim.hit("a") is None and lim.hit("a") is None
    assert lim.hit("a") is not None                     # 5 per hour reached
    clock.t += 3600
    assert lim.hit("a") is None


def test_zero_means_no_limit():
    lim = VisitorLimiter([(0, 60), (0, 3600)])
    assert all(lim.hit("a") is None for _ in range(100))


class FakeRequest:
    def __init__(self, host, xff=None):
        self.client = type("C", (), {"host": host})()
        self.headers = {"x-forwarded-for": xff} if xff else {}


class MultiHeaders:
    """Headers object with several X-Forwarded-For lines, like Starlette's."""

    def __init__(self, lines):
        self.lines = lines

    def getlist(self, name):
        return self.lines if name == "x-forwarded-for" else []

    def get(self, name, default=None):
        return self.lines[0] if self.lines else default


def test_client_ip_counts_across_all_header_lines():
    req = FakeRequest("10.0.0.1")
    req.headers = MultiHeaders(["6.6.6.6", "1.2.3.4"])   # visitor sent one line, proxy appended one
    assert client_ip(req, 1) == "1.2.3.4"


def test_client_ip_ignores_invalid_values():
    assert client_ip(FakeRequest("10.0.0.1", "not-an-ip"), 1) == "10.0.0.1"
    assert client_ip(FakeRequest("10.0.0.1", "1.2.3.4, <script>"), 1) == "10.0.0.1"


def test_ipv6_visitors_are_grouped_by_their_64_network():
    a, b = visitor_key("2001:db8:1:2::1"), visitor_key("2001:db8:1:2:ffff::9")
    assert a == b == "2001:db8:1:2::/64"
    assert visitor_key("2001:db8:1:3::1") != a
    assert visitor_key("::ffff:1.2.3.4") == "1.2.3.4"          # IPv4 written as IPv6
    assert visitor_key("garbage") is None
    lim = VisitorLimiter([(3, 60)])
    for i in range(3):
        assert lim.hit(visitor_key(f"2001:db8:1:2::{i + 1}")) is None
    assert lim.hit(visitor_key("2001:db8:1:2::99")) is not None  # rotating within /64 doesn't help


def test_client_ip_trusts_forwarded_for_only_behind_proxies():
    req = FakeRequest("10.0.0.1", "6.6.6.6, 1.2.3.4")   # visitor faked 6.6.6.6; proxy added 1.2.3.4
    assert client_ip(req, 0) == "10.0.0.1"              # no proxy: ignore the header
    assert client_ip(req, 1) == "1.2.3.4"               # one proxy: rightmost entry
    assert client_ip(FakeRequest("10.0.0.1"), 1) == "10.0.0.1"


# ---- cache ----------------------------------------------------------------------------------

def db_cache(tmp_path, ttl=600, clock=None):
    engine = make_engine(f"sqlite:///{tmp_path}/cache.db")
    Base.metadata.create_all(engine)
    return ConversionCache(ttl, sessionmaker(bind=engine), clock=clock or Tick()), engine


def test_cache_keeps_successes_for_a_short_time(tmp_path):
    from app.adapters.code_converters import RealSelection
    clock = Tick()
    cache, _ = db_cache(tmp_path, clock=clock)
    r = RealConversion("betrelay", "BetRelay", "NEW1", share_url="https://x.test/NEW1", converted=1,
                       selections=[RealSelection("Simba", "Yanga", "1X2", "Home", 2.5, 2.6)],
                       missing=["A v B"])
    cache.put("sportybet", "1xbet", "AB12CD", r)
    assert cache.get("sportybet", "1xbet", "AB12CD") == r          # full round trip
    assert cache.get("sportybet", "1xbet", "ab12cd") is None        # codes may be case-sensitive
    assert cache.get("1xbet", "sportybet", "AB12CD") is None
    clock.t += 600
    assert cache.get("sportybet", "1xbet", "AB12CD") is None


def test_cache_survives_a_restart(tmp_path):
    clock = Tick()
    cache, engine = db_cache(tmp_path, clock=clock)
    cache.put("sportybet", "1xbet", "AB12CD", RealConversion("managebetcodes", "ManageBetCodes", "N1"))
    engine.dispose()                                                  # "restart"
    again, _ = db_cache(tmp_path, clock=clock)
    assert again.get("sportybet", "1xbet", "AB12CD").new_code == "N1"


def test_expired_entries_are_cleaned_up(tmp_path):
    from app.db import ConversionCacheRow
    clock = Tick()
    cache, engine = db_cache(tmp_path, ttl=10, clock=clock)
    cache.put("a", "b", "OLD1", RealConversion("p", "P", "X"))
    clock.t += 20
    cache.put("a", "b", "NEW1", RealConversion("p", "P", "Y"))
    with sessionmaker(bind=engine)() as db:
        assert [r.code for r in db.scalars(select(ConversionCacheRow))] == ["NEW1"]


def test_cache_database_problems_are_just_a_miss():
    def broken():
        raise RuntimeError("database down")
    cache = ConversionCache(600, broken)
    cache.put("a", "b", "C", RealConversion("p", "P", "X"))          # no exception
    assert cache.get("a", "b", "C") is None


# ---- daily / monthly caps in the database -------------------------------------------------

def file_budget(tmp_path, caps, now):
    engine = make_engine(f"sqlite:///{tmp_path}/usage.db")
    Base.metadata.create_all(engine)
    return DbProviderBudget(caps, sessionmaker(bind=engine), now=now), engine


def test_daily_and_monthly_caps(tmp_path):
    day = datetime(2030, 1, 1, tzinfo=timezone.utc)
    clock = type("C", (), {"t": day, "__call__": lambda self: self.t})()
    budget, _ = file_budget(tmp_path, {"betrelay": (2, 3)}, clock)
    assert isinstance(budget.reserve("betrelay"), Reservation)
    assert isinstance(budget.reserve("betrelay"), Reservation)
    assert budget.reserve("betrelay") == "daily conversion limit reached"
    clock.t = day + timedelta(days=1)
    assert isinstance(budget.reserve("betrelay"), Reservation)
    assert budget.reserve("betrelay") == "monthly conversion limit reached"
    assert budget.used("betrelay") == (1, 3)
    clock.t = datetime(2030, 2, 1, tzinfo=timezone.utc)
    assert isinstance(budget.reserve("betrelay"), Reservation)


def test_failed_calls_give_their_slot_back(tmp_path):
    budget, _ = file_budget(tmp_path, {"managebetcodes": (1, 1)}, lambda: datetime(2030, 1, 1, tzinfo=timezone.utc))
    slot = budget.reserve("managebetcodes")
    budget.release(slot)
    assert budget.used("managebetcodes") == (0, 0)
    assert isinstance(budget.reserve("managebetcodes"), Reservation)
    assert budget.reserve("managebetcodes") == "daily conversion limit reached"


def test_release_undoes_the_exact_day_it_reserved(tmp_path):
    """Reserved at 23:59 on 31 Jan, released after midnight: January's counts go back down,
    1 February's (which never had that slot) stay untouched."""
    clock = type("C", (), {"t": datetime(2030, 1, 31, 23, 59, tzinfo=timezone.utc),
                           "__call__": lambda self: self.t})()
    budget, _ = file_budget(tmp_path, {"betrelay": (5, 50)}, clock)
    slot = budget.reserve("betrelay")
    clock.t = datetime(2030, 2, 1, 0, 1, tzinfo=timezone.utc)
    other = budget.reserve("betrelay")                 # a real slot on 1 February
    budget.release(slot)
    assert budget.used("betrelay") == (1, 1)            # February's slot is intact
    clock.t = datetime(2030, 1, 31, 12, 0, tzinfo=timezone.utc)
    assert budget.used("betrelay") == (0, 0)            # January back to zero
    assert other.day == "d:2030-02-01"


def test_caps_survive_a_restart(tmp_path):
    now = lambda: datetime(2030, 1, 1, tzinfo=timezone.utc)  # noqa: E731
    budget, engine = file_budget(tmp_path, {"managebetcodes": (2, 2)}, now)
    budget.reserve("managebetcodes")
    budget.reserve("managebetcodes")
    engine.dispose()                                   # "restart": brand-new engine, same file
    again, _ = file_budget(tmp_path, {"managebetcodes": (2, 2)}, now)
    assert again.used("managebetcodes") == (2, 2)
    assert again.reserve("managebetcodes") == "daily conversion limit reached"


def test_parallel_requests_never_overshoot_a_cap(tmp_path):
    budget, _ = file_budget(tmp_path, {"betrelay": (5, 50)}, lambda: datetime(2030, 1, 1, tzinfo=timezone.utc))
    results = []
    threads = [threading.Thread(target=lambda: results.append(budget.reserve("betrelay"))) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    taken = sum(isinstance(r, Reservation) for r in results)
    assert 0 < taken <= 5
    assert budget.used("betrelay")[0] == taken


def test_unknown_provider_has_no_budget(tmp_path):
    budget, _ = file_budget(tmp_path, {}, lambda: datetime(2030, 1, 1, tzinfo=timezone.utc))
    assert budget.reserve("someone") == "daily conversion limit reached"


def test_database_url_helpers():
    assert normalize_database_url("postgres://u:p@h:5432/db") == "postgresql+psycopg://u:p@h:5432/db"
    assert normalize_database_url("postgresql://u@h/db") == "postgresql+psycopg://u@h/db"
    assert normalize_database_url("sqlite:///./crossover.db") == "sqlite:///./crossover.db"
    assert database_is_temporary("sqlite:///./crossover.db")       # relative: inside the app folder
    assert database_is_temporary("sqlite://")
    assert not database_is_temporary("sqlite:////data/crossover.db")  # persistent volume
    assert not database_is_temporary("postgres://u:p@h/db")


def test_postgres_urls_build_an_engine_without_connecting():
    engine = make_engine("postgres://user:pw@db.example.com:5432/crossover")
    assert engine.dialect.name == "postgresql" and engine.dialect.driver == "psycopg"


# ---- ManageBetCodes duplicate-request key ---------------------------------------------------

def test_idempotency_key_is_stable_within_ten_minutes():
    t = 1_800_000_000.0
    k = idempotency_key("sportybet_tz", "onexbet_tz", "AB12CD", t)
    assert idempotency_key("sportybet_tz", "onexbet_tz", "AB12CD", t + 1) == k
    assert idempotency_key("sportybet_tz", "onexbet_tz", "ab12cd", t) != k   # exact code sent
    assert idempotency_key("sportybet_tz", "onexbet_tz", "AB12CD", t + 600) != k
    assert idempotency_key("sportybet_tz", "betway_tz", "AB12CD", t) != k


def test_mbc_sends_the_derived_key_on_every_attempt():
    rec = Recorder(httpx.Response(429, headers={"Retry-After": "1"},
                                  json={"error": {"code": "rate_limited", "message": "x"}}),
                   httpx.Response(200, json={"success": True, "target": {"code": "N1"}, "counts": {},
                                             "odds": {}, "failures": []}))
    c = mbc(rec)
    c._time = lambda: 1_800_000_000.0
    c.convert_code("AB12CD", "sportybet", "1xbet")
    keys = {r.headers["Idempotency-Key"] for r in rec.requests}
    assert keys == {idempotency_key("sportybet_tz", "onexbet_tz", "AB12CD", 1_800_000_000.0)}


# ---- through the API ------------------------------------------------------------------------

@pytest.fixture
def strict(monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", False)
    cat = catalog(FakeMbc())
    monkeypatch.setattr(main, "get_catalog", lambda: cat)


def use(monkeypatch, *converters):
    monkeypatch.setattr(main, "get_converters", lambda: list(converters))


def post(client, code="AB12CD", source="sportybet", target="1xbet", ip=None):
    headers = {"X-Forwarded-For": ip} if ip else {}
    return client.post("/api/convert", json={"code": code, "source": source, "target": target},
                       headers=headers)


class ProviderStub(Stub):
    def __init__(self, name="ManageBetCodes", provider="managebetcodes", ok=True):
        super().__init__(name, ok=ok)
        self.provider = provider


def test_visitor_limit_returns_429_with_retry_after(client, strict, monkeypatch):
    monkeypatch.setattr(settings, "mbc_daily_cap", 100)
    monkeypatch.setattr(settings, "mbc_monthly_cap", 100)
    svc = ProviderStub()
    use(monkeypatch, svc)
    codes = ["CODE01", "CODE02", "CODE03", "CODE04"]
    statuses = [post(client, code=c).status_code for c in codes]
    assert statuses == [200, 200, 200, 429]
    r = post(client, code="CODE05")
    assert int(r.headers["Retry-After"]) > 0 and "Too many conversions" in r.json()["detail"]
    assert svc.calls == 3


def test_visitors_are_told_apart_behind_a_proxy(client, strict, monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxy_count", 1)
    monkeypatch.setattr(settings, "mbc_daily_cap", 100)
    monkeypatch.setattr(settings, "mbc_monthly_cap", 100)
    use(monkeypatch, ProviderStub())
    for i in range(3):
        assert post(client, code=f"A{i}CODE", ip="1.1.1.1").status_code == 200
    assert post(client, code="A9CODE", ip="1.1.1.1").status_code == 429
    assert post(client, code="B1CODE", ip="2.2.2.2").status_code == 200


def test_cache_hits_are_free_and_not_counted(client, strict, monkeypatch):
    svc = ProviderStub()
    use(monkeypatch, svc)
    for _ in range(5):
        assert post(client).status_code == 200
    assert svc.calls == 1                                   # one real call, four cache hits
    with SessionLocal() as db:
        rows = {(r.provider, r.period[:1]): r.count for r in db.scalars(select(ProviderUsage))}
    assert rows == {("managebetcodes", "d"): 1, ("managebetcodes", "m"): 1}


def test_timeouts_keep_the_slot_counted(client, strict, monkeypatch):
    """The service may have charged before timing out, so the cap slot is NOT given back."""
    class Timeout(ProviderStub):
        def convert_code(self, code, a, b):
            self.calls += 1
            raise ConversionError(self.provider_name, "didn't answer in time.")  # not_charged=False

    svc = Timeout()
    use(monkeypatch, svc)
    assert post(client).status_code == 422
    with SessionLocal() as db:
        assert {r.count for r in db.scalars(select(ProviderUsage))} == {1}


def test_unexpected_errors_keep_the_slot_counted(client, strict, monkeypatch):
    class Broken(ProviderStub):
        def convert_code(self, code, a, b):
            raise RuntimeError("bug")

    use(monkeypatch, Broken())
    with pytest.raises(RuntimeError):
        post(client)
    with SessionLocal() as db:
        assert {r.count for r in db.scalars(select(ProviderUsage))} == {1}


def test_connection_never_made_gives_the_slot_back():
    from app.adapters.betrelay_adapter import BetRelayConverter

    def refused(request):
        raise httpx.ConnectError("refused", request=request)
    c = BetRelayConverter("br_test_x", "tz",
                          http=httpx.Client(base_url="https://br.test", transport=httpx.MockTransport(refused)))
    with pytest.raises(ConversionError) as err:
        c.convert_code("AB12CD", "sportybet", "1xbet")
    assert err.value.not_charged is True

    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)
    c = BetRelayConverter("br_test_x", "tz",
                          http=httpx.Client(base_url="https://br.test", transport=httpx.MockTransport(slow)))
    with pytest.raises(ConversionError) as err:
        c.convert_code("AB12CD", "sportybet", "1xbet")
    assert err.value.not_charged is False


@pytest.mark.parametrize("status, not_charged", [(422, True), (401, True), (429, True), (502, False), (500, False)])
def test_mbc_only_explicit_refusals_are_not_charged(status, not_charged):
    rec = Recorder(httpx.Response(status, json={"error": {"code": "x", "message": "m"}}))
    with pytest.raises(ConversionError) as err:
        mbc(rec).convert_code("AB12CD", "sportybet", "1xbet")
    assert err.value.not_charged is not_charged


def test_mbc_unreadable_success_keeps_the_slot():
    rec = Recorder(httpx.Response(200, json={"success": False}))
    with pytest.raises(ConversionError) as err:
        mbc(rec).convert_code("AB12CD", "sportybet", "1xbet")
    assert err.value.not_charged is False


def test_cache_does_not_mix_up_letter_case(client, strict, monkeypatch):
    svc = ProviderStub()
    use(monkeypatch, svc)
    assert post(client, code="AB12CD").status_code == 200
    assert post(client, code="ab12cd").status_code == 200
    assert svc.calls == 2


def test_failures_are_not_cached_and_not_counted(client, strict, monkeypatch):
    svc = ProviderStub(ok=False)
    use(monkeypatch, svc)
    assert post(client).status_code == 422
    assert post(client).status_code == 422
    assert svc.calls == 2                                   # tried again: failures aren't cached
    with SessionLocal() as db:
        assert all(r.count == 0 for r in db.scalars(select(ProviderUsage)))


def test_cap_reached_pauses_conversions_without_calling(client, strict, monkeypatch):
    monkeypatch.setattr(settings, "mbc_daily_cap", 1)
    svc = ProviderStub()
    use(monkeypatch, svc)
    assert post(client, code="FIRST1").status_code == 200
    r = post(client, code="SECOND")
    assert r.status_code == 503 and "limit has been reached" in r.json()["detail"]
    assert "daily conversion limit reached" in r.json()["detail"]
    assert svc.calls == 1


def test_capped_service_falls_back_to_the_next_one(client, strict, monkeypatch):
    monkeypatch.setattr(settings, "betrelay_daily_cap", 0)          # BetRelay switched off
    br, m = ProviderStub("BetRelay", "betrelay"), ProviderStub()
    use(monkeypatch, br, m)
    r = post(client)
    assert r.status_code == 200 and r.json()["real"]["provider_name"] == "ManageBetCodes"
    assert br.calls == 0 and m.calls == 1


def test_refused_requests_do_not_use_the_visitor_limit(client, strict, monkeypatch):
    svc = ProviderStub()
    use(monkeypatch, svc)
    for _ in range(5):
        assert post(client, source="kingbet").status_code == 400     # unsupported pair
        assert post(client, code="SPB-5QQ3UA").status_code == 400    # practice code
    assert post(client).status_code == 200


# ---- configuration for Render -------------------------------------------------------------

def test_database_url_is_read_from_render_style_database_url(monkeypatch):
    from app.config import Settings
    monkeypatch.delenv("CROSSOVER_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@dpg-x/crossover")
    assert Settings(_env_file=None).database_url == "postgres://u:p@dpg-x/crossover"
    monkeypatch.setenv("CROSSOVER_DATABASE_URL", "sqlite:////data/c.db")   # explicit one wins
    assert Settings(_env_file=None).database_url == "sqlite:////data/c.db"


def test_allowed_origins_accept_bare_render_hosts():
    from app.config import Settings
    s = Settings(_env_file=None, cors_origins="crossover-web.onrender.com, http://localhost:5173/ ,")
    assert s.cors_origin_list == ["https://crossover-web.onrender.com", "http://localhost:5173"]


def test_server_refuses_to_start_on_a_temporary_database(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr(settings, "require_persistent_database", True)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        with TestClient(main.app):
            pass


def test_empty_database_url_falls_back_to_the_default(monkeypatch):
    from app.config import Settings
    monkeypatch.delenv("CROSSOVER_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "")
    assert Settings(_env_file=None).database_url == "sqlite:///./crossover.db"


def test_control_characters_in_codes_are_rejected(client):
    for bad in ("AB\x00CD", "AB\nCD", "AB\x7fCD"):
        r = client.post("/api/convert", json={"code": bad, "source": "sportybet", "target": "1xbet"})
        assert r.status_code == 422 and "aren’t allowed" in r.json()["detail"]


def test_cache_write_twice_is_an_update_not_an_error(tmp_path, caplog):
    cache, _ = db_cache(tmp_path)
    cache.put("a", "b", "C1", RealConversion("p", "P", "X"))
    with caplog.at_level("WARNING", logger="crossover.protection"):
        cache.put("a", "b", "C1", RealConversion("p", "P", "Y"))
    assert "skipped" not in caplog.text
    assert cache.get("a", "b", "C1").new_code == "Y"


def test_cache_errors_never_log_codes(caplog):
    class Boom:
        def __enter__(self):
            raise RuntimeError("SELECT ... WHERE code = 'SECRETCODE1'")

        def __exit__(self, *a):
            return False
    cache = ConversionCache(600, lambda: Boom())
    with caplog.at_level("WARNING", logger="crossover.protection"):
        cache.get("a", "b", "SECRETCODE1")
        cache.put("a", "b", "SECRETCODE1", RealConversion("p", "P", "X"))
    assert "RuntimeError" in caplog.text and "SECRETCODE1" not in caplog.text


def test_database_errors_hide_query_values(tmp_path):
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError
    engine = make_engine(f"sqlite:///{tmp_path}/h.db")
    with pytest.raises(DBAPIError) as err:
        with engine.connect() as conn:
            conn.execute(text("SELECT * FROM missing_table WHERE code = :c"), {"c": "SECRETCODE1"})
    assert "SECRETCODE1" not in str(err.value)


def test_forwarded_for_check_logs_only_when_enabled(client, monkeypatch, caplog):
    cat = catalog(FakeMbc())
    monkeypatch.setattr(main, "get_catalog", lambda: cat)
    with caplog.at_level("INFO", logger="crossover"):
        client.get("/api/converters", headers={"X-Forwarded-For": "6.6.6.6, 1.2.3.4"})
    assert "Forwarded-for check" not in caplog.text
    monkeypatch.setattr(settings, "log_forwarded_for", True)
    monkeypatch.setattr(settings, "trusted_proxy_count", 1)
    with caplog.at_level("INFO", logger="crossover"):
        client.get("/api/converters", headers={"X-Forwarded-For": "6.6.6.6, 1.2.3.4"})
    assert "visitor=1.2.3.4" in caplog.text
