import os

# Use a throwaway in-memory database for tests. Must be set before the app is imported.
os.environ["CROSSOVER_DATABASE_URL"] = "sqlite://"
# Never call the real OddsPapi or SportyBet from tests, even if backend/.env enables them.
os.environ["CROSSOVER_ODDSPAPI_KEY"] = ""
os.environ["CROSSOVER_SPORTYBET_ENABLED"] = "false"
# ...and never call BetRelay or ManageBetCodes either.
os.environ["CROSSOVER_BETRELAY_API_KEY"] = ""
os.environ["CROSSOVER_MBC_API_KEY"] = ""
os.environ["CROSSOVER_MBC_BASE_URL"] = "http://127.0.0.1:9/v1"  # dead port: never the real API
os.environ["CROSSOVER_CONVERSION_COUNTRY"] = "tz"
# Most tests exercise the development (demo) flows; test_strict_mode.py turns this off.
os.environ["CROSSOVER_DEMO_MODE"] = "true"

from datetime import datetime, timedelta, timezone  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.adapters import make_demo_adapter  # noqa: E402
from app.adapters.fake import FakeCompany  # noqa: E402
from app.companies import get_company  # noqa: E402
from app.teams import DEFAULT_ALIASES, TeamNames  # noqa: E402

DAY_ZERO = datetime(2030, 1, 1, tzinfo=timezone.utc)
TOLERANCE = timedelta(minutes=5)


def make_company(company_id: str) -> FakeCompany:
    """A demo company with fixed dates and a frozen clock, so tests never depend on today."""
    return make_demo_adapter(get_company(company_id), DAY_ZERO, now=lambda: DAY_ZERO)


def slip(company: FakeCompany, n: int):
    """Picks on a company's n-th demo slip (0 = short 3-pick slip, 1 = long slip)."""
    return company.read_code(company.demo_codes()[n])


@pytest.fixture
def names():
    return TeamNames(DEFAULT_ALIASES)


@pytest.fixture
def client():
    from app.db import Base, engine
    from app.main import app

    import app.main as main_module
    # Fresh cache, visitor limiter and caps for every test (they're shared objects in the app).
    main_module._conversion_cache = None
    main_module._visitor_limiter = None
    main_module._provider_budget = None
    Base.metadata.drop_all(engine)  # fresh tables for every test
    with TestClient(app) as c:      # runs startup: creates tables + default aliases
        yield c
