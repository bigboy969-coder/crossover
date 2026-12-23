"""The web API. Start it with:  uvicorn app.main:app --reload   (from backend/)"""
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from urllib.parse import quote

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from .adapters import get_adapter, get_converters, has_real_codes
from .adapters.code_converters import RealConversion
from .adapters.base import Adapter
from .adapters.fake import FakeCompany
from .adapters.fake_data import DEMO_SETUP
from .adapters.oddspapi_adapter import OddsPapiAdapter
from .companies import COMPANIES, Company, get_company
from .config import settings
from .convert import convert, convert_real
from .converter_catalog import CatalogUnavailable, CompanySupport, ConverterCatalog
from .db import (DbProviderBudget, UnmatchedPickLog, database_is_temporary, get_db, init_db,
                 load_team_names)
from .adapters.sportybet_adapter import SportyBetError
from .oddspapi import OddsPapiError
from .protection import ConversionCache, VisitorLimiter, client_ip
from .picks import REASON_TEXT, CodeError, CodeExpired, CodeNotFound, Reason, total_odds
from .schemas import (CompanyOut, CompanySupportOut, ConvertersResponse, ConvertRequest, ConvertResponse, FixtureOut, RealConversionOut,
                      RealSelectionOut,
                      FixturesResponse, MatchedOut, PickModel, RebuildRequest, RebuildResponse,
                      UnmatchedOut, sorted_odds)

log = logging.getLogger("crossover")


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.require_persistent_database and database_is_temporary(settings.database_url):
        raise RuntimeError(
            "CROSSOVER_REQUIRE_PERSISTENT_DATABASE is on, but the database is temporary "
            f"({settings.database_url.split('://')[0]}://…). Set DATABASE_URL to Postgres.")
    init_db()
    if database_is_temporary(settings.database_url):
        log.warning("The spending caps and usage counters are stored in %s, which a restart or "
                    "redeploy may wipe. On a server, set CROSSOVER_DATABASE_URL to a persistent "
                    "volume (sqlite:////data/crossover.db) or Postgres. See README > Deploying.",
                    settings.database_url)
    yield


app = FastAPI(title="Crossover API", version="1.0.0", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=500)  # smaller responses on slow networks
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError):
    """Return one readable sentence instead of FastAPI's detailed error list."""
    first = exc.errors()[0] if exc.errors() else {}
    msg = str(first.get("msg", "Invalid request")).removeprefix("Value error, ")
    return JSONResponse(status_code=422, content={"detail": msg})


@app.exception_handler(OddsPapiError)
async def oddspapi_error(_: Request, exc: OddsPapiError):
    """The real-odds feed failed: say so plainly instead of pretending picks aren't offered."""
    return JSONResponse(status_code=503,
                        content={"detail": f"Real odds are unavailable right now. {exc}"})


@app.exception_handler(SportyBetError)
async def sportybet_error(_: Request, exc: SportyBetError):
    """SportyBet was unreachable, slow, rate-limiting us, or refused a request."""
    return JSONResponse(status_code=503, content={"detail": str(exc)})


def effective_status(company: Company, has_real_odds: bool) -> str:
    """A "demo" company becomes "live" when it has real odds AND a configured service
    (BetRelay / ManageBetCodes) can convert its real codes. With no keys, nothing changes."""
    if company.status == "demo" and has_real_odds and has_real_codes(company.id):
        return "live"
    return company.status


def company_out(company: Company) -> CompanyOut:
    adapter = get_adapter(company.id)
    real_odds = adapter.has_real_odds if adapter else False
    return CompanyOut(id=company.id, display_name=company.display_name, country=company.country,
                      status=effective_status(company, real_odds),
                      has_real_odds=real_odds,
                      demo_codes=adapter.demo_codes() if adapter else [])


def require_adapter(company_id: str) -> Adapter:
    company = get_company(company_id)
    if company is None:
        raise HTTPException(400, f"Unknown betting company “{company_id}”.")
    adapter = get_adapter(company_id)
    if adapter is None:
        raise HTTPException(400, f"{company.display_name} isn’t available on Crossover yet.")
    return adapter


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/companies", response_model=list[CompanyOut])
def companies():
    """Demo mode: every company. Otherwise only companies ManageBetCodes supports in the
    country (from or to), without any demo codes."""
    if settings.demo_mode:
        return [company_out(c) for c in COMPANIES]
    support = require_support()
    return [company_out(c).model_copy(update={"demo_codes": []})
            for c in COMPANIES if support[c.id].supported]


_catalog: ConverterCatalog | None = None


def get_catalog() -> ConverterCatalog:
    """ManageBetCodes' bookmaker list (public, no key, no credits), cached for an hour."""
    global _catalog
    if _catalog is None:
        _catalog = ConverterCatalog(settings.mbc_base_url, settings.conversion_country)
    return _catalog


TRY_LATER = "Couldn’t check which bookmakers are supported right now. Try again later."


def require_support() -> dict[str, CompanySupport]:
    """ManageBetCodes' support list by company id, or 503 if it can't be loaded."""
    try:
        return {c.id: c for c in get_catalog().get().companies}
    except CatalogUnavailable:
        raise HTTPException(503, TRY_LATER)


def require_supported_pair(source: Company, target: Company) -> None:
    support = require_support()
    if not support[source.id].can_convert_from:
        raise HTTPException(400, f"Converting from {source.display_name} isn’t supported.")
    if not support[target.id].can_convert_to:
        raise HTTPException(400, f"Converting to {target.display_name} isn’t supported.")


@app.get("/api/converters", response_model=ConvertersResponse)
def converters(request: Request):
    """Which companies ManageBetCodes can convert from / to, for CROSSOVER_CONVERSION_COUNTRY."""
    if settings.log_forwarded_for:
        lines = request.headers.getlist("x-forwarded-for")
        log.info("Forwarded-for check: peer=%s x-forwarded-for=%s -> visitor=%s (trusted proxies: %d)",
                 request.client.host if request.client else "?", lines or "(none)",
                 client_ip(request, settings.trusted_proxy_count), settings.trusted_proxy_count)
    try:
        result = get_catalog().get()
    except CatalogUnavailable as e:
        raise HTTPException(503, f"Couldn’t load the list of supported bookmakers ({e}).")
    return ConvertersResponse(
        provider="managebetcodes", country=result.country, fetched_at=result.fetched_at,
        stale=result.stale,
        companies=[CompanySupportOut(**vars(c)) for c in result.companies])


@app.get("/api/fixtures/{company_id}", response_model=FixturesResponse)
def fixtures(company_id: str):
    """Upcoming fixtures and odds for one company: real (OddsPapi), or made up in demo mode."""
    if not settings.demo_mode:
        company = require_company(company_id)
        if not require_support()[company.id].supported:
            raise HTTPException(400, f"{company.display_name} isn’t supported.")
    adapter = require_adapter(company_id)
    if isinstance(adapter, OddsPapiAdapter):
        items = adapter.client.fixtures_for(adapter.id)  # OddsPapiError -> 503
        return FixturesResponse(
            bookmaker=adapter.client.bookmaker_for(adapter.id),
            source="oddspapi",
            fixtures=[FixtureOut(fixture_id=f.fixture_id, home=f.home, away=f.away,
                                 kickoff=f.kickoff, tournament=f.tournament,
                                 category=f.category, odds=sorted_odds(f.odds))
                      for f in items],
        )
    if isinstance(adapter, FakeCompany) and settings.demo_mode:
        return FixturesResponse(
            bookmaker=adapter.id,
            source="demo",
            fixtures=[FixtureOut(fixture_id=l.event_id, home=l.home, away=l.away,
                                 kickoff=l.kickoff, tournament=None, category=None,
                                 odds=sorted_odds(odds))
                      for l, odds in adapter.fixtures()],
        )
    raise HTTPException(404, f"No real odds are available for {adapter.name}.")


def require_company(company_id: str) -> Company:
    company = get_company(company_id)
    if company is None:
        raise HTTPException(400, f"Unknown betting company “{company_id}”.")
    return company


@app.post("/api/convert", response_model=ConvertResponse)
def convert_code(req: ConvertRequest, request: Request, db: Session = Depends(get_db)):
    """1. A code Crossover made (demo or real-odds companies): converted here, as before.
    2. Any other code: a real code, so try the real-code services (BetRelay, then
       ManageBetCodes) when both companies are supported and a key is set.
    Crossover can't convert a real code itself, so if both services fail we say why."""
    source_company, target_company = require_company(req.source), require_company(req.target)
    if source_company.id == target_company.id:
        raise HTTPException(400, "Choose two different companies.")
    if not settings.demo_mode:
        return _strict_conversion(req, source_company, target_company, request)
    source, target = get_adapter(source_company.id), get_adapter(target_company.id)
    converters = get_converters()
    real_possible = any(c.configured and c.supports(source_company.id, target_company.id)
                        for c in converters)
    if (source is None or target is None) and not real_possible:
        missing = source_company if source is None else target_company
        raise HTTPException(400, f"{missing.display_name} isn’t available on Crossover yet.")

    if looks_like_crossover_code(req.code):
        # A code Crossover made: converted here, never sent to an outside service.
        if source is None or target is None:
            missing = source_company if source is None else target_company
            raise HTTPException(400, f"{missing.display_name} isn’t available on Crossover yet.")
        return _local_conversion(req, source, target, db)

    # Anything else is a REAL code from a bookmaker's own site: outside services only,
    # and no fake fallback (Crossover can't read a real code itself).
    if real_possible:
        return _protected_real_conversion(req, source_company, target_company, request, converters)
    if source is not None and target is not None:
        # No service can handle this pair (or no keys): keep the old behaviour, where
        # Crossover looks for a code it made itself (this also serves old demo codes).
        return _local_conversion(req, source, target, db)
    raise HTTPException(
        400, f"Real {source_company.display_name} codes can’t be converted to "
             f"{target_company.display_name} yet.")


def _strict_conversion(req: ConvertRequest, source: Company, target: Company,
                       request: Request) -> ConvertResponse:
    """Normal (non-demo) conversions: real codes only, supported pairs only, real services
    only. Never a Crossover code, never a fallback."""
    require_supported_pair(source, target)  # before any service is called
    if looks_like_crossover_code(req.code):
        raise HTTPException(400, "That’s a Crossover practice code, not a real booking code. "
                                 f"Paste a booking code from {source.display_name}.")
    converters = get_converters()
    if not any(c.configured and c.supports(source.id, target.id) for c in converters):
        raise HTTPException(503, f"Converting {source.display_name} codes to "
                                 f"{target.display_name} isn’t available right now. Try again later.")
    return _protected_real_conversion(req, source, target, request, converters)


def _protected_real_conversion(req: ConvertRequest, source: Company, target: Company,
                               request: Request, converters) -> ConvertResponse:
    """A real-code conversion through the paid services, protected by:
    1. a short cache of SUCCESSFUL conversions (free, no limits used),
    2. the per-visitor limit (only requests that would reach a paid service count),
    3. each service's daily/monthly cap, stored in the database."""
    cache = get_conversion_cache()
    cached = cache.get(source.id, target.id, req.code)
    if cached is not None:
        log.info("Conversion %s->%s served from cache", source.id, target.id)
        return _real_response(req, source, target, cached)

    wait = get_visitor_limiter().hit(client_ip(request, settings.trusted_proxy_count))
    if wait is not None:
        raise HTTPException(429, f"Too many conversions. Try again in {wait} seconds.",
                            headers={"Retry-After": str(wait)})

    attempt = convert_real(req.code, source.id, target.id, converters,
                           budget=get_provider_budget())
    if attempt.result is not None:
        cache.put(source.id, target.id, req.code, attempt.result)
        return _real_response(req, source, target, attempt.result)
    if attempt.limited:
        raise HTTPException(503, "Conversions are paused because today’s or this month’s limit "
                                 "has been reached. Try again later. (" + " ".join(attempt.errors) + ")")
    if attempt.tried:
        raise HTTPException(422, "Couldn’t convert this code. " + " ".join(attempt.errors))
    raise HTTPException(503, f"Converting {source.display_name} codes to "
                             f"{target.display_name} isn’t available right now. Try again later.")


_visitor_limiter: VisitorLimiter | None = None
_conversion_cache: ConversionCache | None = None
_provider_budget: DbProviderBudget | None = None


def get_visitor_limiter() -> VisitorLimiter:
    global _visitor_limiter
    if _visitor_limiter is None:
        _visitor_limiter = VisitorLimiter([(settings.conversion_limit_per_minute, 60),
                                           (settings.conversion_limit_per_hour, 3600)])
    return _visitor_limiter


def get_conversion_cache() -> ConversionCache:
    global _conversion_cache
    if _conversion_cache is None:
        _conversion_cache = ConversionCache(settings.conversion_cache_ttl)
    return _conversion_cache


def get_provider_budget() -> DbProviderBudget:
    global _provider_budget
    if _provider_budget is None:
        _provider_budget = DbProviderBudget({
            "betrelay": (settings.betrelay_daily_cap, settings.betrelay_monthly_cap),
            "managebetcodes": (settings.mbc_daily_cap, settings.mbc_monthly_cap),
        })
    return _provider_budget


def looks_like_crossover_code(code: str) -> bool:
    """Crossover codes start with the company's prefix and a dash, e.g. SPB-5QQ3UA."""
    head, dash, _ = code.strip().upper().partition("-")
    return bool(dash) and head in crossover_code_prefixes()


def crossover_code_prefixes() -> set[str]:
    return {d["prefix"] for d in DEMO_SETUP.values()} | {c.id[:3].upper() for c in COMPANIES}


# Where a share code can be opened on the bookmaker's own site (only ones we're sure of).
OPEN_ON_SITE = {"sportybet": "https://www.sportybet.com/tz/?shareCode={code}"}


def open_on_site_url(company_id: str, code: str) -> str | None:
    template = OPEN_ON_SITE.get(company_id)
    return template.format(code=quote(code, safe="")) if template else None


def _real_response(req: ConvertRequest, source: Company, target: Company,
                   r: RealConversion) -> ConvertResponse:
    return ConvertResponse(
        code=req.code, source=company_out(source), target=company_out(target),
        matched=[], unmatched=[],
        old_total_odds=r.source_total_odds, new_total_odds=r.target_total_odds,
        new_code=r.new_code,
        real=RealConversionOut(
            provider=r.provider, provider_name=r.provider_name,
            share_url=r.share_url or open_on_site_url(target.id, r.new_code),
            converted=r.converted, skipped=r.skipped, partial=r.partial, missing=r.missing,
            selections=[RealSelectionOut(home=s.home, away=s.away, market=s.market, pick=s.pick,
                                         source_odds=s.source_odds, target_odds=s.target_odds)
                        for s in r.selections]),
    )


def _local_conversion(req: ConvertRequest, source: Adapter, target: Adapter,
                      db: Session) -> ConvertResponse:
    """Crossover's own conversion (raises CodeNotFound if the code isn't one of ours)."""
    tolerance = timedelta(minutes=settings.kickoff_tolerance_minutes)
    try:
        result = convert(req.code, source, target, load_team_names(db), tolerance)
    except CodeNotFound as e:
        raise HTTPException(404, str(e))
    except CodeExpired as e:
        raise HTTPException(410, str(e))
    except CodeError as e:  # e.g. UnsupportedPicks: the code exists but can't be converted
        raise HTTPException(422, str(e))
    except ValueError as e:  # building the new code failed (e.g. a pick was just suspended)
        raise HTTPException(409, str(e))

    _log_unmatched(db, source, target, result.unmatched)

    return ConvertResponse(
        code=req.code,
        source=company_out(get_company(source.id)),
        target=company_out(get_company(target.id)),
        matched=[
            MatchedOut(index=m.index,
                       status="odds_changed" if m.odds_changed else "matched",
                       original=PickModel.from_pick(m.original),
                       converted=PickModel.from_pick(m.converted))
            for m in result.matched
        ],
        unmatched=[
            UnmatchedOut(index=u.index, reason=u.reason.value,
                         reason_text=REASON_TEXT[u.reason], pick=PickModel.from_pick(u.pick))
            for u in result.unmatched
        ],
        old_total_odds=result.old_total_odds,
        new_total_odds=result.new_total_odds,
        new_code=result.new_code,
    )


@app.post("/api/rebuild", response_model=RebuildResponse)
def rebuild(req: RebuildRequest, db: Session = Depends(get_db)):
    """New code for a slip the user edited (e.g. removed a pick).

    The client's odds are ignored: we re-check every pick on the target company and use
    the target's current odds. Demo mode only: it makes Crossover codes, which aren't real.
    """
    if not settings.demo_mode:
        raise HTTPException(404, "Editing slips isn’t available.")
    target = require_adapter(req.target)
    tolerance = timedelta(minutes=settings.kickoff_tolerance_minutes)
    names = load_team_names(db)
    fresh = []
    for p in req.picks:
        found = target.find_pick(p.to_pick(), names, tolerance)
        if isinstance(found, Reason):
            raise HTTPException(
                409, f"{p.home} v {p.away}: {REASON_TEXT[found].lower()} on {target.name}.")
        fresh.append(found)
    try:
        code = target.build_code(fresh)
    except ValueError as e:
        raise HTTPException(409, str(e))
    return RebuildResponse(new_code=code, new_total_odds=total_odds(fresh))


def _log_unmatched(db: Session, source: Adapter, target: Adapter, unmatched) -> None:
    """Save every unmatched pick. A logging failure must never break a conversion."""
    if not unmatched:
        return
    try:
        db.add_all(
            UnmatchedPickLog(source=source.id, target=target.id, home=u.pick.home,
                             away=u.pick.away, kickoff=u.pick.kickoff, market=u.pick.market,
                             outcome=u.pick.outcome, odds=u.pick.odds, reason=u.reason.value)
            for u in unmatched
        )
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("Could not log unmatched picks")
