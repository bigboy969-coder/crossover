"""The company registry and the demo adapter behind every company."""
import pytest

from app.adapters import get_adapter
from app.adapters.fake_data import DEMO_SETUP, TEAM_STYLES
from app.companies import COMPANIES, get_company

from .conftest import make_company

EXPECTED_NAMES = [
    "betPawa", "SportyBet", "Betway", "SportPesa", "PMbet", "Helabet", "Fansport", "Db-bet",
    "1xBet", "Coldbet", "Wasafibet", "Betsasa", "Betika", "Biko Sport", "Meridianbet",
    "Piga Bet", "Throne Bet", "Parimatch", "Soka Bet", "Premier Bet", "Leon Bet", "King Bet",
    "22bet", "Melbet", "Betwinner",
]
ALL_IDS = [c.id for c in COMPANIES]
DEMO_IDS = [cid for cid in ALL_IDS if cid in DEMO_SETUP]       # have made-up demo data
REAL_ODDS_ONLY = [cid for cid in ALL_IDS if cid not in DEMO_SETUP]  # no made-up data


def test_registry_has_all_25_companies():
    assert [c.display_name for c in COMPANIES] == EXPECTED_NAMES
    assert len(set(ALL_IDS)) == 25, "ids must be unique"
    assert all(c.country == "TZ" for c in COMPANIES)
    assert all(c.status == "demo" for c in COMPANIES)


def test_ids_are_url_safe_slugs():
    for c in COMPANIES:
        assert c.id == c.id.lower() and c.id.isalnum(), c.id


@pytest.mark.parametrize("company_id", DEMO_IDS)
def test_every_demo_company_loads_an_adapter(company_id):
    adapter = get_adapter(company_id)
    assert adapter is not None
    assert adapter.id == company_id
    assert adapter.name == get_company(company_id).display_name


@pytest.mark.parametrize("company_id", DEMO_IDS)
def test_every_demo_company_has_working_demo_codes(company_id):
    company = make_company(company_id)
    codes = company.demo_codes()
    assert len(codes) == 2
    assert len(company.read_code(codes[0])) == 3     # short slip
    assert len(company.read_code(codes[1])) >= 7     # long slip
    assert all(c.startswith(DEMO_SETUP[company_id]["prefix"] + "-") for c in codes)


def test_every_company_has_demo_data_or_an_oddspapi_slug():
    from app.oddspapi import BOOKMAKER_SLUGS
    assert set(DEMO_SETUP) <= set(ALL_IDS)
    from app.adapters.mbc_adapter import MBC_SLUGS
    assert REAL_ODDS_ONLY == ["22bet", "melbet", "betwinner"]
    assert "22bet" in BOOKMAKER_SLUGS and "melbet" in BOOKMAKER_SLUGS   # real odds (OddsPapi)
    assert MBC_SLUGS["tz"]["betwinner"] == "betwinner"                  # real codes (ManageBetCodes)


@pytest.mark.parametrize("company_id", REAL_ODDS_ONLY)
def test_real_odds_only_company_has_no_adapter_without_a_key(company_id):
    """Tests run with no OddsPapi key: 22bet/Melbet have no demo data, so no adapter."""
    assert get_company(company_id).country == "TZ"
    assert get_adapter(company_id) is None


def test_unknown_company_has_no_adapter():
    assert get_company("not-a-company") is None
    assert get_adapter("not-a-company") is None


@pytest.mark.parametrize("style", list(TEAM_STYLES))
def test_every_team_spelling_reduces_to_its_canonical_name(style, names):
    for canonical, spelling in TEAM_STYLES[style].items():
        assert names.canonical(spelling) == canonical, f"{style}: {spelling!r}"
