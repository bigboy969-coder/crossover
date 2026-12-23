"""Finding "the same match" on another company's list of fixtures.

Shared by every adapter, so a real adapter only has to fetch fixtures, not re-solve matching.
"""
from datetime import datetime, timedelta
from typing import Protocol, Sequence, TypeVar

from .teams import TeamNames


class HasFixture(Protocol):
    home: str
    away: str
    kickoff: datetime


E = TypeVar("E", bound=HasFixture)


def find_match(
    home: str,
    away: str,
    kickoff: datetime,
    candidates: Sequence[E],
    names: TeamNames,
    tolerance: timedelta,
) -> E | None:
    """Return the candidate with the same teams whose kickoff is closest, within `tolerance`.

    Teams must be in the same home/away order: swapping them would also swap what
    "HOME" and "AWAY" mean, so we never guess.
    """
    want_home, want_away = names.canonical(home), names.canonical(away)
    best: E | None = None
    best_gap: timedelta | None = None
    for c in candidates:
        if names.canonical(c.home) != want_home or names.canonical(c.away) != want_away:
            continue
        gap = abs(c.kickoff - kickoff)
        if gap <= tolerance and (best_gap is None or gap < best_gap):
            best, best_gap = c, gap
    return best
