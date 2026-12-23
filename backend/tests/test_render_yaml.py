"""render.yaml: the deployment settings that protect money and data are really there."""
from pathlib import Path

import yaml

from app.main import app

RENDER = yaml.safe_load((Path(__file__).resolve().parents[2] / "render.yaml").read_text())
SERVICES = {s["name"]: s for s in RENDER["services"]}
API, WEB = SERVICES["crossover-api"], SERVICES["crossover-web"]


def env(service):
    return {e["key"]: e for e in service["envVars"]}


def test_free_postgres_feeds_database_url():
    db = RENDER["databases"][0]
    assert db["plan"] == "free" and db["region"] == API["region"]   # same region: internal URL works
    assert db["ipAllowList"] == []                                    # no connections from the internet
    assert env(API)["DATABASE_URL"]["fromDatabase"] == {"name": db["name"], "property": "connectionString"}
    assert env(API)["CROSSOVER_REQUIRE_PERSISTENT_DATABASE"]["value"] == "true"


def test_api_service_settings():
    e = env(API)
    assert API["type"] == "web" and API["runtime"] == "python" and API["plan"] == "free"
    assert API["rootDir"] == "backend"
    assert e["CROSSOVER_DEMO_MODE"]["value"] == "false"
    assert e["CROSSOVER_CONVERSION_BACKEND"]["value"] == "managebetcodes"
    assert e["CROSSOVER_TRUSTED_PROXY_COUNT"]["value"] == "1"
    assert "--no-proxy-headers" in API["startCommand"] and "$PORT" in API["startCommand"]
    assert e["CROSSOVER_CORS_ORIGINS"]["fromService"]["name"] == "crossover-web"


def test_health_check_path_exists():
    assert API["healthCheckPath"] in {r.path for r in app.routes}


def test_caps_are_set():
    e = env(API)
    for key in ("CROSSOVER_MBC_DAILY_CAP", "CROSSOVER_MBC_MONTHLY_CAP", "CROSSOVER_BETRELAY_DAILY_CAP",
                "CROSSOVER_BETRELAY_MONTHLY_CAP", "CROSSOVER_CONVERSION_LIMIT_PER_MINUTE",
                "CROSSOVER_CONVERSION_LIMIT_PER_HOUR"):
        assert int(e[key]["value"]) > 0


def test_managebetcodes_caps():
    e = env(API)
    assert e["CROSSOVER_MBC_DAILY_CAP"]["value"] == "20"
    assert e["CROSSOVER_MBC_MONTHLY_CAP"]["value"] == "200"
    for service in ("MBC", "BETRELAY"):
        assert int(e[f"CROSSOVER_{service}_DAILY_CAP"]["value"]) <= int(e[f"CROSSOVER_{service}_MONTHLY_CAP"]["value"])


def test_secrets_are_never_in_the_file():
    for key in ("CROSSOVER_MBC_API_KEY", "CROSSOVER_BETRELAY_API_KEY", "CROSSOVER_ODDSPAPI_KEY"):
        entry = env(API)[key]
        assert entry.get("sync") is False and "value" not in entry


def test_static_site():
    assert WEB["runtime"] == "static" and WEB["rootDir"] == "frontend"
    assert WEB["staticPublishPath"] == "./dist"
    assert env(WEB)["VITE_API_BASE_URL"]["fromService"]["name"] == "crossover-api"
    assert {"type": "rewrite", "source": "/*", "destination": "/index.html"} in WEB["routes"]
