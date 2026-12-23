from sqlalchemy import select

from app import main
from app.adapters import get_adapter
from app.db import SessionLocal, UnmatchedPickLog


def short_code(company_id):
    return get_adapter(company_id).demo_codes()[0]


def long_code(company_id):
    return get_adapter(company_id).demo_codes()[1]


def post_convert(client, code, source, target):
    return client.post("/api/convert", json={"code": code, "source": source, "target": target})


def test_companies(client):
    r = client.get("/api/companies")
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 25
    first = data[0]
    assert first["id"] == "betpawa"
    assert first["display_name"] == "betPawa"
    assert first["status"] == "demo"
    assert first["country"] == "TZ"
    assert all(c["status"] == "demo" for c in data)
    by_id = {c["id"]: c for c in data}
    # No OddsPapi key in tests: 22bet and Melbet are listed, without real odds or demo codes.
    for cid, name in (("22bet", "22bet"), ("melbet", "Melbet")):
        assert by_id[cid]["display_name"] == name and by_id[cid]["country"] == "TZ"
        assert by_id[cid]["has_real_odds"] is False and by_id[cid]["demo_codes"] == []
    assert all(len(c["demo_codes"]) == 2 for c in data if c["id"] not in ("22bet", "melbet", "betwinner"))


def test_real_odds_only_company_without_key_is_not_available(client):
    r = post_convert(client, short_code("betpawa"), "betpawa", "22bet")
    assert r.status_code == 400
    assert r.json()["detail"] == "22bet isn’t available on Crossover yet."


def test_convert_success(client):
    r = post_convert(client, short_code("betpawa"), "betpawa", "betsasa")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["source"]["display_name"] == "betPawa"
    assert body["target"] == {**body["target"], "id": "betsasa", "display_name": "Betsasa",
                              "status": "demo"}
    assert len(body["matched"]) == 2
    assert body["matched"][0]["status"] in ("matched", "odds_changed")
    assert body["unmatched"] == [{
        "index": 0,
        "reason": "match_not_offered",
        "reason_text": "Match not offered",
        "pick": body["unmatched"][0]["pick"],
    }]
    assert body["unmatched"][0]["pick"]["home"] == "Man Utd"
    assert body["new_code"].startswith("BSS-")
    assert body["old_total_odds"] > 1 and body["new_total_odds"] > 1


def test_unmatched_picks_are_logged(client):
    post_convert(client, long_code("betpawa"), "betpawa", "betway")
    with SessionLocal() as db:
        rows = db.scalars(select(UnmatchedPickLog)).all()
    reasons = {(r.home, r.reason) for r in rows}
    assert ("Chelsea", "match_not_offered") in reasons
    assert any(r.market == "BTTS" and r.reason == "market_not_offered" for r in rows)
    assert all(r.source == "betpawa" and r.target == "betway" for r in rows)


def test_unknown_code_is_404(client):
    r = post_convert(client, "ZZZ", "betpawa", "betway")
    assert r.status_code == 404
    assert "no booking code" in r.json()["detail"]


def test_expired_code_is_410(client):
    adapter = get_adapter("betpawa")
    expired = [display for display, _, gone in adapter._cfg.seed_codes if gone][0]
    r = post_convert(client, expired, "betpawa", "betway")
    assert r.status_code == 410
    assert "expired" in r.json()["detail"]


def test_same_company_is_rejected(client):
    r = post_convert(client, short_code("betpawa"), "betpawa", "betpawa")
    assert r.status_code == 400
    assert r.json()["detail"] == "Choose two different companies."


def test_unknown_source_company_is_rejected(client):
    r = post_convert(client, "ABC123", "not-a-company", "betway")
    assert r.status_code == 400
    assert r.json() == {"detail": "Unknown betting company “not-a-company”."}


def test_unknown_target_company_is_rejected(client):
    r = post_convert(client, short_code("betpawa"), "betpawa", "nope")
    assert r.status_code == 400
    assert r.json() == {"detail": "Unknown betting company “nope”."}


def test_company_without_adapter_is_rejected(client, monkeypatch):
    """A "planned" company is listed but has no adapter, so it can't convert yet."""
    real = main.get_adapter
    monkeypatch.setattr(main, "get_adapter", lambda cid: None if cid == "kingbet" else real(cid))
    r = post_convert(client, short_code("betpawa"), "betpawa", "kingbet")
    assert r.status_code == 400
    assert r.json()["detail"] == "King Bet isn’t available on Crossover yet."


def test_blank_code_gives_readable_message(client):
    r = post_convert(client, "   ", "betpawa", "betway")
    assert r.status_code == 422
    assert r.json()["detail"] == "Paste a booking code first."


def _convert(client):
    return post_convert(client, long_code("sportybet"), "sportybet", "kingbet").json()


def test_rebuild_after_removing_a_pick(client):
    body = _convert(client)
    kept = [m["converted"] for m in body["matched"]][1:]  # user removed the first pick
    r = client.post("/api/rebuild", json={"target": "kingbet", "picks": kept})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["new_code"] != body["new_code"]
    expected = 1.0
    for p in kept:
        expected *= p["odds"]
    assert out["new_total_odds"] == round(expected, 2)


def test_rebuild_ignores_odds_sent_by_the_browser(client):
    body = _convert(client)
    picks = [m["converted"] for m in body["matched"]]
    tampered = [{**p, "odds": 99.0} for p in picks]
    r = client.post("/api/rebuild", json={"target": "kingbet", "picks": tampered})
    assert r.status_code == 200
    assert r.json()["new_total_odds"] == body["new_total_odds"]
    assert r.json()["new_code"] == body["new_code"]


def test_rebuild_rejects_pick_not_offered(client):
    body = _convert(client)
    pick = body["unmatched"][0]["pick"]
    r = client.post("/api/rebuild", json={"target": "kingbet", "picks": [pick]})
    assert r.status_code == 409


def test_rebuild_rejects_unknown_company(client):
    body = _convert(client)
    picks = [m["converted"] for m in body["matched"]]
    r = client.post("/api/rebuild", json={"target": "nope", "picks": picks})
    assert r.status_code == 400


def test_rebuild_needs_at_least_one_pick(client):
    r = client.post("/api/rebuild", json={"target": "kingbet", "picks": []})
    assert r.status_code == 422
