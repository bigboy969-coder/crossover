"""The adapter contract. Every betting company, fake or real, implements these 3 methods.

To add a real company later: subclass Adapter, translate its API's data into Pick
objects, and register it in adapters/__init__.py. Nothing else in the app changes.
"""
from abc import ABC, abstractmethod
from datetime import timedelta

from ..picks import Pick, Reason
from ..teams import TeamNames


class Adapter(ABC):
    id: str    # stable machine name used by the API, e.g. "sportybet"
    name: str  # what users see
    has_real_odds: bool = False  # True when find_pick uses a real odds feed

    def demo_codes(self) -> list[str]:
        """Example codes to show in the UI. Only fake companies have these."""
        return []

    @abstractmethod
    def read_code(self, code: str) -> list[Pick]:
        """Booking code in, standard picks out.
        Raises CodeNotFound or CodeExpired (from app.picks) with a user-friendly message."""

    @abstractmethod
    def find_pick(self, pick: Pick, names: TeamNames, tolerance: timedelta) -> Pick | Reason:
        """Does this company offer the same match + market + outcome?
        Yes -> the pick in THIS company's names, kickoff and odds.
        No  -> the Reason it isn't offered."""

    @abstractmethod
    def build_code(self, picks: list[Pick]) -> str:
        """Picks previously returned by find_pick in, new booking code out.
        Raises ValueError if a pick isn't (or is no longer) offered."""
