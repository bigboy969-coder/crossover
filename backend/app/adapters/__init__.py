"""Builds one adapter per company in the registry (companies.py).

  status "demo"    -> with an OddsPapi key AND a slug in oddspapi.BOOKMAKER_SLUGS that
                      is on the OddsPapi plan:
                        an OddsPapiAdapter (real odds, Crossover-only codes)
                      otherwise:
                        a FakeCompany driven by fake_data.py (if it has DEMO_SETUP data;
                        companies without it, like 22bet, get no adapter until real odds work)
  status "live"    -> a real adapter from LIVE_ADAPTERS (SportyBet, switched off by default)
                      A switched-on LIVE_ADAPTERS entry is also used while a company is "demo".
  status "planned" -> no adapter: listed, but conversions are refused

No OddsPapi key (the default) = every company is a FakeCompany, exactly as before.

To add a real company later: write `class SportyBetAdapter(Adapter)` in its own file,
add it to LIVE_ADAPTERS below, and change that company's status to "live".
"""
import logging
from datetime import datetime, timezone
from typing import Callable

from ..companies import COMPANIES, Company
from ..config import settings
from ..oddspapi import OddsPapiClient
from .base import Adapter
from .fake import CompanyConfig, FakeCompany
from .fake_data import DEMO_SETUP, WORLD, demo_config
from .oddspapi_adapter import OddsPapiAdapter

log = logging.getLogger("crossover")

def make_sportybet_adapter(company: Company) -> Adapter | None:
    """SportyBet's real adapter, only when CROSSOVER_SPORTYBET_ENABLED=true (off by default:
    it uses SportyBet's website endpoints, which need SportyBet's permission). No network
    calls happen here; the first one is when someone reads a code or converts."""
    if not settings.sportybet_enabled:
        return None
    from .sportybet_adapter import SportyBetAdapter

    log.warning("SportyBet real adapter is ON (regions %s). Make sure you have SportyBet's "
                "permission to use its endpoints.", ",".join(settings.sportybet_region_list))
    return SportyBetAdapter(company, settings.sportybet_region_list, settings.sportybet_base_url,
                            settings.sportybet_events_ttl)


# company id -> function that builds the real adapter (or None when it's switched off)
LIVE_ADAPTERS: dict[str, Callable[[Company], Adapter | None]] = {
    "sportybet": make_sportybet_adapter,
}


def make_demo_adapter(company: Company, day_zero: datetime, **kwargs) -> FakeCompany:
    return FakeCompany(CompanyConfig(**demo_config(company)), WORLD, day_zero, **kwargs)


def make_oddspapi_client() -> OddsPapiClient | None:
    """A client when CROSSOVER_ODDSPAPI_KEY is set, else None. Makes no network calls."""
    if not settings.oddspapi_key:
        return None
    from ..db import DbRequestBudget  # imported here so db setup stays independent

    client = OddsPapiClient(
        api_key=settings.oddspapi_key,
        tournament_ids=settings.oddspapi_tournament_id_list,
        cache_ttl_seconds=settings.oddspapi_cache_ttl,
        budget=DbRequestBudget(settings.oddspapi_monthly_request_limit),
    )
    client.restrict_to_plan()  # one free call: which bookmakers does the plan include?
    log.info("OddsPapi on: cache TTL %ss, %d leagues, monthly limit %d, real odds for: %s",
             int(client.cache_ttl.total_seconds()), len(client.tournament_ids),
             settings.oddspapi_monthly_request_limit,
             ", ".join(c.display_name for c in COMPANIES
                       if c.status == "demo" and client.usable_slugs(c.id)) or "none")
    return client


def build_registry(oddspapi_client: OddsPapiClient | None) -> dict[str, Adapter]:
    day_zero = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    adapters: dict[str, Adapter] = {}
    for company in COMPANIES:
        factory = LIVE_ADAPTERS.get(company.id)
        real = factory(company) if factory else None
        if company.status == "live":
            if real is not None:
                adapters[company.id] = real
            # else: live but its adapter is switched off -> "isn't available yet"
        elif company.status == "demo":
            if real is not None:
                # A real adapter that's switched on, while the company is still marked demo
                # (e.g. SportyBet being tested before its status changes to "live").
                adapters[company.id] = real
            elif oddspapi_client is not None and oddspapi_client.usable_slugs(company.id):
                prefix = DEMO_SETUP.get(company.id, {}).get("prefix", company.id[:3].upper())
                adapters[company.id] = OddsPapiAdapter(company, oddspapi_client, prefix)
            elif company.id in DEMO_SETUP:
                adapters[company.id] = make_demo_adapter(company, day_zero)
            # else: real-odds-only company (e.g. 22bet) without a usable OddsPapi slug:
            # no adapter, so it's listed but conversions say "isn't available yet".
    return adapters


_CLIENT = make_oddspapi_client()
_REGISTRY = build_registry(_CLIENT)


def get_adapter(company_id: str) -> Adapter | None:
    """The adapter for a company, or None if the company is unknown or only planned."""
    return _REGISTRY.get(company_id)


def get_oddspapi_client() -> OddsPapiClient | None:
    """The shared OddsPapi client, or None when no API key is set."""
    return _CLIENT


# ---- real booking-code conversion services --------------------------------------------

def build_converters() -> list:
    """BetRelay and ManageBetCodes, in the order CROSSOVER_CONVERSION_BACKEND asks for
    ("betrelay" first by default; "fake" = none). Services without a key are left out.
    Creating them makes no network calls."""
    from .betrelay_adapter import BetRelayConverter
    from .mbc_adapter import MbcConverter

    backend = settings.conversion_backend.strip().lower()
    if backend == "fake":
        return []
    country = settings.conversion_country
    betrelay = BetRelayConverter(settings.betrelay_api_key, country, settings.betrelay_base_url)
    mbc = MbcConverter(settings.mbc_api_key, country, settings.mbc_base_url)
    ordered = [mbc, betrelay] if backend == "managebetcodes" else [betrelay, mbc]
    active = [c for c in ordered if c.configured]
    if active:
        log.info("Real code conversion on (country %s): %s", country,
                 " -> ".join(c.provider_name for c in active))
    return active


_CONVERTERS = build_converters()


def get_converters() -> list:
    """The configured real-code services, in the order to try them (may be empty)."""
    return _CONVERTERS


def has_real_codes(company_id: str) -> bool:
    """Can at least one configured service convert codes for this company?"""
    return any(c.slug_for(company_id) for c in _CONVERTERS)
