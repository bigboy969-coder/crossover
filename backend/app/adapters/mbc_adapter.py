"""ManageBetCodes (https://managebetcodes.app): converts REAL booking codes via its REST API.

  POST {base}/convert   headers X-API-Key: mbc_live_..., Idempotency-Key: <uuid>
       body {"code", "from", "to"}
       200  {"success", "source": {"key","name","code"}, "target": {"key","name","code"},
             "counts": {"original","converted","unmappable"}, "odds": {"source","target"},
             "partial", "verified", "failures": [...], "billing": {...}}
       errors {"error": {"code", "message", "docs", "request_id", "details"}}
         422 invalid_code / unsupported_bookmaker / conversion_failed
         429 rate_limited (has Retry-After), api_quota_exhausted, plan_quota_exhausted
         502 bookmaker_unavailable, 503 renderer_unavailable, 504 timeout
2 credits per conversion (refunded if it fails). The response has no per-game details.
Skipped with no key (CROSSOVER_MBC_API_KEY). Source: https://managebetcodes.app/docs
(read 26 Nov 2026, not yet tried with a real key).
"""
import time
import uuid
from typing import Callable

import httpx

from .code_converters import (TIMEOUT, ConversionError, RealConversion, as_float,
                              describe_failure, post_with_backoff)

# country -> Crossover company id -> ManageBetCodes bookmaker key
MBC_SLUGS: dict[str, dict[str, str]] = {
    "tz": {"sportybet": "sportybet_tz", "1xbet": "onexbet_tz", "betway": "betway_tz",
           # ManageBetCodes' own keys (no _tz version exists). Not yet confirmed with real
           # Tanzanian codes: see the note above MBC_UNTESTED and "Testing status" in README.md.
           "betpawa": "betpawa", "helabet": "helabet", "betwinner": "betwinner"},
    "ng": {"sportybet": "sportybet", "1xbet": "onexbet", "22bet": "22bet", "betway": "betway",
           "betpawa": "betpawa", "melbet": "melbet"},
    "ke": {"sportybet": "sportybet_ke", "1xbet": "onexbet_ke"},
    "gh": {"sportybet": "sportybet_gh", "1xbet": "onexbet_gh", "betway": "betway_gh"},
}
# Companies offered for a country before a real code from that country has been confirmed to
# convert. Shown as "Not yet tested" in the app. Add a company here to bring the label back.
#
# NOTE (22 Dec 2026): betpawa, helabet and betwinner are shown as plain "Supported" in
# Tanzania, but NO real Tanzanian code has been converted for them yet. Their ManageBetCodes
# keys point at the Nigerian sites (betpawa-ng, helabet.ng, betwinner.ng). A real-world test is
# planned; see "Testing status" in README.md. If it fails, add them back here
# ({"tz": {"betpawa", "helabet", "betwinner"}}) or remove them from MBC_SLUGS["tz"].
MBC_UNTESTED: dict[str, set[str]] = {
    "tz": set(),
}
MAX_RETRY_WAIT = 10.0  # only wait for a 429 if Retry-After asks for at most this long
IDEMPOTENCY_WINDOW = 600  # seconds


def idempotency_key(src: str, dst: str, code: str, now: float) -> str:
    """Same (from, to, exact code sent) in the same 10-minute window -> same key."""
    window = int(now // IDEMPOTENCY_WINDOW)
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"crossover:{src}:{dst}:{code}:{window}"))


NO_RETRY_CODES = {"api_quota_exhausted", "plan_quota_exhausted", "search_quota_exhausted"}


def _error(res: httpx.Response) -> tuple[str, str]:
    """(error code, message) from ManageBetCodes' error envelope."""
    try:
        err = (res.json() or {}).get("error") or {}
    except (ValueError, AttributeError):
        err = {}
    if not isinstance(err, dict):
        err = {}
    return str(err.get("code") or ""), str(err.get("message") or res.reason_phrase or "unknown error")[:200]


def _mbc_retry_wait(res: httpx.Response, attempt: int) -> float | None:
    code, _ = _error(res)
    if code in NO_RETRY_CODES:
        return None  # out of credits: waiting won't help
    try:
        wait = float(res.headers.get("Retry-After", ""))
    except ValueError:
        wait = 2.0 * attempt
    return wait if wait <= MAX_RETRY_WAIT else None


class MbcConverter:
    provider = "managebetcodes"
    provider_name = "ManageBetCodes"

    def __init__(self, api_key: str, country: str, base_url: str = "https://api.managebetcodes.app/v1",
                 http: httpx.Client | None = None, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.time):
        self._key = api_key
        self.country = country.lower()
        self._http = http or httpx.Client(base_url=base_url, timeout=TIMEOUT)
        self._sleep = sleep
        self._time = clock

    def __repr__(self) -> str:  # never show the key
        return f"MbcConverter(country={self.country!r}, configured={self.configured})"

    @property
    def configured(self) -> bool:
        return bool(self._key)

    def slug_for(self, company_id: str) -> str | None:
        return MBC_SLUGS.get(self.country, {}).get(company_id)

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
            json={"code": code, "from": src, "to": dst},
            # Same key for the same conversion within IDEMPOTENCY_WINDOW (and on retries), so a
            # repeated request is never billed twice.
            headers={"X-API-Key": self._key,
                     "Idempotency-Key": idempotency_key(src, dst, code, self._time())},
            retry_wait=_mbc_retry_wait, sleep=self._sleep)

        if res.status_code != 200:
            code_name, message = _error(res)
            message = message.replace(self._key, "***")
            refused = 400 <= res.status_code < 500  # explicit refusal: no credits used
            if res.status_code == 401:
                raise ConversionError(self.provider_name, "rejected the API key (check CROSSOVER_MBC_API_KEY).", not_charged=refused)
            if res.status_code == 429:
                if code_name in NO_RETRY_CODES:
                    raise ConversionError(self.provider_name, f"out of credits: {message}", not_charged=refused)
                raise ConversionError(self.provider_name, "asked us to slow down. Try again in a minute.", not_charged=refused)
            if res.status_code == 422 and code_name == "invalid_code":
                raise ConversionError(self.provider_name, "says this code doesn't exist, has expired or is settled.", not_charged=refused)
            if res.status_code >= 500:
                raise ConversionError(self.provider_name, f"couldn't reach the bookmaker right now ({code_name or res.status_code}).")
            raise ConversionError(self.provider_name, f"{code_name or res.status_code}: {message}", not_charged=refused)

        try:
            body = res.json()
        except ValueError:
            raise ConversionError(self.provider_name, "sent a response we couldn't read.") from None
        target = body.get("target") or {}
        new_code = target.get("code") if isinstance(target, dict) else None
        if not body.get("success") or not new_code:
            raise ConversionError(self.provider_name, "didn't return a new code.")
        counts = body.get("counts") or {}
        odds = body.get("odds") or {}
        unmappable = counts.get("unmappable")
        failures = body.get("failures") if isinstance(body.get("failures"), list) else []
        return RealConversion(
            provider=self.provider, provider_name=self.provider_name, new_code=str(new_code),
            converted=counts.get("converted"), skipped=unmappable,
            partial=bool(body.get("partial")) or bool(unmappable) or bool(failures),
            source_total_odds=as_float(odds.get("source")),
            target_total_odds=as_float(odds.get("target")),
            selections=[],  # ManageBetCodes' convert response has no per-game details
            missing=[describe_failure(f) for f in failures],
        )
