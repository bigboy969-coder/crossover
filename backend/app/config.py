"""Settings, read from environment variables (or a .env file in backend/).

Every variable starts with CROSSOVER_, e.g. CROSSOVER_DATABASE_URL (the one exception: the
database URL is also read from plain DATABASE_URL, as hosts like Render provide it).
See backend/.env.example for the full list. All have safe defaults, so .env is optional.
"""
from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _origin(value: str) -> str:
    """'crossover.onrender.com' -> 'https://crossover.onrender.com' (Render gives bare hosts)."""
    value = value.strip().rstrip("/")
    if value and "://" not in value:
        value = "https://" + value
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CROSSOVER_", env_file=".env", extra="ignore")

    # Where the caps, usage counters and conversion cache are stored. Must survive restarts on
    # a server: Postgres (Render) or a persistent volume. CROSSOVER_DATABASE_URL wins over
    # DATABASE_URL when both are set.
    database_url: str = Field(default="sqlite:///./crossover.db",
                              validation_alias=AliasChoices("CROSSOVER_DATABASE_URL", "DATABASE_URL"))
    # true = refuse to start if the database would be wiped by a restart (use on servers).
    require_persistent_database: bool = False

    @field_validator("database_url", mode="before")
    @classmethod
    def _blank_database_url_means_default(cls, value):
        # An empty DATABASE_URL (e.g. a database link that isn't set up) = not set.
        return value if isinstance(value, str) and value.strip() else "sqlite:///./crossover.db"
    # Two listings count as the same match if kickoffs differ by at most this much.
    kickoff_tolerance_minutes: int = 5
    # Comma-separated list of web origins allowed to call the API from a browser. A bare host
    # such as "crossover.onrender.com" means https://crossover.onrender.com.
    cors_origins: str = "http://localhost:5173"

    # --- OddsPapi (real odds). Leave the key empty to keep every company in demo mode. ---
    oddspapi_key: str = ""
    # How long fetched odds are reused before asking OddsPapi again (seconds).
    oddspapi_cache_ttl: int = 300
    # Which leagues to fetch (OddsPapi tournament IDs, comma-separated). 17 = English Premier
    # League. Every 5 IDs cost 1 request per company per refresh. See .env.example for a list.
    oddspapi_tournament_ids: str = "17"
    # Stop calling OddsPapi after this many requests in a calendar month (free plan: 250).
    oddspapi_monthly_request_limit: int = 250

    # --- SportyBet real booking codes (OFF by default). Uses SportyBet's website endpoints,
    # which are not a documented public API: only switch on with SportyBet's permission. ---
    sportybet_enabled: bool = False
    sportybet_base_url: str = "https://www.sportybet.com"
    # Country sites to try when reading a code, in order (e.g. "tz" or "tz,ng").
    sportybet_regions: str = "tz"
    # How long SportyBet's event list (used to find matches) is reused, in seconds.
    sportybet_events_ttl: int = 600

    # --- Demo mode (development only). OFF = users only ever get real codes from the
    # conversion services, and only for companies ManageBetCodes supports in the country.
    # ON = the old behaviour with Crossover's made-up companies, codes and odds. ---
    demo_mode: bool = False

    # --- Real booking-code conversion (BetRelay and ManageBetCodes official APIs) ---
    # Empty key = that service is skipped. Both empty = Crossover's own codes only.
    betrelay_api_key: str = ""          # "br_live_..." from https://betrelay.com.ng
    betrelay_base_url: str = "https://betrelay.com.ng/api/v1"
    mbc_api_key: str = ""               # "mbc_live_..." from https://managebetcodes.app
    mbc_base_url: str = "https://api.managebetcodes.app/v1"
    # Which service to try first: "betrelay" or "managebetcodes" (the other is the fallback),
    # or "fake" to never call them.
    conversion_backend: str = "betrelay"
    # Country site the codes belong to: tz, ng, ke or gh. Codes only work on their country's site.
    conversion_country: str = "tz"

    # --- Protecting the paid services ---
    # Per visitor: conversions that would reach a paid service (refused pairs and cache hits
    # don't count). Kept in memory; 0 = no limit.
    conversion_limit_per_minute: int = 3
    conversion_limit_per_hour: int = 20
    # How many proxies sit in front of the app (0 = none: use the connection's address).
    # Behind one proxy/load balancer (most hosts) set 1, so X-Forwarded-For is used safely.
    trusted_proxy_count: int = 0
    # Temporary check after deploying: log the X-Forwarded-For chain and the visitor address
    # chosen, once per page load (GET /api/converters). Turn off again afterwards: it logs IPs.
    log_forwarded_for: bool = False
    # Daily / monthly caps on SUCCESSFUL conversions per service, stored in the database
    # (UTC days and months). 0 = never call that service. Defaults match the free plans.
    betrelay_daily_cap: int = 5
    betrelay_monthly_cap: int = 50
    mbc_daily_cap: int = 2
    mbc_monthly_cap: int = 2
    # Successful conversions are reused for this many seconds (failures are never cached).
    conversion_cache_ttl: int = 600

    @property
    def sportybet_region_list(self) -> list[str]:
        return [r.strip().lower() for r in self.sportybet_regions.split(",") if r.strip()] or ["tz"]

    @property
    def cors_origin_list(self) -> list[str]:
        return [_origin(o) for o in self.cors_origins.split(",") if o.strip()]

    @property
    def oddspapi_tournament_id_list(self) -> list[int]:
        ids = [int(t) for t in self.oddspapi_tournament_ids.split(",") if t.strip()]
        return list(dict.fromkeys(ids))  # drop duplicates, keep order


settings = Settings()
