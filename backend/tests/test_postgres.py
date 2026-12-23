"""The caps and the conversion cache on REAL Postgres (what Render uses).

Skipped unless CROSSOVER_TEST_POSTGRES_URL points at a throwaway Postgres database, e.g.
  CROSSOVER_TEST_POSTGRES_URL='postgresql://user@/crossover_test?host=/tmp/pg&port=55432' pytest
The tables are created at the start and dropped at the end.
"""
import os
import threading
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import inspect
from sqlalchemy.orm import sessionmaker

from app.adapters.code_converters import RealConversion, RealSelection
from app.db import Base, DbProviderBudget, Reservation, make_engine
from app.protection import ConversionCache

URL = os.environ.get("CROSSOVER_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not URL, reason="set CROSSOVER_TEST_POSTGRES_URL to run")


@pytest.fixture
def pg():
    engine = make_engine(URL)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_driver_and_tables(pg):
    assert pg.dialect.name == "postgresql" and pg.dialect.driver == "psycopg"
    assert {"provider_usage", "conversion_cache", "oddspapi_usage"} <= set(inspect(pg).get_table_names())


def test_caps_on_postgres(pg):
    clock = type("C", (), {"t": datetime(2030, 1, 31, 23, 59, tzinfo=timezone.utc),
                           "__call__": lambda self: self.t})()
    budget = DbProviderBudget({"managebetcodes": (2, 3)}, sessionmaker(bind=pg), now=clock)
    a = budget.reserve("managebetcodes")
    b = budget.reserve("managebetcodes")
    assert isinstance(a, Reservation) and isinstance(b, Reservation)
    assert budget.reserve("managebetcodes") == "daily conversion limit reached"
    clock.t += timedelta(minutes=2)                       # next day (and month)
    budget.release(b)                                     # undoes 31 Jan, not 1 Feb
    assert budget.used("managebetcodes") == (0, 0)
    clock.t -= timedelta(minutes=2)
    assert budget.used("managebetcodes") == (1, 1)


def test_parallel_requests_never_overshoot_on_postgres(pg):
    budget = DbProviderBudget({"betrelay": (5, 50)}, sessionmaker(bind=pg),
                              now=lambda: datetime(2030, 1, 1, tzinfo=timezone.utc))
    results, start = [], threading.Barrier(20)

    def worker():
        start.wait()
        results.append(budget.reserve("betrelay"))

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    taken = sum(isinstance(r, Reservation) for r in results)
    assert taken == 5                                     # exactly the cap, never more
    assert budget.used("betrelay") == (5, 5)


def test_caps_and_cache_survive_a_restart_on_postgres(pg):
    now = lambda: datetime(2030, 1, 1, tzinfo=timezone.utc)  # noqa: E731
    DbProviderBudget({"managebetcodes": (2, 2)}, sessionmaker(bind=pg), now=now).reserve("managebetcodes")
    ConversionCache(600, sessionmaker(bind=pg), clock=lambda: 1000.0).put(
        "sportybet", "1xbet", "AB12CD",
        RealConversion("betrelay", "BetRelay", "NEW1",
                       selections=[RealSelection("Simba", "Yanga", "1X2", "Home", 2.5, 2.6)]))
    pg.dispose()                                          # "restart"
    fresh = make_engine(URL)
    try:
        assert DbProviderBudget({"managebetcodes": (2, 2)}, sessionmaker(bind=fresh),
                                now=now).used("managebetcodes") == (1, 1)
        hit = ConversionCache(600, sessionmaker(bind=fresh), clock=lambda: 1001.0).get(
            "sportybet", "1xbet", "AB12CD")
        assert hit.new_code == "NEW1" and hit.selections[0].home == "Simba"
    finally:
        fresh.dispose()


def test_cache_put_twice_and_expiry_on_postgres(pg):
    clock = type("T", (), {"t": 1000.0, "__call__": lambda self: self.t})()
    cache = ConversionCache(60, sessionmaker(bind=pg), clock=clock)
    cache.put("a", "b", "C1", RealConversion("p", "P", "X"))
    cache.put("a", "b", "C1", RealConversion("p", "P", "Y"))      # overwrite, no error
    assert cache.get("a", "b", "C1").new_code == "Y"
    clock.t += 61
    assert cache.get("a", "b", "C1") is None
