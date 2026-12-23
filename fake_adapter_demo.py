"""Fake betting-company adapters: the whole conversion flow with no real company involved.

Run it:  python3 fake_adapter_demo.py
"""
import hashlib
from abc import ABC, abstractmethod
from dataclasses import dataclass


# ---------- 1. The standard format: your core code only ever sees this ----------
@dataclass(frozen=True)
class Pick:
    home: str
    away: str
    kickoff: str   # e.g. "2026-11-22 15:00"
    market: str    # standard names: "1X2" or "OU_2.5"
    outcome: str   # standard names: HOME / DRAW / AWAY or OVER / UNDER
    odds: float    # the odds on the company this pick came from


# ---------- 2. Team name aliases (grows over time from your unmatched log) ----------
ALIASES = {
    "man utd": "manchester united",
    "man united": "manchester united",
    "spurs": "tottenham",
    "tottenham hotspur": "tottenham",
}


def norm(name: str) -> str:
    n = name.strip().lower()
    return ALIASES.get(n, n)


# ---------- 3. The adapter contract: every betting company implements these 3 ----------
class Adapter(ABC):
    name: str

    @abstractmethod
    def read_code(self, code: str) -> list[Pick]:
        """Booking code in, standard picks out."""

    @abstractmethod
    def find_pick(self, pick: Pick) -> Pick | None:
        """Does this company offer the same match + market + outcome? Return it with ITS odds, or None."""

    @abstractmethod
    def build_code(self, picks: list[Pick]) -> str:
        """Standard picks in, new booking code out."""


# ---------- 4. Fake source company: speaks its own "language" ----------
class FakeSporty(Adapter):
    name = "FakeSporty"

    # Pretend this is what the company's server stores for each code.
    # Note its own names: market "1", "18_2.5", pick "Home", "Man Utd".
    CODES = {
        "ABC123": [
            {"home": "Man Utd", "away": "Liverpool", "time": "2026-11-22 15:00",
             "mkt": "1", "pick": "Home", "odds": 2.10},
            {"home": "Arsenal", "away": "Spurs", "time": "2026-11-22 17:30",
             "mkt": "18_2.5", "pick": "Over", "odds": 1.75},
            {"home": "Chelsea", "away": "Everton", "time": "2026-11-23 20:00",
             "mkt": "1", "pick": "Away", "odds": 3.60},
        ]
    }
    MARKETS = {"1": "1X2", "18_2.5": "OU_2.5"}          # their market IDs -> standard
    OUTCOMES = {"Home": "HOME", "Draw": "DRAW", "Away": "AWAY",
                "Over": "OVER", "Under": "UNDER"}         # their pick names -> standard

    def read_code(self, code):
        legs = self.CODES.get(code)
        if legs is None:
            raise ValueError(f"{self.name}: code {code} not found or expired")
        return [
            Pick(l["home"], l["away"], l["time"],
                 self.MARKETS[l["mkt"]], self.OUTCOMES[l["pick"]], l["odds"])
            for l in legs
        ]

    def find_pick(self, pick):
        raise NotImplementedError("demo: this company is only used as a source")

    def build_code(self, picks):
        raise NotImplementedError("demo: this company is only used as a source")


# ---------- 5. Fake target company: different odds, different names, missing a match ----------
class FakeBetway(Adapter):
    name = "FakeBetway"

    # What this company currently offers, keyed by (home, away, kickoff).
    # Chelsea v Everton is NOT listed on purpose, so one pick won't match.
    FIXTURES = {
        ("manchester united", "liverpool", "2026-11-22 15:00"): {
            ("1X2", "HOME"): 2.05, ("1X2", "DRAW"): 3.40, ("1X2", "AWAY"): 3.30,
        },
        ("arsenal", "tottenham", "2026-11-22 17:30"): {
            ("OU_2.5", "OVER"): 1.80, ("OU_2.5", "UNDER"): 2.00,
        },
    }

    def read_code(self, code):
        raise NotImplementedError("demo: this company is only used as a target")

    def find_pick(self, pick):
        key = (norm(pick.home), norm(pick.away), pick.kickoff)  # real life: allow a few minutes' difference
        odds = self.FIXTURES.get(key, {}).get((pick.market, pick.outcome))
        if odds is None:
            return None
        return Pick(pick.home, pick.away, pick.kickoff, pick.market, pick.outcome, odds)

    def build_code(self, picks):
        digest = hashlib.md5(repr(picks).encode()).hexdigest()[:6].upper()
        return f"BW-{digest}"


# ---------- 6. The conversion flow: it never touches company-specific details ----------
def total_odds(picks):
    total = 1.0
    for p in picks:
        total *= p.odds
    return round(total, 2)


def convert(code, source: Adapter, target: Adapter):
    original = source.read_code(code)
    matched, unmatched = [], []
    for pick in original:
        found = target.find_pick(pick)
        if found:
            matched.append(found)
        else:
            unmatched.append(pick)
    new_code = target.build_code(matched) if matched else None
    return new_code, original, matched, unmatched


if __name__ == "__main__":
    source, target = FakeSporty(), FakeBetway()
    new_code, original, matched, unmatched = convert("ABC123", source, target)

    print(f"{source.name} code ABC123: {len(original)} picks, total odds {total_odds(original)}")
    print(f"Matched on {target.name}: {len(matched)}   Not offered: {len(unmatched)}")
    for p in unmatched:
        print(f"  missing: {p.home} v {p.away} ({p.market} {p.outcome})")
    print(f"New {target.name} code: {new_code}, total odds {total_odds(matched)}")

    print()
    try:
        convert("NOPE999", source, target)
    except ValueError as err:
        print(f"Error handled: {err}")
