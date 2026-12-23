"""The conversion flow. It never touches company-specific details: only the Adapter methods."""
import logging
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Callable, Protocol, Sequence

from .adapters.base import Adapter
from .adapters.code_converters import CodeConverter, ConversionError, RealConversion
from .picks import Pick, Reason, total_odds
from .teams import TeamNames

log = logging.getLogger("crossover.convert")


@dataclass(frozen=True)
class MatchedPick:
    index: int        # position on the original slip
    original: Pick    # as the source company had it
    converted: Pick   # as the target company has it

    @property
    def odds_changed(self) -> bool:
        return self.original.odds != self.converted.odds


@dataclass(frozen=True)
class UnmatchedPick:
    index: int
    pick: Pick
    reason: Reason


@dataclass(frozen=True)
class ConversionResult:
    original: list[Pick]
    matched: list[MatchedPick]
    unmatched: list[UnmatchedPick]
    new_code: str | None  # None when nothing could be moved

    @property
    def old_total_odds(self) -> float | None:
        return total_odds(self.original)

    @property
    def new_total_odds(self) -> float | None:
        return total_odds([m.converted for m in self.matched])


@dataclass(frozen=True)
class RealAttempt:
    """Outcome of trying the real-code services in order."""
    result: RealConversion | None                    # the first service that succeeded
    errors: list[str]                                # why each tried service failed
    tried: list[str]                                 # provider names, in order
    limited: bool = False                            # every tried service was over its cap


class ProviderBudget(Protocol):
    def reserve(self, provider: str):
        """Take one slot under the service's caps. Returns a reservation, or a str reason
        when the service is over a cap (nothing taken)."""

    def release(self, reservation) -> None:
        """Give back exactly that slot (the call definitely didn't charge)."""


TOTAL_TIMEOUT_SECONDS = 75.0  # all services together (each one has its own 30 s limit)


def convert_real(code: str, from_company: str, to_company: str,
                 converters: Sequence[CodeConverter],
                 clock: Callable[[], float] = time.monotonic,
                 budget: ProviderBudget | None = None) -> RealAttempt:
    """Try each configured service that supports this pair (e.g. BetRelay, then
    ManageBetCodes). Services without an API key, or without both companies, are skipped
    silently. A service over its daily/monthly cap (budget) is skipped without being called.
    Every attempt and its outcome is logged (never the code's owner or any key)."""
    errors, tried = [], []
    limited_count = 0
    started = clock()
    for c in converters:
        if not c.configured or not c.supports(from_company, to_company):
            continue
        if tried and clock() - started >= TOTAL_TIMEOUT_SECONDS:
            errors.append(f"Stopped after {TOTAL_TIMEOUT_SECONDS:.0f} seconds without trying {c.provider_name}.")
            log.warning("External conversion %s->%s: time limit reached before %s",
                        from_company, to_company, c.provider_name)
            break
        tried.append(c.provider_name)
        reservation = None
        if budget is not None:
            reservation = budget.reserve(c.provider)
            if isinstance(reservation, str):
                log.warning("External conversion %s->%s: %s skipped: %s", from_company, to_company,
                            c.provider_name, reservation)
                errors.append(f"{c.provider_name}: {reservation}.")
                limited_count += 1
                continue
        log.info("External conversion %s->%s: trying %s", from_company, to_company, c.provider_name)
        try:
            result = c.convert_code(code, from_company, to_company)
        except ConversionError as e:
            # Only give the slot back when the service definitely didn't charge. Timeouts,
            # 5xx and unreadable answers keep it counted (fail closed).
            if budget is not None and e.not_charged:
                budget.release(reservation)
            log.warning("External conversion %s->%s: %s failed: %s", from_company, to_company,
                        c.provider_name, e.reason)
            errors.append(str(e))
            continue
        log.info("External conversion %s->%s: %s succeeded (%s picks converted, %s skipped, %.1fs)",
                 from_company, to_company, c.provider_name, result.converted, result.skipped,
                 clock() - started)
        return RealAttempt(result, errors, tried)
    return RealAttempt(None, errors, tried, limited=bool(tried) and limited_count == len(tried))


def convert(code: str, source: Adapter, target: Adapter,
            names: TeamNames, tolerance: timedelta) -> ConversionResult:
    original = source.read_code(code)  # may raise CodeNotFound / CodeExpired
    matched: list[MatchedPick] = []
    unmatched: list[UnmatchedPick] = []
    for i, pick in enumerate(original):
        found = target.find_pick(pick, names, tolerance)
        if isinstance(found, Reason):
            unmatched.append(UnmatchedPick(i, pick, found))
        else:
            matched.append(MatchedPick(i, pick, found))
    new_code = target.build_code([m.converted for m in matched]) if matched else None
    return ConversionResult(original, matched, unmatched, new_code)
