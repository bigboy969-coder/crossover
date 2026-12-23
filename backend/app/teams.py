"""Team-name matching: every company spells teams differently ("Man Utd", "Manchester United").

We reduce every name to one canonical spelling:
  1. normalize()  -> lowercase, no accents, no dots, single spaces
  2. alias table  -> "man utd" -> "manchester united"
The alias table lives in the database (team_aliases) and grows over time from the
unmatched-picks log. DEFAULT_ALIASES seeds it on first start.
"""
import re
import unicodedata

DEFAULT_ALIASES: dict[str, str] = {
    # alias (already normalized)  ->  canonical name
    "man utd": "manchester united",
    "man united": "manchester united",
    "manchester united fc": "manchester united",
    "liverpool fc": "liverpool",
    "arsenal fc": "arsenal",
    "spurs": "tottenham",
    "tottenham hotspur": "tottenham",
    "chelsea fc": "chelsea",
    "everton fc": "everton",
    "simba": "simba sc",
    "simba sports club": "simba sc",
    "yanga": "young africans",
    "yanga sc": "young africans",
    "young africans sc": "young africans",
    "azam": "azam fc",
    "coastal union fc": "coastal union",
    "real madrid cf": "real madrid",
    "r madrid": "real madrid",
    "fc barcelona": "barcelona",
    "barca": "barcelona",
    "bayern": "bayern munich",
    "bayern munchen": "bayern munich",
    "dortmund": "borussia dortmund",
    "b dortmund": "borussia dortmund",
    "milan": "ac milan",
    "inter milan": "inter",
    "internazionale": "inter",
}


def normalize(name: str) -> str:
    """'  Bayern München. ' -> 'bayern munchen'"""
    no_accents = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    cleaned = no_accents.lower().replace(".", " ")
    return re.sub(r"\s+", " ", cleaned).strip()


class TeamNames:
    """Turns any company's spelling of a team into the canonical name."""

    def __init__(self, aliases: dict[str, str]):
        self._aliases = {normalize(k): normalize(v) for k, v in aliases.items()}

    def canonical(self, name: str) -> str:
        n = normalize(name)
        return self._aliases.get(n, n)

    def same_team(self, a: str, b: str) -> bool:
        return self.canonical(a) == self.canonical(b)
