"""OddsPapi client: real pre-match soccer odds from https://oddspapi.io (API v4).

How one refresh works, for one company (= one OddsPapi bookmaker):
  1. GET /odds-by-tournaments?tournamentIds=17,8,23,35,34&bookmaker=SLUG
     -> fixtures with startTime and that bookmaker's prices, but NO team names
        (max 5 leagues per call, so 13 leagues = 3 calls per company per refresh)
  2. GET /fixtures?sportId=10&statusId=0&from=NOW&to=NOW+9d
     -> team, tournament and country names for ALL soccer in the next 9 days, in one call
        (shared by all bookmakers, cached for hours). Games further away are skipped.
  3. GET /markets  (about once a day)
     -> which numeric market ID is "total goals over/under 2.5"

OddsPapi identifies markets and outcomes by numbers (1X2 = market 101, outcomes
101/102/103), which we translate into our standard markets (picks.MARKETS).

Every call costs quota (free plan: 250 requests/month), so results are cached and a
RequestBudget refuses calls past the monthly limit. The API key travels as a query
parameter, so this module never logs URLs or httpx error texts (they contain the key).
"""
import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Protocol

import httpx

log = logging.getLogger("crossover.oddspapi")
logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx logs full URLs at INFO

BASE_URL = "https://api.oddspapi.io/v4"
SOCCER = 10

# Crossover company id -> OddsPapi bookmaker slugs to try, in order. The first slug that
# works is remembered. At startup, restrict_to_plan() keeps only the slugs your OddsPapi
# plan includes (GET /v4/account, free); a company left with none stays demo.
#
# Every slug here returned real fixtures in the configured leagues (checked 2026-11-26).
# Removed because they returned or could return 0 fixtures on the free plan:
#   sportybet (on the plan, but 0 fixtures in all 13 leagues), betpawa.tz, betpawa,
#   meridianbet, premierbet, parimatch, linebet (not on the plan). Re-add a slug if a
#   plan upgrade includes it: check https://api.oddspapi.io/v4/account?apiKey=KEY (free).
BOOKMAKER_SLUGS: dict[str, list[str]] = {
    "betpawa": ["betpawa.cm"],
    "1xbet": ["1xbet"],
    "betway": ["betway"],
    "betika": ["betika"],
    # Not (yet) in Crossover's company list: mapped so they work once added to companies.py.
    "22bet": ["22bet"],
    "mozzartbet": ["mozzartbet"],
    "melbet": ["melbet"],
}

# OddsPapi's documented soccer market IDs, used if GET /markets can't be read.
# Over/under 2.5 has no documented ID; it is looked up from GET /markets.
KNOWN_MARKETS: dict[str, tuple[str, dict[str, str]]] = {
    "101": ("1X2", {"101": "HOME", "102": "DRAW", "103": "AWAY"}),
    "104": ("BTTS", {"104": "YES", "105": "NO"}),
}
# If markets/outcomes come keyed by name instead of number, these names are understood.
MARKET_NAMES = {"1x2": "1X2", "over_under_2.5": "OU_2.5", "btts": "BTTS"}
OUTCOME_NAMES = {
    "home": "HOME", "1": "HOME", "draw": "DRAW", "x": "DRAW", "away": "AWAY", "2": "AWAY",
    "over": "OVER", "under": "UNDER", "yes": "YES", "no": "NO",
}

# OddsPapi asks for a minimum gap between calls to the same endpoint (seconds).
MIN_GAP = {"/odds-by-tournaments": 1.0, "/fixtures": 2.0, "/markets": 1.0}
GLOBAL_GAP = 1.0       # and at least this long between ANY two calls
SAFETY_GAP = 0.25      # extra margin on top of every wait
MAX_RETRY_WAIT = 10.0  # on a 429, wait (once) if OddsPapi asks for at most this long
MAX_TOURNAMENTS = 5               # /odds-by-tournaments accepts at most 5 league IDs per call
NAMES_TTL = timedelta(hours=6)    # team names don't change often
NAMES_WINDOW = timedelta(days=9)  # /fixtures with sportId needs from/to under 10 days apart
MARKETS_TTL = timedelta(hours=24)
TIMEOUT = httpx.Timeout(15.0)


FAILURE_BACKOFF_START = timedelta(minutes=1)
FAILURE_BACKOFF_MAX = timedelta(minutes=30)


@dataclass(frozen=True)
class _Failure:
    retry_at: datetime
    backoff: timedelta


class OddsPapiError(Exception):
    """Real odds couldn't be fetched. The message is safe to show (never contains the key)."""


@dataclass(frozen=True)
class OddsFixture:
    fixture_id: str
    home: str
    away: str
    kickoff: datetime  # UTC
    tournament: str | None
    category: str | None  # usually the country, e.g. "England"
    odds: dict[tuple[str, str], float]  # (standard market, standard outcome) -> decimal odds


class RequestBudget(Protocol):
    def try_spend(self) -> bool:
        """Record one API request. False (and record nothing) if the monthly limit is used up."""


class MemoryBudget:
    """A budget kept in memory (tests). The app uses db.DbRequestBudget, which survives restarts."""

    def __init__(self, limit: int):
        self.limit, self.used = limit, 0

    def try_spend(self) -> bool:
        if self.used >= self.limit:
            return False
        self.used += 1
        return True


def has_slug_mapping(company_id: str) -> bool:
    return company_id in BOOKMAKER_SLUGS


def parse_time(value: Any) -> datetime | None:
    """ISO 8601 string ("2026-04-13T19:00:00.000Z") or unix seconds -> aware UTC datetime."""
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=timezone.utc)
        if isinstance(value, str) and value:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _items(container: Any, id_field: str) -> list[tuple[str, dict]]:
    """OddsPapi nests things as {id: {...}}; accept [{id_field: id, ...}] too."""
    if isinstance(container, dict):
        return [(str(k), v) for k, v in container.items() if isinstance(v, dict)]
    if isinstance(container, list):
        return [(str(v.get(id_field)), v) for v in container if isinstance(v, dict)]
    return []


def _as_fixture_list(data: Any) -> list[dict]:
    if isinstance(data, list):
        return [f for f in data if isinstance(f, dict)]
    if isinstance(data, dict):
        if "fixtureId" in data:
            return [data]
        for key in ("data", "fixtures"):
            if isinstance(data.get(key), list):
                return [f for f in data[key] if isinstance(f, dict)]
    return []


def build_market_map(markets: list[dict]) -> dict[str, tuple[str, dict[str, str]]]:
    """From GET /markets: OddsPapi market id -> (standard market, {outcome id: standard outcome})."""
    found = dict(KNOWN_MARKETS)
    for m in markets:
        if m.get("sportId") != SOCCER or m.get("playerProp") or m.get("period") != "fulltime":
            continue
        name = str(m.get("marketName", "")).lower()
        outcomes = {str(o.get("outcomeId")): OUTCOME_NAMES.get(str(o.get("outcomeName", "")).lower())
                    for o in m.get("outcomes", []) if isinstance(o, dict)}
        is_ou25 = (m.get("marketType") == "totals" and name.startswith("over under")
                   and float(m.get("handicap") or 0) == 2.5)
        if is_ou25 and set(outcomes.values()) == {"OVER", "UNDER"}:
            found[str(m["marketId"])] = ("OU_2.5", outcomes)
    return found


def parse_odds(bookmaker: dict, market_map: dict[str, tuple[str, dict[str, str]]]) -> dict[tuple[str, str], float]:
    """One bookmaker's odds on one fixture -> {(standard market, standard outcome): price}."""
    odds: dict[tuple[str, str], float] = {}
    if bookmaker.get("suspended") is True:
        return odds
    for market_id, market in _items(bookmaker.get("markets"), "marketId"):
        if market.get("marketActive") is False:
            continue
        if market_id in market_map:
            std_market, outcome_ids = market_map[market_id]
        elif market_id.lower() in MARKET_NAMES:
            std_market, outcome_ids = MARKET_NAMES[market_id.lower()], {}
        else:
            continue  # a market Crossover doesn't support
        for outcome_id, outcome in _items(market.get("outcomes"), "outcomeId"):
            std_outcome = outcome_ids.get(outcome_id) or OUTCOME_NAMES.get(outcome_id.lower())
            if std_outcome is None:
                continue
            price_obj = (outcome.get("players") or {}).get("0", outcome)
            price = price_obj.get("price")
            if price_obj.get("active") is False or not isinstance(price, (int, float)) or price <= 1:
                continue  # not offered right now
            odds[(std_market, std_outcome)] = float(price)
    return odds


class OddsPapiClient:
    def __init__(
        self,
        api_key: str,
        tournament_ids: list[int],
        cache_ttl_seconds: int,
        budget: RequestBudget,
        http: httpx.Client | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        sleep: Callable[[float], None] = time.sleep,
    ):
        if not api_key:
            raise ValueError("OddsPapi needs an API key")
        self._key = api_key
        self.tournament_ids = tournament_ids
        self.cache_ttl = timedelta(seconds=cache_ttl_seconds)
        self._budget = budget
        self._http = http or httpx.Client(base_url=BASE_URL, timeout=TIMEOUT)
        self._now = now
        self._sleep = sleep
        # Locks: one per company (a slow refresh of one company never blocks another), one
        # for the shared names/markets lists, and one around OddsPapi calls themselves
        # (they have to be spaced out anyway). Order: company -> shared -> network.
        self._locks_guard = threading.Lock()
        self._company_locks: dict[str, threading.Lock] = {}
        self._shared_lock = threading.Lock()
        self._net_lock = threading.Lock()
        self._last_call: dict[str, float] = {}
        # (company id, league batch) -> (fetched at, raw fixtures) and -> failure backoff
        self._batch_cache: dict[tuple[str, str], tuple[datetime, list[dict]]] = {}
        self._failures: dict[tuple[str, str], _Failure] = {}
        self._names: dict[str, dict] = {}            # fixtureId -> fixture info with names
        self._names_at: datetime | None = None
        self._market_map: dict[str, tuple[str, dict[str, str]]] | None = None
        self._markets_at: datetime | None = None
        self.resolved_slug: dict[str, str] = {}     # company id -> slug that worked
        # company id -> slugs to try; narrowed to the plan by restrict_to_plan()
        self.slugs: dict[str, list[str]] = {cid: list(s) for cid, s in BOOKMAKER_SLUGS.items()}

    def __repr__(self) -> str:  # never show the key
        return f"OddsPapiClient(tournaments={self.tournament_ids}, cache_ttl={self.cache_ttl})"

    # ---- public --------------------------------------------------------------------

    def restrict_to_plan(self) -> set[str] | None:
        """Ask OddsPapi which bookmakers our plan includes (GET /account, which doesn't use
        quota) and keep only those slugs. Returns the plan's slugs, or None if the check
        failed, in which case every mapped slug stays (they're tried one by one)."""
        try:
            res = self._http.get("/account", params={"apiKey": self._key})
            data = res.json() if res.status_code == 200 else None
            subs = data["subscriptions"]
            current = next((s for s in subs if s.get("subscription_id") == data.get("current_subscription_id")),
                           subs[0])
            plan = set(current["bookmakers"])
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            log.warning("Couldn't read the OddsPapi plan; trying every mapped bookmaker slug")
            return None
        finally:
            self._last_call["/account"] = self._last_call["*"] = time.monotonic()
        self.slugs = {cid: [s for s in slugs if s in plan] for cid, slugs in BOOKMAKER_SLUGS.items()}
        skipped = sorted(cid for cid, s in self.slugs.items() if not s)
        if skipped:
            log.warning("Not on your OddsPapi plan, so these stay demo: %s", ", ".join(skipped))
        return plan

    def usable_slugs(self, company_id: str) -> list[str]:
        return self.slugs.get(company_id, [])

    def bookmaker_for(self, company_id: str) -> str:
        return self.resolved_slug.get(company_id) or (self.usable_slugs(company_id) or [""])[0]

    def fixtures_for(self, company_id: str) -> list[OddsFixture]:
        """Upcoming fixtures with this company's real odds, sorted by kickoff.

        Leagues are fetched in batches of 5, each cached on its own. A batch that fails is not
        retried until its backoff passes (1 min, doubling up to 30 min), so a broken OddsPapi
        doesn't burn the monthly budget; meanwhile its last good copy (if any) is used, and
        batches that worked are kept. Raises OddsPapiError only if nothing usable is left."""
        if not self.tournament_ids:
            raise OddsPapiError("No leagues configured (CROSSOVER_ODDSPAPI_TOURNAMENT_IDS).")
        with self._company_lock(company_id):
            now = self._now()
            raw: list[dict] = []
            usable = False
            first_error: OddsPapiError | None = None
            for batch in self._batches():
                key = (company_id, batch)
                cached = self._batch_cache.get(key)
                if cached and now - cached[0] < self.cache_ttl:
                    raw += cached[1]
                    usable = True
                    continue
                failure = self._failures.get(key)
                if failure and now < failure.retry_at:
                    error = OddsPapiError(f"OddsPapi failed recently; trying again after "
                                          f"{failure.retry_at:%H:%M} UTC.")
                else:
                    try:
                        fetched = self._fetch_batch(company_id, batch)
                    except OddsPapiError as e:
                        backoff = min(failure.backoff * 2, FAILURE_BACKOFF_MAX) if failure \
                            else FAILURE_BACKOFF_START
                        self._failures[key] = _Failure(now + backoff, backoff)
                        log.warning("OddsPapi %s leagues %s failed (next try in %s): %s",
                                    company_id, batch, backoff, e)
                        error = e
                    else:
                        self._batch_cache[key] = (now, fetched)
                        self._failures.pop(key, None)
                        raw += fetched
                        usable = True
                        continue
                if cached:  # out of date, but better than nothing
                    raw += cached[1]
                    usable = True
                first_error = first_error or error
            if not usable:
                raise first_error or OddsPapiError("No odds available.")
            fixtures = self._parse(company_id, raw)
        return [f for f in fixtures if f.kickoff > now]  # skip games that have started

    # ---- fetching ------------------------------------------------------------------

    def _company_lock(self, company_id: str) -> threading.Lock:
        with self._locks_guard:
            return self._company_locks.setdefault(company_id, threading.Lock())

    def _batches(self) -> list[str]:
        """League IDs in groups of 5 (OddsPapi's limit per request)."""
        ids = self.tournament_ids
        return [",".join(map(str, ids[i:i + MAX_TOURNAMENTS])) for i in range(0, len(ids), MAX_TOURNAMENTS)]

    def _fetch_batch(self, company_id: str, batch: str) -> list[dict]:
        """One league batch for one company. Tries each slug until one is accepted."""
        slugs = [self.resolved_slug[company_id]] if company_id in self.resolved_slug \
            else self.usable_slugs(company_id)
        if not slugs:
            raise OddsPapiError(f"No OddsPapi bookmaker on our plan for {company_id}.")
        last_error: OddsPapiError | None = None
        for slug in slugs:
            try:
                data = self._get("/odds-by-tournaments", {"tournamentIds": batch, "bookmaker": slug})
            except _NoFixtures:
                # The bookmaker exists on our plan; nothing listed in these leagues.
                log.info("OddsPapi: no fixtures for %s in tournaments %s", slug, batch)
                self.resolved_slug[company_id] = slug
                return []
            except _BookmakerRejected as e:
                last_error = e
                continue  # try the next slug for this company
            self.resolved_slug[company_id] = slug
            return _as_fixture_list(data)
        raise last_error or OddsPapiError("No OddsPapi bookmaker slug worked.")

    def _parse(self, company_id: str, raw: list[dict]) -> list[OddsFixture]:
        market_map = self._markets()
        slug = self.bookmaker_for(company_id)
        # Names are needed only for not-yet-started fixtures inside the names window
        # (/fixtures?statusId=0&from&to lists exactly those). Later games are skipped for now.
        window_end = self._names_window_end()
        nameless_upcoming = {
            str(f.get("fixtureId")) for f in raw
            if not f.get("participant1Name") and f.get("statusId") in (None, 0)
            and (k := parse_time(f.get("startTime") or f.get("commenceTime"))) and k < window_end
        }
        if nameless_upcoming:
            try:
                self._load_names(missing_ids=nameless_upcoming)
            except OddsPapiError as e:
                log.warning("Couldn't refresh team names (using the last list): %s", e)

        fixtures, nameless = [], 0
        for f in raw:
            fid = str(f.get("fixtureId"))
            info = {**self._names.get(fid, {}), **{k: v for k, v in f.items() if v is not None}}
            home, away = info.get("participant1Name"), info.get("participant2Name")
            kickoff = parse_time(info.get("startTime") or info.get("commenceTime"))
            if info.get("statusId") not in (None, 0) or kickoff is None:
                continue  # live, finished, cancelled, or no usable time
            if not home or not away:
                nameless += 1
                continue
            odds = parse_odds((f.get("bookmakerOdds") or {}).get(slug) or {}, market_map)
            if not odds:
                continue
            fixtures.append(OddsFixture(fid, home, away, kickoff, info.get("tournamentName"),
                                        info.get("categoryName"), odds))
        if nameless:
            log.warning("Skipped %d OddsPapi fixtures without team names", nameless)
        return sorted(fixtures, key=lambda x: x.kickoff)

    def _names_window_end(self) -> datetime:
        return (self._names_at or self._now()) + NAMES_WINDOW

    def _load_names(self, missing_ids: set[str]) -> None:
        """Team/league names for every soccer fixture in the next NAMES_WINDOW, in ONE request
        whatever the number of leagues. Refetched when old (NAMES_TTL), or when new fixtures
        appear, but at most once per cache TTL so a few stragglers don't burn quota."""
        with self._shared_lock:
            self._load_names_locked(missing_ids)

    def _load_names_locked(self, missing_ids: set[str]) -> None:
        now = self._now()
        age = now - self._names_at if self._names_at else None
        if age is not None and age < NAMES_TTL:
            if missing_ids <= self._names.keys() or age < self.cache_ttl:
                return
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        data = self._get("/fixtures", {"sportId": SOCCER, "statusId": 0,
                                       "from": now.strftime(fmt),
                                       "to": (now + NAMES_WINDOW).strftime(fmt)})
        # The call covers all soccer (one request instead of one per league); keep only the
        # configured leagues so memory holds what we use.
        wanted = set(self.tournament_ids)
        self._names = {str(f.get("fixtureId")): f for f in _as_fixture_list(data)
                       if f.get("tournamentId") in wanted or f.get("tournamentId") is None}
        self._names_at = now

    def _markets(self) -> dict[str, tuple[str, dict[str, str]]]:
        with self._shared_lock:
            return self._markets_locked()

    def _markets_locked(self) -> dict[str, tuple[str, dict[str, str]]]:
        now = self._now()
        if self._market_map is not None and now - self._markets_at < MARKETS_TTL:
            return self._market_map
        try:
            data = self._get("/markets", {"language": "en"})
            self._market_map = build_market_map(data if isinstance(data, list) else [])
            if not any(m == "OU_2.5" for m, _ in self._market_map.values()):
                log.warning("OddsPapi has no full-time over/under 2.5 market in /markets")
            self._markets_at = now
        except OddsPapiError as e:
            log.warning("Using built-in market IDs (no over/under 2.5): %s", e)
            self._market_map = dict(KNOWN_MARKETS)
            self._markets_at = now - MARKETS_TTL + self.cache_ttl  # retry after one TTL
        return self._market_map

    def _wait_politely(self, path: str) -> None:
        """Keep OddsPapi's minimum gap since the previous call to this endpoint FINISHED,
        and at least GLOBAL_GAP since any call finished (plus a little safety margin)."""
        now = time.monotonic()
        wait = max(MIN_GAP.get(path, 1.0) - (now - self._last_call.get(path, -1e9)),
                   GLOBAL_GAP - (now - self._last_call.get("*", -1e9)))
        if wait > 0:
            self._sleep(wait + SAFETY_GAP)

    def _get(self, path: str, params: dict) -> Any:
        """One API call: budget check, polite spacing, one retry if told to slow down, safe errors.
        Calls go out one at a time (OddsPapi wants gaps between them anyway)."""
        with self._net_lock:
            return self._get_locked(path, params)

    def _get_locked(self, path: str, params: dict) -> Any:
        for attempt in (1, 2):
            self._wait_politely(path)
            if not self._budget.try_spend():
                raise OddsPapiError("The monthly OddsPapi request limit is used up. "
                                    "Real odds will be back next month.")
            try:
                res = self._http.get(path, params={**params, "apiKey": self._key})
            except httpx.TimeoutException:
                raise OddsPapiError("OddsPapi didn't answer in time.") from None
            except httpx.HTTPError:
                raise OddsPapiError("Couldn't connect to OddsPapi.") from None
            finally:
                self._last_call[path] = self._last_call["*"] = time.monotonic()
            if res.status_code != 429:
                break
            detail = _error_text(res).replace(self._key, "***")
            retry_after = _retry_after_seconds(res)
            log.warning("OddsPapi 429 on %s (attempt %d): %s (Retry-After: %s)",
                        path, attempt, detail, retry_after)
            if attempt == 2 or retry_after > MAX_RETRY_WAIT:
                raise OddsPapiError(f"OddsPapi asked us to slow down: {detail}")
            self._sleep(retry_after)

        if res.status_code == 200:
            try:
                return res.json()
            except ValueError:
                raise OddsPapiError("OddsPapi sent a response we couldn't read.") from None
        detail = _error_text(res).replace(self._key, "***")
        if res.status_code == 401:
            raise OddsPapiError("OddsPapi rejected the API key (check CROSSOVER_ODDSPAPI_KEY).")
        if res.status_code in (400, 404) and "no fixtures found" in detail.lower():
            raise _NoFixtures(detail)  # valid request, just nothing to show
        if res.status_code in (400, 403, 404) and "bookmaker" in params:
            raise _BookmakerRejected(f"OddsPapi refused bookmaker {params['bookmaker']!r}: {detail}")
        raise OddsPapiError(f"OddsPapi error {res.status_code}: {detail}")


class _BookmakerRejected(OddsPapiError):
    """This slug isn't valid or isn't on our plan; the next slug may work."""


class _NoFixtures(OddsPapiError):
    """OddsPapi accepted the request but has no fixtures for these leagues and bookmaker."""


def _retry_after_seconds(res: httpx.Response) -> float:
    """Seconds to wait from a 429's Retry-After header (default 2 if absent or unreadable)."""
    try:
        return max(0.0, float(res.headers.get("Retry-After", "")))
    except ValueError:
        return 2.0


def _error_text(res: httpx.Response) -> str:
    try:
        body = res.json()
        err = body.get("error", body) if isinstance(body, dict) else {}
        text = err.get("message") or err.get("code") if isinstance(err, dict) else None
    except ValueError:
        text = None
    return str(text or res.reason_phrase or "unknown error")[:200]
