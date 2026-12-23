"""A configurable fake betting company. FAKE DATA ONLY: nothing here talks to a real company.

Each FakeCompany pretends to be a company's server: it has its own fixture list (with its
own team spellings, market IDs, outcome labels and odds) and its own stored booking codes.
The data that makes the three companies different lives in fake_data.py.
"""
import hashlib
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from ..matcher import find_match
from ..picks import CodeExpired, CodeNotFound, Pick, Reason
from ..teams import TeamNames
from .base import Adapter

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I, easy to read aloud


@dataclass
class Listing:
    """One fixture as this company shows it."""
    event_id: str
    home: str
    away: str
    kickoff: datetime
    markets: dict[str, dict[str, float]]  # company market id -> company outcome label -> odds


@dataclass
class StoredCode:
    display: str
    legs: list[tuple[str, str, str]]  # (event_id, company market id, company outcome label)
    expires_at: datetime


@dataclass
class CompanyConfig:
    id: str
    name: str
    market_ids: dict[str, str]                    # standard market -> company market id
    outcome_labels: dict[str, dict[str, str]]     # standard market -> standard outcome -> label
    team_names: dict[str, str]                    # canonical team -> company spelling
    fixtures: list[str]                           # world fixture keys this company offers
    code_prefix: str                              # booking codes look like "<PREFIX>-7K2Q9X"
    missing_markets: set[tuple[str, str]] = field(default_factory=set)  # (fixture, std market)
    kickoff_shift_minutes: dict[str, int] = field(default_factory=dict)
    # (display code, [(fixture key, std market, std outcome)], already expired?)
    seed_codes: list[tuple[str, list[tuple[str, str, str]], bool]] = field(default_factory=list)


def _normalize_code(code: str) -> str:
    return re.sub(r"[\s\-]", "", code).upper()


def _odds_tweak(company_id: str, fixture: str, market: str, outcome: str, base: float) -> float:
    """Shift base odds a little, differently per company, but the same on every run."""
    h = hashlib.sha256(f"{company_id}|{fixture}|{market}|{outcome}".encode()).digest()[0]
    delta = (-0.10, -0.05, 0.0, 0.0, 0.0, 0.05, 0.10)[h % 7]
    return round(max(1.01, base + delta), 2)


class FakeCompany(Adapter):
    def __init__(
        self,
        config: CompanyConfig,
        world: dict[str, dict],
        day_zero: datetime,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ):
        self.id = config.id
        self.name = config.name
        self._cfg = config
        self._now = now
        self._lock = threading.Lock()
        self._listings: dict[str, Listing] = {}
        self._codes: dict[str, StoredCode] = {}
        # reverse lookups: company market id -> standard, and label -> standard outcome
        self._std_market = {cid: std for std, cid in config.market_ids.items()}
        self._std_outcome = {
            (config.market_ids[std], label): out
            for std, labels in config.outcome_labels.items()
            if std in config.market_ids
            for out, label in labels.items()
        }

        for key in config.fixtures:
            fx = world[key]
            kickoff = day_zero + timedelta(days=fx["day"], hours=fx["hour"], minutes=fx["minute"])
            kickoff += timedelta(minutes=config.kickoff_shift_minutes.get(key, 0))
            markets: dict[str, dict[str, float]] = {}
            for (std_market, std_outcome), base in fx["odds"].items():
                if std_market not in config.market_ids or (key, std_market) in config.missing_markets:
                    continue
                mid = config.market_ids[std_market]
                label = config.outcome_labels[std_market][std_outcome]
                markets.setdefault(mid, {})[label] = _odds_tweak(
                    config.id, key, std_market, std_outcome, base)
            self._listings[key] = Listing(
                event_id=key,
                home=config.team_names[fx["home"]],
                away=config.team_names[fx["away"]],
                kickoff=kickoff,
                markets=markets,
            )

        for display, legs, expired in config.seed_codes:
            company_legs = [
                (fixture, config.market_ids[m], config.outcome_labels[m][o]) for fixture, m, o in legs
            ]
            if expired:
                expires_at = self._now() - timedelta(days=1)
            else:
                expires_at = min(self._listings[f].kickoff for f, _, _ in legs)
            self._codes[_normalize_code(display)] = StoredCode(display, company_legs, expires_at)

    # ---- Adapter contract -------------------------------------------------

    def demo_codes(self) -> list[str]:
        """The pre-made codes that still work (newly built codes are not listed)."""
        return [display for display, _, _ in self._cfg.seed_codes
                if self._codes[_normalize_code(display)].expires_at > self._now()]

    def read_code(self, code: str) -> list[Pick]:
        stored = self._codes.get(_normalize_code(code))
        if stored is None:
            raise CodeNotFound(
                f"{self.name} has no booking code “{code.strip()}”. Check it for typos.")
        if stored.expires_at <= self._now():
            raise CodeExpired(
                f"Code {stored.display} on {self.name} has expired, usually because a match "
                f"on the slip has already started.")
        picks = []
        for event_id, market_id, label in stored.legs:
            listing = self._listings[event_id]
            picks.append(Pick(
                home=listing.home,
                away=listing.away,
                kickoff=listing.kickoff,
                market=self._std_market[market_id],
                outcome=self._std_outcome[(market_id, label)],
                odds=listing.markets[market_id][label],
            ))
        return picks

    def find_pick(self, pick: Pick, names: TeamNames, tolerance: timedelta) -> Pick | Reason:
        listing = find_match(pick.home, pick.away, pick.kickoff,
                             list(self._listings.values()), names, tolerance)
        if listing is None:
            return Reason.MATCH_NOT_OFFERED
        odds = self._odds_for(listing, pick.market, pick.outcome)
        if odds is None:
            return Reason.MARKET_NOT_OFFERED
        return Pick(listing.home, listing.away, listing.kickoff, pick.market, pick.outcome, odds)

    def build_code(self, picks: list[Pick]) -> str:
        if not picks:
            raise ValueError("A slip needs at least one pick.")
        legs, kickoffs = [], []
        for p in picks:
            listing = next((l for l in self._listings.values()
                            if (l.home, l.away, l.kickoff) == (p.home, p.away, p.kickoff)), None)
            if listing is None or self._odds_for(listing, p.market, p.outcome) is None:
                raise ValueError(f"{p.home} v {p.away} ({p.market} {p.outcome}) "
                                 f"is not offered on {self.name}.")
            mid = self._cfg.market_ids[p.market]
            legs.append((listing.event_id, mid, self._cfg.outcome_labels[p.market][p.outcome]))
            kickoffs.append(listing.kickoff)

        with self._lock:
            salt = 0
            while True:
                display = self._make_code(legs, salt)
                existing = self._codes.get(_normalize_code(display))
                if existing is None or existing.legs == legs:
                    break
                salt += 1  # extremely unlikely clash with a different slip: try again
            self._codes[_normalize_code(display)] = StoredCode(display, legs, min(kickoffs))
        return display

    def fixtures(self) -> list[tuple[Listing, dict[tuple[str, str], float]]]:
        """Upcoming listings with odds in standard terms, sorted by kickoff."""
        now = self._now()
        out = []
        for listing in sorted(self._listings.values(), key=lambda l: l.kickoff):
            if listing.kickoff <= now:
                continue
            odds = {(self._std_market[mid], self._std_outcome[(mid, label)]): price
                    for mid, outcomes in listing.markets.items() for label, price in outcomes.items()}
            out.append((listing, odds))
        return out

    # ---- helpers ----------------------------------------------------------

    def _odds_for(self, listing: Listing, market: str, outcome: str) -> float | None:
        mid = self._cfg.market_ids.get(market)
        label = self._cfg.outcome_labels.get(market, {}).get(outcome)
        if mid is None or label is None:
            return None
        return listing.markets.get(mid, {}).get(label)

    def _make_code(self, legs: list[tuple[str, str, str]], salt: int) -> str:
        """Same slip -> same code, like the prototype's hash."""
        digest = hashlib.sha256(f"{self.id}|{salt}|{legs!r}".encode()).digest()
        chars = "".join(CODE_ALPHABET[b % len(CODE_ALPHABET)] for b in digest[:6])
        return f"{self._cfg.code_prefix}-{chars}"
