# NOTE (26 Nov 2026): SportyBet's endpoints are behind AWS WAF bot protection (server requests get HTTP 202 + "x-amzn-waf-action: challenge"), so this adapter needs browser-based access or an official API key.
"""SportyBet: REAL booking codes and odds, via the endpoints SportyBet's website uses.

!! OFF BY DEFAULT (CROSSOVER_SPORTYBET_ENABLED=false). These endpoints are not a documented
!! public API, and calling them may break SportyBet's terms of use. Only switch on with
!! SportyBet's permission. Nothing here has been run against the real site yet: the
!! response shapes below come from the project brief and must be checked before enabling.

  read_code()  GET  /api/{region}/orders/share/{code}       -> picks on a shared slip
  build_code() POST /api/{region}/orders/share               -> a new real share code
  find_pick()  GET  /api/{region}/factsCenter/pcEvents       -> upcoming events + odds
               (UNVERIFIED endpoint and response shape; the parser looks for any
                event-like objects with eventId + team names, wherever they are nested)

SportyBet uses Sportradar IDs: events are "sr:match:12345"; markets and outcomes are
numbered. Only the markets below are mapped. Anything else is refused rather than guessed,
because a wrong ID would put the WRONG bet on a user's slip.
"""
import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import httpx

from ..companies import Company
from ..matcher import find_match
from ..picks import CodeExpired, CodeNotFound, Pick, Reason, UnsupportedPicks
from ..teams import TeamNames
from .base import Adapter

log = logging.getLogger("crossover.sportybet")
logging.getLogger("httpx").setLevel(logging.WARNING)

# (standard market, standard outcome) -> (SportyBet marketId, specifier, outcomeId)
TO_SPORTYBET: dict[tuple[str, str], tuple[str, str, str]] = {
    ("1X2", "HOME"): ("1", "", "1"),
    ("1X2", "DRAW"): ("1", "", "2"),
    ("1X2", "AWAY"): ("1", "", "3"),
    ("OU_2.5", "OVER"): ("18", "total=2.5", "12"),
    ("OU_2.5", "UNDER"): ("18", "total=2.5", "13"),
    # BTTS is deliberately missing: its SportyBet IDs aren't confirmed.
}
FROM_SPORTYBET = {v: k for k, v in TO_SPORTYBET.items()}

# Fallback when a share outcome has no IDs, only text (marketDesc / selectedOutcome).
TEXT_OUTCOMES = {
    "1X2": {"home": "HOME", "1": "HOME", "draw": "DRAW", "x": "DRAW", "away": "AWAY", "2": "AWAY"},
    "OU_2.5": {"over": "OVER", "over 2.5": "OVER", "under": "UNDER", "under 2.5": "UNDER"},
}

TIMEOUT = httpx.Timeout(15.0)
MAX_RETRY_WAIT = 10.0  # on a 429, wait (once) if SportyBet asks for at most this long
OK_BIZ_CODES = (None, 10000)  # SportyBet's "success" business code (others = failure)


class SportyBetError(Exception):
    """SportyBet couldn't be reached or refused us. The message is safe to show."""


@dataclass(frozen=True)
class SbEvent:
    event_id: str  # "sr:match:12345"
    home: str
    away: str
    kickoff: datetime
    # (marketId, specifier, outcomeId) -> (odds, active)
    outcomes: dict[tuple[str, str, str], tuple[float, bool]]


def _ms_time(value: Any) -> datetime | None:
    """SportyBet times are unix milliseconds; accept seconds and ISO strings too."""
    try:
        if isinstance(value, str) and value.strip().isdigit():
            value = int(value)
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, tz=timezone.utc)
        if isinstance(value, str) and value:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _odds(value: Any) -> float | None:
    try:
        odds = float(value)
    except (TypeError, ValueError):
        return None
    return odds if odds > 1 else None


def _is_active(o: dict) -> bool:
    if o.get("isActive") in (0, False, "0"):
        return False
    status = o.get("status")
    return status in (None, 0, 1, "0", "1", "active", "ACTIVE")


def _std_from_outcome(o: dict) -> tuple[str, str] | None:
    """A SportyBet outcome -> (standard market, standard outcome), or None if unsupported."""
    key = (str(o.get("marketId", "")), str(o.get("specifier") or ""), str(o.get("outcomeId", "")))
    if key in FROM_SPORTYBET:
        return FROM_SPORTYBET[key]
    # Text fallback (marketDesc / selectedOutcome), only for the two mapped markets.
    desc = str(o.get("marketDesc", "")).strip().lower()
    chosen = str(o.get("selectedOutcome") or o.get("outcomeDesc") or "").strip().lower()
    if desc in ("1x2", "match result", "full time result"):
        out = TEXT_OUTCOMES["1X2"].get(chosen)
        return ("1X2", out) if out else None
    if "over/under" in desc or "total" in desc:
        if "2.5" in desc or "2.5" in chosen or "total=2.5" in str(o.get("specifier") or ""):
            out = TEXT_OUTCOMES["OU_2.5"].get(re.sub(r"\s+", " ", chosen))
            return ("OU_2.5", out) if out else None
    return None


def _walk_events(node: Any) -> list[dict]:
    """Find every event-like dict (eventId + home/away team names), however it's nested."""
    found, stack = [], [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            if cur.get("eventId") and cur.get("homeTeamName") and cur.get("awayTeamName"):
                found.append(cur)
                continue
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return found


def _parse_event(e: dict) -> SbEvent | None:
    kickoff = _ms_time(e.get("estimateStartTime") or e.get("startTime"))
    if kickoff is None:
        return None
    outcomes: dict[tuple[str, str, str], tuple[float, bool]] = {}
    for m in e.get("markets") or []:
        if not isinstance(m, dict):
            continue
        mid, spec = str(m.get("id") or m.get("marketId") or ""), str(m.get("specifier") or "")
        market_active = _is_active(m)
        for o in m.get("outcomes") or []:
            if not isinstance(o, dict):
                continue
            odds = _odds(o.get("odds"))
            if odds is not None:
                oid = str(o.get("id") or o.get("outcomeId") or "")
                outcomes[(mid, spec, oid)] = (odds, market_active and _is_active(o))
    return SbEvent(str(e["eventId"]), str(e["homeTeamName"]), str(e["awayTeamName"]), kickoff, outcomes)


class SportyBetClient:
    """Thin HTTP layer: requests, retries and safe error messages."""

    def __init__(self, base_url: str, http: httpx.Client | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self._http = http or httpx.Client(base_url=base_url, timeout=TIMEOUT,
                                          headers={"Accept": "application/json"})
        self._sleep = sleep

    def request(self, method: str, path: str, **kwargs) -> httpx.Response:
        for attempt in (1, 2):
            try:
                res = self._http.request(method, path, **kwargs)
            except httpx.TimeoutException:
                raise SportyBetError("SportyBet didn't answer in time.") from None
            except httpx.HTTPError:
                raise SportyBetError("Couldn't connect to SportyBet.") from None
            if res.status_code != 429:
                break
            wait = _retry_after(res)
            log.warning("SportyBet 429 on %s %s (attempt %d), Retry-After %s", method, path, attempt, wait)
            if attempt == 2 or wait > MAX_RETRY_WAIT:
                raise SportyBetError("SportyBet asked us to slow down. Please try again in a minute.")
            self._sleep(wait)
        if res.status_code >= 500:
            raise SportyBetError(f"SportyBet is having problems (error {res.status_code}).")
        return res

    @staticmethod
    def json_data(res: httpx.Response) -> tuple[Any, Any, str]:
        """(bizCode, data, message) from SportyBet's {"bizCode", "message", "data"} envelope."""
        try:
            body = res.json()
        except ValueError:
            raise SportyBetError("SportyBet sent a response we couldn't read.") from None
        if not isinstance(body, dict):
            return None, body, ""
        return body.get("bizCode"), body.get("data"), str(body.get("message") or "")


def _retry_after(res: httpx.Response) -> float:
    try:
        return max(0.0, float(res.headers.get("Retry-After", "")))
    except ValueError:
        return 2.0


class SportyBetAdapter(Adapter):
    has_real_odds = True  # odds come from SportyBet itself

    def __init__(self, company: Company, regions: list[str], base_url: str,
                 events_ttl_seconds: int = 600, http: httpx.Client | None = None,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 sleep: Callable[[float], None] = time.sleep):
        self.id = company.id
        self.name = company.display_name
        self.regions = regions or ["tz"]
        self._client = SportyBetClient(base_url, http=http, sleep=sleep)
        self._now = now
        self._events_ttl = timedelta(seconds=events_ttl_seconds)
        self._events: list[SbEvent] = []
        self._events_at: datetime | None = None
        self._lock = threading.Lock()

    # ---- read a real code --------------------------------------------------------------

    def read_code(self, code: str) -> list[Pick]:
        clean = re.sub(r"\s+", "", code).upper()
        if not re.fullmatch(r"[A-Z0-9]{3,20}", clean):
            raise CodeNotFound(f"“{code.strip()}” doesn't look like a SportyBet booking code.")
        data = None
        for region in self.regions:
            res = self._client.request("GET", f"/api/{region}/orders/share/{clean}")
            if res.status_code == 404:
                continue
            if res.status_code >= 400:
                raise SportyBetError(f"SportyBet refused the request (error {res.status_code}).")
            biz, data, _ = SportyBetClient.json_data(res)
            if biz in OK_BIZ_CODES and isinstance(data, dict):
                break
            data = None  # not found in this region; try the next one
        if data is None:
            raise CodeNotFound(f"SportyBet has no booking code “{clean}”. Check it for typos.")
        return self._picks_from_share(clean, data)

    def _picks_from_share(self, code: str, data: dict) -> list[Pick]:
        deadline = _ms_time(data.get("deadline"))
        if deadline is not None and deadline <= self._now():
            raise CodeExpired(f"SportyBet code {code} has expired.")
        outcomes = [o for o in data.get("outcomes") or [] if isinstance(o, dict)]
        unavailable = [o for o in data.get("unavailableOutcomes") or [] if isinstance(o, dict)]
        if not outcomes and not unavailable:
            raise CodeNotFound(f"SportyBet code {code} has no picks.")
        gone = unavailable + [o for o in outcomes if not _is_active(o)]
        if gone:
            listed = ", ".join(f"{o.get('homeTeamName', '?')} v {o.get('awayTeamName', '?')}" for o in gone[:5])
            raise CodeExpired(
                f"{len(gone)} of {len(outcomes) + len(unavailable)} picks on SportyBet code {code} "
                f"are no longer available (started or suspended): {listed}. Remove them on "
                f"SportyBet, share a new code, and try again.")

        picks, unsupported = [], []
        for o in outcomes:
            std = _std_from_outcome(o)
            kickoff = _ms_time(o.get("estimateStartTime") or o.get("startTime"))
            odds = _odds(o.get("odds"))
            home, away = o.get("homeTeamName"), o.get("awayTeamName")
            if std is None or kickoff is None or odds is None or not home or not away:
                unsupported.append(f"{home or '?'} v {away or '?'} ({o.get('marketDesc') or 'unknown market'})")
                continue
            picks.append(Pick(str(home), str(away), kickoff, std[0], std[1], odds))
        if unsupported:
            raise UnsupportedPicks(
                f"SportyBet code {code} has picks Crossover can't convert yet (only match "
                f"result and over/under 2.5 are supported): {', '.join(unsupported[:5])}.")
        return picks

    # ---- find the same match on SportyBet ------------------------------------------------

    def find_pick(self, pick: Pick, names: TeamNames, tolerance: timedelta) -> Pick | Reason:
        event = find_match(pick.home, pick.away, pick.kickoff, self._upcoming_events(), names, tolerance)
        if event is None:
            return Reason.MATCH_NOT_OFFERED
        key = TO_SPORTYBET.get((pick.market, pick.outcome))
        if key is None:
            return Reason.MARKET_NOT_OFFERED
        odds, active = event.outcomes.get(key, (None, False))
        if odds is None or not active:
            return Reason.MARKET_NOT_OFFERED  # not listed, or suspended right now
        return Pick(event.home, event.away, event.kickoff, pick.market, pick.outcome, odds)

    def _upcoming_events(self) -> list[SbEvent]:
        with self._lock:
            now = self._now()
            if self._events_at is None or now - self._events_at >= self._events_ttl:
                self._events = self._fetch_events()
                self._events_at = now
            return [e for e in self._events if e.kickoff > now]

    def _fetch_events(self) -> list[SbEvent]:
        """UNVERIFIED: endpoint and parameters must be checked against SportyBet's site."""
        res = self._client.request(
            "GET", f"/api/{self.regions[0]}/factsCenter/pcEvents",
            params={"sportId": "sr:sport:1", "marketId": "1,18"})
        if res.status_code >= 400:
            raise SportyBetError(f"Couldn't load SportyBet's matches (error {res.status_code}).")
        _, data, _ = SportyBetClient.json_data(res)
        events = [ev for ev in (_parse_event(e) for e in _walk_events(data)) if ev is not None]
        log.info("SportyBet: %d upcoming events loaded", len(events))
        return events

    # ---- create a real code --------------------------------------------------------------

    def build_code(self, picks: list[Pick]) -> str:
        if not picks:
            raise ValueError("A slip needs at least one pick.")
        selections = []
        events = self._upcoming_events()
        for p in picks:
            key = TO_SPORTYBET.get((p.market, p.outcome))
            event = next((e for e in events if (e.home, e.away, e.kickoff) == (p.home, p.away, p.kickoff)), None)
            if key is None or event is None:
                raise ValueError(f"{p.home} v {p.away} ({p.market} {p.outcome}) is not offered on {self.name}.")
            market_id, specifier, outcome_id = key
            sel = {"eventId": event.event_id, "marketId": market_id, "outcomeId": outcome_id}
            if specifier:
                sel["specifier"] = specifier
            selections.append(sel)

        res = self._client.request("POST", f"/api/{self.regions[0]}/orders/share",
                                   json={"selections": selections})
        if res.status_code >= 400:
            raise SportyBetError(f"SportyBet refused to create the code (error {res.status_code}).")
        biz, data, message = SportyBetClient.json_data(res)
        if biz not in OK_BIZ_CODES or not isinstance(data, dict):
            raise SportyBetError(f"SportyBet couldn't create the code{': ' + message if message else '.'}")
        unavailable = [o for o in data.get("unavailableOutcomes") or [] if isinstance(o, dict)]
        if unavailable:
            listed = ", ".join(f"{o.get('homeTeamName', '?')} v {o.get('awayTeamName', '?')}" for o in unavailable[:5])
            raise ValueError(f"Some picks were suspended on {self.name} just now: {listed}. Try again.")
        code = data.get("shareCode")
        if not code:
            raise SportyBetError("SportyBet didn't return a booking code.")
        return str(code)

    def write_code(self, picks: list[Pick]) -> str:
        """Same as build_code (the name the Adapter contract uses)."""
        return self.build_code(picks)
