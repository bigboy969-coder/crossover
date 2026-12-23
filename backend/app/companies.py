"""The company registry: every betting company Crossover knows about.

status tells the rest of the app how far each integration has got:
  "live"    - a real adapter talks to the company's official API
  "demo"    - a demo adapter with MADE-UP fixtures, odds and codes (adapters/fake_data.py)
  "planned" - listed, but no adapter yet, so conversions are refused

None of these companies has a real integration yet, so every one is "demo".
Crossover is not affiliated with any of them.
"""
from dataclasses import dataclass
from typing import Literal

Status = Literal["live", "demo", "planned"]


@dataclass(frozen=True)
class Company:
    id: str            # stable slug used by the API, e.g. "sportybet"
    display_name: str  # what users see, e.g. "SportyBet"
    country: str       # ISO country code
    status: Status


def _tz_demo(id: str, display_name: str) -> Company:
    return Company(id=id, display_name=display_name, country="TZ", status="demo")


COMPANIES: list[Company] = [
    _tz_demo("betpawa", "betPawa"),
    _tz_demo("sportybet", "SportyBet"),
    _tz_demo("betway", "Betway"),
    _tz_demo("sportpesa", "SportPesa"),
    _tz_demo("pmbet", "PMbet"),
    _tz_demo("helabet", "Helabet"),
    _tz_demo("fansport", "Fansport"),
    _tz_demo("dbbet", "Db-bet"),
    _tz_demo("1xbet", "1xBet"),
    _tz_demo("coldbet", "Coldbet"),
    _tz_demo("wasafibet", "Wasafibet"),
    _tz_demo("betsasa", "Betsasa"),
    _tz_demo("betika", "Betika"),
    _tz_demo("bikosport", "Biko Sport"),
    _tz_demo("meridianbet", "Meridianbet"),
    _tz_demo("pigabet", "Piga Bet"),
    _tz_demo("thronebet", "Throne Bet"),
    _tz_demo("parimatch", "Parimatch"),
    _tz_demo("sokabet", "Soka Bet"),
    _tz_demo("premierbet", "Premier Bet"),
    _tz_demo("leonbet", "Leon Bet"),
    _tz_demo("kingbet", "King Bet"),
    # Real odds via OddsPapi (oddspapi.BOOKMAKER_SLUGS) but no made-up demo data, so with
    # no OddsPapi key they're listed but can't convert. Status stays "demo" because their
    # booking codes are still Crossover-only; "live" is for real-code integrations.
    _tz_demo("22bet", "22bet"),
    _tz_demo("melbet", "Melbet"),
    # Conversion only (ManageBetCodes key "betwinner"); no odds feed and no demo data.
    _tz_demo("betwinner", "Betwinner"),
]

_BY_ID = {c.id: c for c in COMPANIES}


def get_company(company_id: str) -> Company | None:
    return _BY_ID.get(company_id)
