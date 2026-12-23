"""The JSON shapes the API accepts and returns."""
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .picks import MARKETS, Pick


class CompanyOut(BaseModel):
    id: str
    display_name: str
    country: str
    status: Literal["live", "demo", "planned"]
    has_real_odds: bool    # True: odds come from a real feed (OddsPapi); False: made-up odds
    demo_codes: list[str]  # example codes to try; only demo companies have them


class PickModel(BaseModel):
    home: str = Field(min_length=1, max_length=120)
    away: str = Field(min_length=1, max_length=120)
    kickoff: datetime
    market: str
    outcome: str
    odds: float = Field(gt=1.0)

    @field_validator("kickoff")
    @classmethod
    def assume_utc(cls, v: datetime) -> datetime:
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)

    @model_validator(mode="after")
    def known_market(self):
        if self.market not in MARKETS or self.outcome not in MARKETS[self.market]:
            raise ValueError(f"Unknown market/outcome: {self.market} {self.outcome}")
        return self

    @classmethod
    def from_pick(cls, p: Pick) -> "PickModel":
        return cls(home=p.home, away=p.away, kickoff=p.kickoff,
                   market=p.market, outcome=p.outcome, odds=p.odds)

    def to_pick(self) -> Pick:
        return Pick(self.home, self.away, self.kickoff, self.market, self.outcome, self.odds)


class ConvertRequest(BaseModel):
    code: str = Field(max_length=40)
    source: str
    target: str

    @field_validator("code")
    @classmethod
    def not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Paste a booking code first.")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in v):  # control characters, incl. NUL
            raise ValueError("That booking code contains characters that aren’t allowed.")
        return v


class MatchedOut(BaseModel):
    index: int
    status: Literal["matched", "odds_changed"]
    original: PickModel
    converted: PickModel


class UnmatchedOut(BaseModel):
    index: int
    reason: Literal["match_not_offered", "market_not_offered"]
    reason_text: str
    pick: PickModel


class RealSelectionOut(BaseModel):
    home: str
    away: str
    market: str        # the service's own wording
    pick: str
    source_odds: float | None
    target_odds: float | None


class RealConversionOut(BaseModel):
    """A REAL code made by an outside service (BetRelay / ManageBetCodes)."""
    provider: str
    provider_name: str
    share_url: str | None
    converted: int | None      # picks on the new code (None = not reported)
    skipped: int | None        # picks that couldn't be converted (None = not reported)
    partial: bool
    selections: list[RealSelectionOut]  # empty when the service doesn't list games
    missing: list[str] = []    # picks left out (when the service says which)


class ConvertResponse(BaseModel):
    code: str
    source: CompanyOut
    target: CompanyOut
    matched: list[MatchedOut]
    unmatched: list[UnmatchedOut]
    old_total_odds: float | None
    new_total_odds: float | None
    new_code: str | None
    real: RealConversionOut | None = None  # set when an outside service converted a real code


class RebuildRequest(BaseModel):
    target: str
    picks: list[PickModel] = Field(min_length=1, max_length=50)


class RebuildResponse(BaseModel):
    new_code: str
    new_total_odds: float


class FixtureOdds(BaseModel):
    market: str
    outcome: str
    odds: float


class FixtureOut(BaseModel):
    fixture_id: str
    home: str
    away: str
    kickoff: datetime
    tournament: str | None
    category: str | None
    odds: list[FixtureOdds]


class FixturesResponse(BaseModel):
    bookmaker: str
    source: Literal["oddspapi", "demo"]
    fixtures: list[FixtureOut]


def sorted_odds(odds: dict[tuple[str, str], float]) -> list[FixtureOdds]:
    """Odds in a stable order: markets as in picks.MARKETS, then outcome order."""
    order = {(m, o): i for i, (m, o) in enumerate((m, o) for m, outs in MARKETS.items() for o in outs)}
    return [FixtureOdds(market=m, outcome=o, odds=v)
            for (m, o), v in sorted(odds.items(), key=lambda kv: order.get(kv[0], 999))]


class CompanySupportOut(BaseModel):
    id: str
    display_name: str
    supported: bool            # ManageBetCodes can convert from or to this company
    can_convert_from: bool
    can_convert_to: bool
    provider_key: str | None   # e.g. "onexbet_tz"
    provider_name: str | None  # e.g. "1xBet Tanzania"
    tested: bool               # False = "Not yet tested" with a real code from this country


class ConvertersResponse(BaseModel):
    provider: Literal["managebetcodes"]
    country: str
    fetched_at: datetime
    stale: bool                # True = refresh failed, this is the last good list
    companies: list[CompanySupportOut]
