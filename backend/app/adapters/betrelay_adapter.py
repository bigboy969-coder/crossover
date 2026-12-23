"""BetRelay (https://betrelay.com.ng): converts REAL booking codes through its official API.

  POST {base}/convert   headers X-API-Key: br_live_...
       body {"code", "from", "to", "country"}
       200  {"message", "data": {"shareCode", "shareURL", "selections": [{"home", "away",
             "market", "pick", "sourceOdds", "targetOdds"}]}, "usage": {...}}
       errors {"message": "error", "error": "..."}; 422 = code not found / conversion
       failed (doesn't use quota); 429 = per-minute, daily or period limit.
Rate-limit headers: X-RateLimit-Minute-Remaining, -Daily-Remaining, -Period-Remaining.
Free plan: 5 requests/minute and 5/day. Skipped with no key (CROSSOVER_BETRELAY_API_KEY).
Source: https://betrelay.com.ng/api-docs (read 26 Nov 2026, not yet tried with a real key).
"""
import time
from typing import Callable

import httpx

from .code_converters import (TIMEOUT, ConversionError, RealConversion, RealSelection,
                              as_float, post_with_backoff, total)

# Crossover company id -> BetRelay bookmaker slug. (22bet isn't on BetRelay at all.)
BETRELAY_SLUGS: dict[str, str] = {
    "sportybet": "sportybet",
    "1xbet": "1xbet",
}
# Countries BetRelay supports per bookmaker, as returned by GET /bookmakers on 28 Nov 2026
BETRELAY_COUNTRIES: dict[str, set[str]] = {
    "sportybet": {"ke", "za", "cm", "mz", "zm", "tz", "ng", "gh"},
    "1xbet": {"bf", "bj", "mw", "cm", "ci", "et", "gh", "ke", "ng", "sn", "ug", "zm", "global",
              "gm", "tz"},
}
MAX_BACKOFF_STEPS = (2.0, 4.0)  # seconds to wait after the 1st and 2nd per-minute 429


def _betrelay_retry_wait(res: httpx.Response, attempt: int) -> float | None:
    """Only per-minute limits are worth waiting for; daily/period limits won't clear soon."""
    for header in ("X-RateLimit-Daily-Remaining", "X-RateLimit-Period-Remaining"):
        if res.headers.get(header) == "0":
            return None
    return MAX_BACKOFF_STEPS[min(attempt, len(MAX_BACKOFF_STEPS)) - 1]


def _error_text(res: httpx.Response) -> str:
    try:
        body = res.json()
        text = body.get("error") or body.get("message") if isinstance(body, dict) else None
    except ValueError:
        text = None
    return str(text or res.reason_phrase or "unknown error")[:200]


class BetRelayConverter:
    provider = "betrelay"
    provider_name = "BetRelay"

    def __init__(self, api_key: str, country: str, base_url: str = "https://betrelay.com.ng/api/v1",
                 http: httpx.Client | None = None, sleep: Callable[[float], None] = time.sleep):
        self._key = api_key
        self.country = country.lower()
        self._http = http or httpx.Client(base_url=base_url, timeout=TIMEOUT)
        self._sleep = sleep

    def __repr__(self) -> str:  # never show the key
        return f"BetRelayConverter(country={self.country!r}, configured={self.configured})"

    @property
    def configured(self) -> bool:
        return bool(self._key)

    def slug_for(self, company_id: str) -> str | None:
        slug = BETRELAY_SLUGS.get(company_id)
        return slug if slug and self.country in BETRELAY_COUNTRIES.get(slug, set()) else None

    def supports(self, from_company: str, to_company: str) -> bool:
        return self.slug_for(from_company) is not None and self.slug_for(to_company) is not None

    def convert_code(self, code: str, from_company: str, to_company: str) -> RealConversion:
        if not self.configured:
            raise ConversionError(self.provider_name, "no API key set.", not_charged=True)
        src, dst = self.slug_for(from_company), self.slug_for(to_company)
        if src is None or dst is None:
            raise ConversionError(self.provider_name, f"doesn't support this pair in country {self.country!r}.",
                                  not_charged=True)

        res = post_with_backoff(
            self._http, "/convert", self.provider_name,
            json={"code": code, "from": src, "to": dst, "country": self.country},
            headers={"X-API-Key": self._key, "Content-Type": "application/json"},
            retry_wait=_betrelay_retry_wait, sleep=self._sleep)

        detail = _error_text(res).replace(self._key, "***") if res.status_code != 200 else ""
        # BetRelay: 4xx answers (incl. 422 "failed conversion") don't use quota.
        if res.status_code == 401:
            raise ConversionError(self.provider_name, "rejected the API key (check CROSSOVER_BETRELAY_API_KEY).",
                                  not_charged=True)
        if res.status_code == 403:
            raise ConversionError(self.provider_name, f"refused the request: {detail}", not_charged=True)
        if res.status_code == 422:
            raise ConversionError(self.provider_name, f"couldn't convert this code: {detail}", not_charged=True)
        if res.status_code == 429:
            raise ConversionError(self.provider_name, f"usage limit reached ({detail}). Try again later.",
                                  not_charged=True)
        if res.status_code >= 500:
            raise ConversionError(self.provider_name, f"is having problems (error {res.status_code}).")
        if res.status_code != 200:
            raise ConversionError(self.provider_name, f"error {res.status_code}: {detail}",
                                  not_charged=400 <= res.status_code < 500)

        try:
            data = (res.json() or {}).get("data") or {}
        except (ValueError, AttributeError):
            raise ConversionError(self.provider_name, "sent a response we couldn't read.") from None
        new_code = data.get("shareCode")
        if not new_code:
            raise ConversionError(self.provider_name, "didn't return a new code.")

        selections = [
            RealSelection(home=str(s.get("home", "")), away=str(s.get("away", "")),
                          market=str(s.get("market", "")), pick=str(s.get("pick", "")),
                          source_odds=as_float(s.get("sourceOdds")),
                          target_odds=as_float(s.get("targetOdds")))
            for s in data.get("selections") or [] if isinstance(s, dict)
        ]
        return RealConversion(
            provider=self.provider, provider_name=self.provider_name, new_code=str(new_code),
            share_url=data.get("shareURL"), converted=len(selections) if selections else None,
            skipped=None,  # BetRelay's convert response doesn't report skipped picks
            source_total_odds=total([s.source_odds for s in selections]),
            target_total_odds=total([s.target_odds for s in selections]),
            selections=selections,
        )
