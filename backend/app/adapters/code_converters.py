"""Shared pieces for services that convert REAL booking codes (BetRelay, ManageBetCodes).

These are not Adapters: they don't read slips or find matches. They take a real code from
one bookmaker and return a real code for another, using the service's own official API.
"""
import logging
import time
from dataclasses import dataclass, field
from typing import Callable, Protocol

import httpx

log = logging.getLogger("crossover.realcodes")
logging.getLogger("httpx").setLevel(logging.WARNING)

TIMEOUT = httpx.Timeout(30.0)  # conversions log into bookmaker sites, so they can be slow


@dataclass(frozen=True)
class RealSelection:
    """One converted game, when the service tells us (BetRelay does, ManageBetCodes doesn't)."""
    home: str
    away: str
    market: str        # the service's own wording, e.g. "1X2"
    pick: str          # e.g. "Home"
    source_odds: float | None
    target_odds: float | None


@dataclass(frozen=True)
class RealConversion:
    provider: str                     # "betrelay" | "managebetcodes"
    provider_name: str                # "BetRelay"
    new_code: str
    share_url: str | None = None
    converted: int | None = None      # picks that made it onto the new code
    skipped: int | None = None        # picks that couldn't be converted (None = not reported)
    partial: bool = False
    source_total_odds: float | None = None
    target_total_odds: float | None = None
    selections: list[RealSelection] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)  # picks left out, as the service describes them


def describe_failure(item) -> str:
    """One readable line for a pick a service couldn't convert. ManageBetCodes doesn't
    document the shape of its "failures" items, so take the usual fields if present."""
    if isinstance(item, str):
        return item.strip()[:200]
    if not isinstance(item, dict):
        return str(item)[:200]
    home = item.get("home") or item.get("homeTeam") or item.get("home_team")
    away = item.get("away") or item.get("awayTeam") or item.get("away_team")
    match = f"{home} v {away}" if home and away else (
        item.get("event") or item.get("match") or item.get("fixture") or item.get("name"))
    market = item.get("market") or item.get("market_name")
    pick = item.get("pick") or item.get("selection") or item.get("outcome")
    reason = item.get("reason") or item.get("message") or item.get("error")
    parts = [str(match) if match else None,
             " · ".join(str(x) for x in (market, pick) if x) or None]
    text = " – ".join(p for p in parts if p)
    if reason:
        text = f"{text} ({reason})" if text else str(reason)
    return (text or "A pick (no details given)")[:200]


class ConversionError(Exception):
    """A service couldn't convert. The message is safe to show and never contains the key.

    not_charged=True only when the service definitely didn't charge (nothing was sent, the
    connection was never made, or it explicitly refused with a 4xx). Otherwise (timeouts,
    5xx, unreadable answers) it may have charged, so the cap slot is kept."""

    def __init__(self, provider_name: str, message: str, not_charged: bool = False):
        super().__init__(f"{provider_name}: {message}")
        self.provider_name = provider_name
        self.reason = message
        self.not_charged = not_charged


class CodeConverter(Protocol):
    provider: str
    provider_name: str

    @property
    def configured(self) -> bool:
        """True when an API key is set."""

    def supports(self, from_company: str, to_company: str) -> bool:
        """Both companies have a slug for the configured country."""

    def convert_code(self, code: str, from_company: str, to_company: str) -> RealConversion:
        """Real code in, real code out. Raises ConversionError."""


def post_with_backoff(
    http: httpx.Client,
    path: str,
    provider_name: str,
    *,
    json: dict,
    headers: dict | None = None,
    retry_wait: Callable[[httpx.Response, int], float | None],
    sleep: Callable[[float], None] = time.sleep,
    max_attempts: int = 3,
) -> httpx.Response:
    """POST, retrying on 429 while retry_wait() says how long to wait (None = don't retry)."""
    for attempt in range(1, max_attempts + 1):
        try:
            res = http.post(path, json=json, headers=headers)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            # The request never reached the service: nothing can have been charged.
            raise ConversionError(provider_name, "couldn't be reached.", not_charged=True) from None
        except httpx.TimeoutException:
            raise ConversionError(provider_name, "didn't answer in time.") from None
        except httpx.HTTPError:
            raise ConversionError(provider_name, "couldn't be reached.") from None
        if res.status_code != 429:
            return res
        wait = retry_wait(res, attempt)
        log.warning("%s 429 (attempt %d), waiting %s s", provider_name, attempt, wait)
        if wait is None or attempt == max_attempts:
            return res  # caller turns the 429 into a clear error
        sleep(wait)
    return res  # pragma: no cover


def total(odds: list[float | None]) -> float | None:
    if not odds or any(o is None for o in odds):
        return None
    result = 1.0
    for o in odds:
        result *= o
    return round(result, 2)


def as_float(value) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f > 0 else None
