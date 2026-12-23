"""Which Crossover companies ManageBetCodes can convert, from its public bookmaker list.

GET {mbc_base_url}/bookmakers needs no API key and uses no credits. The list is cached for an
hour (CATALOG_TTL). Matching is country-aware (CROSSOVER_CONVERSION_COUNTRY, default "tz"):
  1. our explicit key for that country (mbc_adapter.MBC_SLUGS, e.g. 1xbet -> onexbet_tz), else
  2. a catalog entry whose key or alias equals the company id AND whose "countries" list
     includes the country. Entries without a country list aren't assumed to work there.
Companies in mbc_adapter.MBC_UNTESTED get tested=False ("Not yet tested" in the app).
Direction comes from "conversion_mode": "bidirectional" = from and to, "source_only" = from
only, "target_only" = to only; "supports_conversion": false = neither.
"""
import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

import httpx

from .adapters.mbc_adapter import MBC_SLUGS, MBC_UNTESTED
from .companies import COMPANIES

log = logging.getLogger("crossover.catalog")
logging.getLogger("httpx").setLevel(logging.WARNING)

CATALOG_TTL = timedelta(hours=1)
TIMEOUT = httpx.Timeout(15.0)


class CatalogUnavailable(Exception):
    """ManageBetCodes' bookmaker list couldn't be fetched and nothing is cached."""


@dataclass(frozen=True)
class CompanySupport:
    id: str
    display_name: str
    supported: bool           # can convert from or to
    can_convert_from: bool
    can_convert_to: bool
    provider_key: str | None  # e.g. "onexbet_tz"
    provider_name: str | None # e.g. "1xBet Tanzania"
    tested: bool = True       # False = offered, but no real code from this country confirmed yet


@dataclass(frozen=True)
class CatalogResult:
    country: str
    fetched_at: datetime
    stale: bool               # True = refresh failed, showing the last good list
    companies: list[CompanySupport]


def _directions(entry: dict) -> tuple[bool, bool]:
    if entry.get("supports_conversion") is False:
        return False, False
    mode = str(entry.get("conversion_mode") or "bidirectional").lower()
    return {"source_only": (True, False), "target_only": (False, True)}.get(mode, (True, True))


def match_companies(bookmakers: list[dict], country: str) -> list[CompanySupport]:
    by_key = {str(b.get("key", "")).lower(): b for b in bookmakers if isinstance(b, dict)}
    explicit = MBC_SLUGS.get(country, {})
    untested = MBC_UNTESTED.get(country, set())
    out = []
    for c in COMPANIES:
        entry = by_key.get(explicit[c.id].lower()) if c.id in explicit else None
        if entry is None:
            for b in by_key.values():
                names = {str(b.get("key", "")).lower(), *(str(a).lower() for a in b.get("aliases") or [])}
                countries = {str(x).lower() for x in b.get("countries") or []}
                if c.id in names and country in countries:
                    entry = b
                    break
        can_from, can_to = _directions(entry) if entry else (False, False)
        out.append(CompanySupport(
            id=c.id, display_name=c.display_name, supported=can_from or can_to,
            can_convert_from=can_from, can_convert_to=can_to,
            provider_key=entry.get("key") if entry else None,
            provider_name=entry.get("name") if entry else None,
            tested=c.id not in untested))
    return out


class ConverterCatalog:
    def __init__(self, base_url: str, country: str, http: httpx.Client | None = None,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.country = country.lower()
        self._http = http or httpx.Client(base_url=base_url, timeout=TIMEOUT)
        self._now = now
        self._lock = threading.Lock()
        self._cached: tuple[datetime, list[CompanySupport]] | None = None

    def get(self) -> CatalogResult:
        """The company support list, from cache if under an hour old. On a failed refresh,
        the last good list is returned with stale=True; with nothing cached, raises."""
        with self._lock:
            now = self._now()
            if self._cached and now - self._cached[0] < CATALOG_TTL:
                return CatalogResult(self.country, self._cached[0], False, self._cached[1])
            try:
                companies = match_companies(self._fetch(), self.country)
            except CatalogUnavailable as e:
                if self._cached is None:
                    raise
                log.warning("Using the cached ManageBetCodes list: %s", e)
                return CatalogResult(self.country, self._cached[0], True, self._cached[1])
            self._cached = (now, companies)
            log.info("ManageBetCodes list refreshed: %d of %d companies supported in %s",
                     sum(c.supported for c in companies), len(companies), self.country)
            return CatalogResult(self.country, now, False, companies)

    def _fetch(self) -> list[dict]:
        try:
            res = self._http.get("/bookmakers", headers={"Accept": "application/json"})
        except httpx.HTTPError:
            raise CatalogUnavailable("couldn't reach ManageBetCodes") from None
        if res.status_code != 200:
            raise CatalogUnavailable(f"ManageBetCodes answered {res.status_code}")
        try:
            body = res.json()
        except ValueError:
            raise CatalogUnavailable("ManageBetCodes sent a list we couldn't read") from None
        items = body.get("bookmakers") if isinstance(body, dict) else body
        if not isinstance(items, list):
            raise CatalogUnavailable("ManageBetCodes' list had an unexpected shape")
        return items
