"""A hybrid company: REAL odds from OddsPapi, LOCAL booking codes.

  find_pick()  -> real fixtures and odds (oddspapi.OddsPapiClient), matched with the same
                  matcher.find_match() every adapter uses
  build_code() -> a Crossover-only code, stored in memory. It is NOT a real code on the
  read_code()     betting company's site, and it's forgotten when the server restarts.
"""
import hashlib
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from ..companies import Company
from ..matcher import find_match
from ..oddspapi import OddsPapiClient
from ..picks import CodeExpired, CodeNotFound, Pick, Reason
from ..teams import TeamNames
from .base import Adapter
from .fake import CODE_ALPHABET


@dataclass(frozen=True)
class _StoredCode:
    display: str
    picks: tuple[Pick, ...]
    expires_at: datetime  # first kickoff on the slip


def _normalize_code(code: str) -> str:
    return re.sub(r"[\s\-]", "", code).upper()


class OddsPapiAdapter(Adapter):
    has_real_odds = True

    def __init__(self, company: Company, client: OddsPapiClient, code_prefix: str,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.id = company.id
        self.name = company.display_name
        self.client = client
        self._prefix = code_prefix
        self._now = now
        self._codes: dict[str, _StoredCode] = {}
        self._lock = threading.Lock()

    def demo_codes(self) -> list[str]:
        return []

    def find_pick(self, pick: Pick, names: TeamNames, tolerance: timedelta) -> Pick | Reason:
        fixtures = self.client.fixtures_for(self.id)  # may raise OddsPapiError
        fixture = find_match(pick.home, pick.away, pick.kickoff, fixtures, names, tolerance)
        if fixture is None:
            return Reason.MATCH_NOT_OFFERED
        odds = fixture.odds.get((pick.market, pick.outcome))
        if odds is None:
            return Reason.MARKET_NOT_OFFERED
        return Pick(fixture.home, fixture.away, fixture.kickoff, pick.market, pick.outcome, odds)

    def build_code(self, picks: list[Pick]) -> str:
        """Picks should come from find_pick (the API's rebuild endpoint re-checks them)."""
        if not picks:
            raise ValueError("A slip needs at least one pick.")
        digest = hashlib.sha256(f"{self.id}|{picks!r}".encode()).digest()
        display = f"{self._prefix}-" + "".join(CODE_ALPHABET[b % len(CODE_ALPHABET)] for b in digest[:6])
        with self._lock:
            self._codes[_normalize_code(display)] = _StoredCode(
                display, tuple(picks), min(p.kickoff for p in picks))
        return display

    def read_code(self, code: str) -> list[Pick]:
        stored = self._codes.get(_normalize_code(code))
        if stored is None:
            raise CodeNotFound(
                f"{self.name} has no booking code “{code.strip()}” on Crossover. "
                f"Real {self.name} codes can't be read yet; only codes Crossover made work.")
        if stored.expires_at <= self._now():
            raise CodeExpired(
                f"Code {stored.display} on {self.name} has expired, because a match on the "
                f"slip has already started.")
        return list(stored.picks)
