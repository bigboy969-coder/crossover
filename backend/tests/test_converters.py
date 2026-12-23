"""GET /api/converters: ManageBetCodes' bookmaker list matched to Crossover's companies.

Uses a FAKE ManageBetCodes; entries copy the shape the real /v1/bookmakers returned.
"""
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import main
from app.converter_catalog import CATALOG_TTL, CatalogUnavailable, ConverterCatalog, match_companies

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)


def entry(key, name, aliases=(), countries=(), mode="bidirectional", converts=True):
    return {"key": key, "name": name, "aliases": list(aliases), "countries": list(countries),
            "supports_conversion": converts, "conversion_mode": mode}


CATALOG = {"count": 9, "bookmakers": [
    entry("sportybet", "SportyBet", ["sportybet", "sporty", "sb"]),
    entry("sportybet_tz", "SportyBet Tanzania", ["sportybet_tz", "sbtz"]),
    entry("onexbet", "1xBet", ["1xbetng", "1xng", "onexbet"]),
    entry("onexbet_tz", "1xBet Tanzania", ["onexbet_tz", "1xtz"]),
    entry("betway", "Betway", ["betway", "bway"], countries=["NG", "GH", "TZ", "ZM"]),
    entry("betway_tz", "Betway Tanzania", ["betway_tz", "bwtz"]),
    entry("helabet", "Helabet", ["helabet", "helabet.ng"]),            # no country list
    entry("melbet", "Melbet", ["melbet", "melbet.com"]),                # no country list
    entry("betpawa", "Betpawa", ["betpawa", "betpawa-ng"], countries=["NG"]),
    entry("betwinner", "Betwinner", ["betwinner", "betwinner.ng"]),
    entry("paripesa", "Paripesa", ["paripesa", "paripesang"]),
    entry("stake", "Stake", ["stake"], mode="source_only"),
]}


class FakeMbc:
    def __init__(self, body=CATALOG, status=200):
        self.body, self.status, self.calls = body, status, []

    def __call__(self, request):
        self.calls.append(request)
        return httpx.Response(self.status, json=self.body)


class Clock:
    def __init__(self):
        self.t = NOW

    def __call__(self):
        return self.t


def catalog(fake, country="tz", clock=None):
    http = httpx.Client(base_url="https://mbc.test/v1", transport=httpx.MockTransport(fake))
    return ConverterCatalog("https://mbc.test/v1", country, http=http, now=clock or Clock())


def by_id(result):
    return {c.id: c for c in result.companies}


def test_tanzania_support_is_matched_to_our_companies():
    result = catalog(FakeMbc()).get()
    rows = by_id(result)
    assert result.country == "tz" and not result.stale
    assert (rows["sportybet"].provider_key, rows["sportybet"].supported) == ("sportybet_tz", True)
    assert rows["1xbet"].provider_key == "onexbet_tz" and rows["1xbet"].provider_name == "1xBet Tanzania"
    assert rows["betway"].provider_key == "betway_tz"
    assert rows["betway"].can_convert_from and rows["betway"].can_convert_to
    assert all(rows[cid].tested for cid in ("sportybet", "1xbet", "betway"))
    # Added for Tanzania with ManageBetCodes' own keys (real Tanzanian codes not yet confirmed;
    # the "Not yet tested" label is switched off for now, see MBC_UNTESTED)
    for cid in ("betpawa", "helabet", "betwinner"):
        assert rows[cid].provider_key == cid and rows[cid].supported and rows[cid].tested is True
        assert rows[cid].can_convert_from and rows[cid].can_convert_to
    # Kept out of the Tanzania group
    assert rows["melbet"].supported is False and rows["melbet"].provider_key is None
    assert "paripesa" not in rows   # not a Crossover company at all
    assert sum(c.supported for c in result.companies) == 6
    assert len(result.companies) == 25


def test_country_list_match_without_an_explicit_key():
    # In Ghana ("gh") we have explicit keys only for sportybet/1xbet/betway; betpawa is NG-only.
    gh = by_id(catalog(FakeMbc(), country="gh").get())
    assert gh["betpawa"].supported is False
    ng = {c.id: c for c in match_companies(CATALOG["bookmakers"], "ng")}
    assert ng["betpawa"].provider_key == "betpawa"      # explicit NG key
    assert ng["helabet"].supported is False             # no country list -> not assumed


def test_directions_follow_conversion_mode():
    books = [entry("sportybet_tz", "SportyBet TZ", mode="source_only"),
             entry("onexbet_tz", "1xBet TZ", mode="target_only"),
             entry("betway_tz", "Betway TZ", converts=False)]
    rows = {c.id: c for c in match_companies(books, "tz")}
    assert (rows["sportybet"].can_convert_from, rows["sportybet"].can_convert_to) == (True, False)
    assert (rows["1xbet"].can_convert_from, rows["1xbet"].can_convert_to) == (False, True)
    assert rows["betway"].supported is False


def test_list_is_cached_for_an_hour_and_needs_no_key():
    fake, clock = FakeMbc(), Clock()
    cat = catalog(fake, clock=clock)
    cat.get(); cat.get()
    assert len(fake.calls) == 1
    assert "X-API-Key" not in fake.calls[0].headers and fake.calls[0].url.path == "/v1/bookmakers"
    clock.t += CATALOG_TTL - timedelta(seconds=1)
    cat.get()
    assert len(fake.calls) == 1
    clock.t += timedelta(seconds=2)
    cat.get()
    assert len(fake.calls) == 2


def test_failed_refresh_serves_the_last_good_list():
    fake, clock = FakeMbc(), Clock()
    cat = catalog(fake, clock=clock)
    first = cat.get()
    fake.status = 503
    clock.t += timedelta(hours=2)
    again = cat.get()
    assert again.stale is True and again.companies == first.companies


def test_no_list_and_no_cache_raises():
    with pytest.raises(CatalogUnavailable, match="answered 500"):
        catalog(FakeMbc(status=500)).get()
    with pytest.raises(CatalogUnavailable, match="unexpected shape"):
        catalog(FakeMbc(body={"oops": True})).get()

    def down(request):
        raise httpx.ConnectError("down", request=request)
    with pytest.raises(CatalogUnavailable, match="couldn't reach"):
        catalog(down).get()


# ---- API ------------------------------------------------------------------------------------

def test_api_converters(client, monkeypatch):
    cat = catalog(FakeMbc())
    monkeypatch.setattr(main, "get_catalog", lambda: cat)
    r = client.get("/api/converters")
    assert r.status_code == 200
    body = r.json()
    assert body["provider"] == "managebetcodes" and body["country"] == "tz" and body["stale"] is False
    rows = {c["id"]: c for c in body["companies"]}
    assert rows["1xbet"] == {"id": "1xbet", "display_name": "1xBet", "supported": True,
                             "can_convert_from": True, "can_convert_to": True,
                             "provider_key": "onexbet_tz", "provider_name": "1xBet Tanzania",
                             "tested": True}
    assert rows["betwinner"]["tested"] is True and rows["betwinner"]["supported"] is True
    assert rows["kingbet"]["supported"] is False


def test_api_converters_unavailable(client, monkeypatch):
    cat = catalog(FakeMbc(status=502))
    monkeypatch.setattr(main, "get_catalog", lambda: cat)
    r = client.get("/api/converters")
    assert r.status_code == 503 and "supported bookmakers" in r.json()["detail"]


def test_untested_label_can_be_switched_back_on(monkeypatch):
    """Adding a company to MBC_UNTESTED brings back "Not yet tested" (tested=False)."""
    from app.adapters.mbc_adapter import MBC_UNTESTED
    monkeypatch.setitem(MBC_UNTESTED, "tz", {"betpawa", "helabet", "betwinner"})
    rows = by_id(catalog(FakeMbc()).get())
    assert [cid for cid, r in rows.items() if r.supported and not r.tested] == ["betpawa", "helabet", "betwinner"]
    assert rows["sportybet"].tested is True
