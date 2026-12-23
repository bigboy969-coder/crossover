"""MADE-UP data behind every "demo" company.

FAKE DATA ONLY. Nothing here was copied from a real betting company: the fixtures, odds,
market IDs, outcome labels and booking codes are all invented. The company names come from
companies.py; each demo company is just a different mix of the invented "styles" below,
so that conversions between them exercise the real matching problems:
  - different market IDs and outcome labels      (MARKET_STYLES)
  - different team spellings                      (TEAM_STYLES)
  - matches a company doesn't list                ("drops" in DEMO_SETUP)
  - a market missing on one match                 ("missing" in DEMO_SETUP)
  - kickoffs listed a few minutes off             ("shift" in DEMO_SETUP)
  - slightly different odds                       (fake.py tweaks odds per company)

Fixture dates are relative to the day the server starts ("day 1" = tomorrow), so the
demo codes never go stale. Times are UTC (Tanzania is UTC+3).
"""
import hashlib

from ..companies import Company
from .fake import CODE_ALPHABET

# ---------------------------------------------------------------------------------------
# 1. The made-up fixture list everyone draws from (canonical team names, base odds).
WORLD: dict[str, dict] = {}


def _fixture(key, home, away, day, hhmm, x12, ou, btts):
    hour, minute = map(int, hhmm.split(":"))
    WORLD[key] = {
        "home": home, "away": away, "day": day, "hour": hour, "minute": minute,
        "odds": {
            ("1X2", "HOME"): x12[0], ("1X2", "DRAW"): x12[1], ("1X2", "AWAY"): x12[2],
            ("OU_2.5", "OVER"): ou[0], ("OU_2.5", "UNDER"): ou[1],
            ("BTTS", "YES"): btts[0], ("BTTS", "NO"): btts[1],
        },
    }


_fixture("mun-liv", "manchester united", "liverpool", 1, "15:00", (2.10, 3.40, 3.30), (1.75, 2.05), (1.70, 2.10))
_fixture("ars-tot", "arsenal", "tottenham", 1, "17:30", (1.65, 4.00, 4.80), (1.75, 2.05), (1.80, 1.95))
_fixture("bay-dor", "bayern munich", "borussia dortmund", 1, "18:30", (1.55, 4.40, 5.20), (1.45, 2.70), (1.60, 2.25))
_fixture("che-eve", "chelsea", "everton", 2, "20:00", (1.60, 3.90, 5.50), (1.90, 1.90), (1.95, 1.80))
_fixture("sim-yan", "simba sc", "young africans", 2, "13:00", (2.60, 2.90, 2.80), (2.40, 1.55), (2.10, 1.70))
_fixture("azm-coa", "azam fc", "coastal union", 3, "13:00", (1.70, 3.40, 4.90), (2.20, 1.65), (2.30, 1.55))
_fixture("rma-bar", "real madrid", "barcelona", 3, "20:00", (2.30, 3.70, 2.85), (1.50, 2.55), (1.50, 2.50))
_fixture("mil-int", "ac milan", "inter", 4, "19:45", (3.10, 3.30, 2.30), (1.95, 1.85), (1.75, 2.05))
_fixture("eve-mun", "everton", "manchester united", 5, "15:00", (3.50, 3.50, 2.05), (1.85, 1.95), (1.75, 2.05))
_fixture("yan-azm", "young africans", "azam fc", 5, "16:00", (1.95, 3.20, 3.80), (2.30, 1.60), (2.10, 1.70))

# ---------------------------------------------------------------------------------------
# 2. Invented ways of naming markets and outcomes. ("market_ids": standard -> company ID)
MARKET_STYLES: dict[str, dict] = {
    "numeric": {
        "market_ids": {"1X2": "1", "OU_2.5": "18_2.5", "BTTS": "29"},
        "outcome_labels": {
            "1X2": {"HOME": "Home", "DRAW": "Draw", "AWAY": "Away"},
            "OU_2.5": {"OVER": "Over", "UNDER": "Under"},
            "BTTS": {"YES": "Yes", "NO": "No"},
        },
    },
    # No "both teams to score" market at all.
    "verbose": {
        "market_ids": {"1X2": "MATCH_RESULT", "OU_2.5": "TOTAL_GOALS_2.5"},
        "outcome_labels": {
            "1X2": {"HOME": "1", "DRAW": "X", "AWAY": "2"},
            "OU_2.5": {"OVER": "Over 2.5", "UNDER": "Under 2.5"},
        },
    },
    "short": {
        "market_ids": {"1X2": "FT1X2", "OU_2.5": "OU25", "BTTS": "GG_NG"},
        "outcome_labels": {
            "1X2": {"HOME": "H", "DRAW": "D", "AWAY": "A"},
            "OU_2.5": {"OVER": "O", "UNDER": "U"},
            "BTTS": {"YES": "GG", "NO": "NG"},
        },
    },
    "swahili": {
        "market_ids": {"1X2": "MATOKEO", "OU_2.5": "MAGOLI_2.5", "BTTS": "TIMU_ZOTE_KUFUNGA"},
        "outcome_labels": {
            "1X2": {"HOME": "Nyumbani", "DRAW": "Sare", "AWAY": "Ugenini"},
            "OU_2.5": {"OVER": "Zaidi ya 2.5", "UNDER": "Chini ya 2.5"},
            "BTTS": {"YES": "Ndiyo", "NO": "Hapana"},
        },
    },
    "coded": {
        "market_ids": {"1X2": "M1", "OU_2.5": "M5", "BTTS": "M8"},
        "outcome_labels": {
            "1X2": {"HOME": "1", "DRAW": "X", "AWAY": "2"},
            "OU_2.5": {"OVER": "+2.5", "UNDER": "-2.5"},
            "BTTS": {"YES": "Y", "NO": "N"},
        },
    },
}

# ---------------------------------------------------------------------------------------
# 3. Different spellings of the same teams. Every spelling must reduce to the canonical
#    name through teams.normalize() + the alias table (teams.DEFAULT_ALIASES).
TEAM_STYLES: dict[str, dict[str, str]] = {
    "short": {
        "manchester united": "Man Utd", "liverpool": "Liverpool", "arsenal": "Arsenal",
        "tottenham": "Spurs", "chelsea": "Chelsea", "everton": "Everton",
        "simba sc": "Simba", "young africans": "Yanga", "azam fc": "Azam",
        "coastal union": "Coastal Union", "real madrid": "Real Madrid", "barcelona": "Barcelona",
        "bayern munich": "Bayern", "borussia dortmund": "Dortmund", "ac milan": "AC Milan",
        "inter": "Inter",
    },
    "full": {
        "manchester united": "Manchester United", "liverpool": "Liverpool FC",
        "arsenal": "Arsenal FC", "tottenham": "Tottenham Hotspur", "chelsea": "Chelsea FC",
        "everton": "Everton FC", "simba sc": "Simba SC", "young africans": "Young Africans SC",
        "azam fc": "Azam FC", "coastal union": "Coastal Union FC", "real madrid": "Real Madrid CF",
        "barcelona": "FC Barcelona", "bayern munich": "Bayern München",
        "borussia dortmund": "Borussia Dortmund", "ac milan": "AC Milan", "inter": "Inter Milan",
    },
    "alt": {
        "manchester united": "Man United", "liverpool": "Liverpool", "arsenal": "Arsenal",
        "tottenham": "Tottenham", "chelsea": "Chelsea", "everton": "Everton",
        "simba sc": "Simba Sports Club", "young africans": "Young Africans",
        "azam fc": "Azam FC", "coastal union": "Coastal Union", "real madrid": "R. Madrid",
        "barcelona": "Barca", "bayern munich": "Bayern Munich", "borussia dortmund": "B. Dortmund",
        "ac milan": "Milan", "inter": "Internazionale",
    },
    "caps": {
        "manchester united": "MAN UTD", "liverpool": "LIVERPOOL", "arsenal": "ARSENAL",
        "tottenham": "TOTTENHAM", "chelsea": "CHELSEA", "everton": "EVERTON",
        "simba sc": "SIMBA SC", "young africans": "YANGA SC", "azam fc": "AZAM FC",
        "coastal union": "COASTAL UNION", "real madrid": "REAL MADRID", "barcelona": "BARCELONA",
        "bayern munich": "BAYERN MUNICH", "borussia dortmund": "DORTMUND", "ac milan": "AC MILAN",
        "inter": "INTER MILAN",
    },
}

# ---------------------------------------------------------------------------------------
# 4. One row per demo company: which styles it mixes and which gaps it has.
#    prefix  - start of its (invented) booking codes
#    drops   - matches it doesn't list            -> "match not offered"
#    missing - (match, market) it doesn't offer   -> "market not offered"
#    shift   - kickoffs listed N minutes off (within the 5-minute tolerance)
#    The "verbose" market style has no BTTS market, so BTTS picks never move to those.
DEMO_SETUP: dict[str, dict] = {
    "betpawa":     dict(prefix="BPW", markets="numeric", teams="short", drops=["rma-bar"]),
    "sportybet":   dict(prefix="SPB", markets="short",   teams="alt",   drops=["azm-coa"],
                        missing=[("sim-yan", "OU_2.5")], shift={"mun-liv": 3}),
    "betway":      dict(prefix="BWY", markets="verbose", teams="full",  drops=["che-eve"]),
    "sportpesa":   dict(prefix="SPS", markets="swahili", teams="caps",  drops=["mil-int"],
                        shift={"bay-dor": 2}),
    "pmbet":       dict(prefix="PMB", markets="coded",   teams="full",  drops=["eve-mun"],
                        missing=[("yan-azm", "BTTS")]),
    "helabet":     dict(prefix="HLB", markets="numeric", teams="alt",   drops=["sim-yan"]),
    "fansport":    dict(prefix="FNS", markets="short",   teams="full",  drops=["ars-tot"],
                        shift={"che-eve": -3}),
    "dbbet":       dict(prefix="DBB", markets="verbose", teams="alt",   drops=["yan-azm", "rma-bar"]),
    "1xbet":       dict(prefix="XBT", markets="coded",   teams="short", drops=[],
                        missing=[("azm-coa", "OU_2.5")]),
    "coldbet":     dict(prefix="CLB", markets="swahili", teams="full",  drops=["bay-dor"]),
    "wasafibet":   dict(prefix="WSF", markets="numeric", teams="caps",  drops=["azm-coa"],
                        shift={"sim-yan": 4}),
    "betsasa":     dict(prefix="BSS", markets="short",   teams="short", drops=["mun-liv"]),
    "betika":      dict(prefix="BTK", markets="swahili", teams="alt",   drops=["che-eve"],
                        missing=[("mil-int", "BTTS")]),
    "bikosport":   dict(prefix="BKS", markets="verbose", teams="short", drops=["eve-mun"]),
    "meridianbet": dict(prefix="MRD", markets="coded",   teams="alt",   drops=["ars-tot"],
                        shift={"rma-bar": 2}),
    "pigabet":     dict(prefix="PGB", markets="numeric", teams="full",  drops=["mil-int", "yan-azm"]),
    "thronebet":   dict(prefix="THB", markets="short",   teams="caps",  drops=["bay-dor"]),
    "parimatch":   dict(prefix="PRM", markets="swahili", teams="short", drops=["rma-bar"],
                        missing=[("che-eve", "OU_2.5")]),
    "sokabet":     dict(prefix="SKB", markets="verbose", teams="caps",  drops=["sim-yan"],
                        shift={"mun-liv": -2}),
    "premierbet":  dict(prefix="PRB", markets="coded",   teams="caps",  drops=["azm-coa"]),
    "leonbet":     dict(prefix="LNB", markets="numeric", teams="short", drops=["che-eve"]),
    "kingbet":     dict(prefix="KGB", markets="short",   teams="alt",   drops=["mil-int"],
                        missing=[("ars-tot", "BTTS")], shift={"yan-azm": 3}),
}

# Picks used to fill the generated demo slips, tried in order until one is offered.
_SHORT_SLIP = [("1X2", "HOME"), ("OU_2.5", "OVER"), ("1X2", "AWAY")]
_LONG_CYCLE = [("1X2", "HOME"), ("OU_2.5", "OVER"), ("BTTS", "YES"), ("1X2", "DRAW"),
               ("OU_2.5", "UNDER"), ("1X2", "AWAY"), ("BTTS", "NO")]


def _code(prefix: str, company_id: str, n: int) -> str:
    digest = hashlib.sha256(f"seed|{company_id}|{n}".encode()).digest()
    return prefix + "-" + "".join(CODE_ALPHABET[b % len(CODE_ALPHABET)] for b in digest[:6])


def demo_config(company: Company) -> dict:
    """Everything FakeCompany needs to pretend to be this company (see CompanyConfig)."""
    setup = DEMO_SETUP[company.id]
    style = MARKET_STYLES[setup["markets"]]
    missing = set(setup.get("missing", []))
    fixtures = [key for key in WORLD if key not in setup["drops"]]

    def offered(fixture: str, market: str) -> bool:
        return market in style["market_ids"] and (fixture, market) not in missing

    def leg(fixture: str, wanted: list[tuple[str, str]]) -> tuple[str, str, str]:
        market, outcome = next((m, o) for m, o in wanted if offered(fixture, m))
        return (fixture, market, outcome)

    # Every company gets three demo slips: a short one, a long one, and an expired one.
    start = list(DEMO_SETUP).index(company.id)
    short = [leg(f, [pick, ("1X2", "HOME")]) for f, pick in zip(fixtures, _SHORT_SLIP)]
    long_ = [leg(f, _LONG_CYCLE[(start + i) % 7:] + _LONG_CYCLE)
             for i, f in enumerate(fixtures)]
    seed_codes = [
        (_code(setup["prefix"], company.id, 1), short, False),
        (_code(setup["prefix"], company.id, 2), long_, False),
        (_code(setup["prefix"], company.id, 3), [leg(fixtures[0], _LONG_CYCLE)], True),
    ]

    return dict(
        id=company.id,
        name=company.display_name,
        code_prefix=setup["prefix"],
        market_ids=style["market_ids"],
        outcome_labels=style["outcome_labels"],
        team_names=TEAM_STYLES[setup["teams"]],
        fixtures=fixtures,
        missing_markets=missing,
        kickoff_shift_minutes=setup.get("shift", {}),
        seed_codes=seed_codes,
    )
