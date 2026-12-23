"""The standard format. Core code only ever sees these types, never a company's own names."""
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

# Standard market names, and the outcomes each one allows.
MARKETS: dict[str, tuple[str, ...]] = {
    "1X2": ("HOME", "DRAW", "AWAY"),   # full-time result
    "OU_2.5": ("OVER", "UNDER"),       # total goals over/under 2.5
    "BTTS": ("YES", "NO"),             # both teams to score
}


@dataclass(frozen=True)
class Pick:
    home: str
    away: str
    kickoff: datetime  # timezone-aware (UTC)
    market: str        # a key of MARKETS
    outcome: str       # one of MARKETS[market]
    odds: float        # the odds on the company this pick came from


class Reason(str, Enum):
    """Why a pick could not be moved to the target company."""
    MATCH_NOT_OFFERED = "match_not_offered"
    MARKET_NOT_OFFERED = "market_not_offered"


REASON_TEXT = {
    Reason.MATCH_NOT_OFFERED: "Match not offered",
    Reason.MARKET_NOT_OFFERED: "Market not offered",
}


class CodeError(Exception):
    """Base for problems with a booking code. The message is safe to show to users."""


class CodeNotFound(CodeError):
    pass


class CodeExpired(CodeError):
    pass


class UnsupportedPicks(CodeError):
    """The code exists but has picks in markets Crossover can't convert yet."""


def total_odds(picks: list[Pick]) -> float | None:
    """Multiply the odds together. None for an empty slip (there is nothing to bet on)."""
    if not picks:
        return None
    total = 1.0
    for p in picks:
        total *= p.odds
    return round(total, 2)
