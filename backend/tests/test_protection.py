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
from app.db import (Base, DbProviderBudget, ProviderUsage, SessionLocal, database_is_temporary,
                    make_engine, normalize_database_url)
from app.protection import ConversionCache, VisitorLimiter, client_ip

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


def test_client_ip_trusts_forwarded_for_only_behind_proxies():
    req = FakeRequest("10.0.0.1", "6.6.6.6, 1.2.3.4")   # visitor faked 6.6.6.6; proxy added 1.2.3.4
    assert client_ip(req, 0) == "10.0.0.1"              # no proxy: ignore the header
    assert client_ip(req, 1) == "1.2.3.4"               # one proxy: rightmost entry
    assert client_ip(FakeRequest("10.0.0.1"), 1) == "10.0.0.1"


# ---- cache ----------------------------------------------------------------------------------

def test_cache_keeps_successes_for_a_short_time():
    clock = Tick()
    cache = ConversionCache(600, clock=clock)
    r = RealConversion("managebetcodes", "ManageBetCodes", "NEW1")
    cache.put("sportybet", "1xbet", " ab12 cd ", r)
    assert cache.get("sportybet", "1xbet", "AB12CD") is r
    assert cache.get("1xbet", "sportybet", "AB12CD") is None
    clock.t += 600
    assert cache.get("sportybet", "1xbet", "AB12CD") is None


# ---- daily / monthly caps in the database -------------------------------------------------

def file_budget(tmp_path, caps, now):
    engine = make_engine(f"sqlite:///{tmp_path}/usage.db")
    Base.metadata.create_all(engine)
    return DbProviderBudget(caps, sessionmaker(bind=engine), now=now), engine


def test_daily_and_monthly_caps(tmp_path):
    day = datetime(2030, 1, 1, tzinfo=timezone.utc)
    clock = type("C", (), {"t": day, "__call__": lambda self: self.t})()
    budget, _ = file_budget(tmp_path, {"betrelay": (2, 3)}, clock)
    assert budget.reserve("betrelay") is None and budget.reserve("betrelay") is None
    assert budget.reserve("betrelay") == "daily conversion limit reached"
    clock.t = day + timedelta(days=1)
    assert budget.reserve("betrelay") is None
    assert budget.reserve("betrelay") == "monthly conversion limit reached"
    assert budget.used("betrelay") == (1, 3)
    clock.t = datetime(2030, 2, 1, tzinfo=timezone.utc)
    assert budget.reserve("betrelay") is None


def test_failed_calls_give_their_slot_back(tmp_path):
    budget, _ = file_budget(tmp_path, {"managebetcodes": (1, 1)}, lambda: datetime(2030, 1, 1, tzinfo=timezone.utc))
    assert budget.reserve("managebetcodes") is None
    budget.release("managebetcodes")
    assert budget.used("managebetcodes") == (0, 0)
    assert budget.reserve("managebetcodes") is None
    assert budget.reserve("managebetcodes") == "daily conversion limit reached"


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
    assert results.count(None) <= 5
    assert budget.used("betrelay")[0] == results.count(None)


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
    assert idempotency_key("sportybet_tz", "onexbet_tz", " ab12cd ", t + 1) == k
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
