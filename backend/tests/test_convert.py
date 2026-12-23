from datetime import timedelta
from itertools import permutations

import pytest

from app.adapters.fake_data import DEMO_SETUP
from app.companies import COMPANIES
from app.convert import convert
from app.picks import CodeExpired, CodeNotFound, Reason, total_odds

from .conftest import TOLERANCE, make_company, slip


def test_slip_with_one_pick_not_offered_on_target(names):
    """betPawa's short slip starts with Man Utd v Liverpool, which Betsasa doesn't list."""
    betpawa, betsasa = make_company("betpawa"), make_company("betsasa")
    code = betpawa.demo_codes()[0]
    result = convert(code, betpawa, betsasa, names, TOLERANCE)

    assert len(result.original) == 3
    assert [m.index for m in result.matched] == [1, 2]
    assert len(result.unmatched) == 1
    missing = result.unmatched[0]
    assert missing.index == 0
    assert (missing.pick.home, missing.pick.away) == ("Man Utd", "Liverpool")
    assert missing.reason is Reason.MATCH_NOT_OFFERED

    assert result.new_code is not None and result.new_code.startswith("BSS-")
    assert result.old_total_odds == total_odds(result.original)
    assert result.new_total_odds == total_odds([m.converted for m in result.matched])


def test_converted_picks_use_target_names(names):
    betpawa, betway = make_company("betpawa"), make_company("betway")
    result = convert(betpawa.demo_codes()[0], betpawa, betway, names, TOLERANCE)
    first, second = result.matched[0], result.matched[1]
    assert (first.original.home, first.original.away) == ("Man Utd", "Liverpool")
    assert (first.converted.home, first.converted.away) == ("Manchester United", "Liverpool FC")
    assert second.original.away == "Spurs"
    assert second.converted.away == "Tottenham Hotspur"
    assert (second.converted.market, second.converted.outcome) == ("OU_2.5", "OVER")


def test_market_not_offered_anywhere_on_target(names):
    """Betway has no 'both teams to score' market, and doesn't list Chelsea v Everton."""
    betpawa, betway = make_company("betpawa"), make_company("betway")
    result = convert(betpawa.demo_codes()[1], betpawa, betway, names, TOLERANCE)
    by_reason = {}
    for u in result.unmatched:
        by_reason.setdefault(u.reason, []).append(u.pick)
    assert all(p.market == "BTTS" for p in by_reason[Reason.MARKET_NOT_OFFERED])
    assert any(p.market == "BTTS" for p in result.original)
    assert [(p.home, p.away) for p in by_reason[Reason.MATCH_NOT_OFFERED]] == [("Chelsea", "Everton")]
    assert len(result.matched) + len(result.unmatched) == len(result.original)


def test_market_missing_on_one_match_only(names):
    """King Bet has BTTS in general, but not on Arsenal v Tottenham."""
    sportybet, kingbet = make_company("sportybet"), make_company("kingbet")
    result = convert(sportybet.demo_codes()[1], sportybet, kingbet, names, TOLERANCE)
    ars_tot = [u for u in result.unmatched if u.pick.home == "Arsenal"]
    assert ars_tot and ars_tot[0].pick.market == "BTTS"
    assert ars_tot[0].reason is Reason.MARKET_NOT_OFFERED
    assert any(m.converted.market == "BTTS" for m in result.matched), "BTTS works elsewhere"


def test_kickoff_few_minutes_late_still_matches(names):
    """SportyBet lists Man Utd v Liverpool 3 minutes later than betPawa."""
    betpawa, sportybet = make_company("betpawa"), make_company("sportybet")
    result = convert(betpawa.demo_codes()[0], betpawa, sportybet, names, TOLERANCE)
    first = result.matched[0]
    assert first.index == 0
    assert first.converted.kickoff - first.original.kickoff == timedelta(minutes=3)


def test_tighter_tolerance_drops_the_late_listing(names):
    betpawa, sportybet = make_company("betpawa"), make_company("sportybet")
    result = convert(betpawa.demo_codes()[0], betpawa, sportybet, names, timedelta(minutes=2))
    assert result.unmatched[0].index == 0
    assert result.unmatched[0].reason is Reason.MATCH_NOT_OFFERED


@pytest.mark.parametrize("source_id, target_id", [
    ("betpawa", "sportybet"),
    ("sportpesa", "1xbet"),     # Swahili markets -> coded markets
    ("betika", "parimatch"),    # alt team names -> short team names
    ("dbbet", "wasafibet"),     # verbose markets -> numeric, alt -> CAPS names
    ("kingbet", "bikosport"),
])
def test_conversion_between_different_pairs(source_id, target_id, names):
    source, target = make_company(source_id), make_company(target_id)
    result = convert(source.demo_codes()[1], source, target, names, TOLERANCE)
    assert result.matched, "at least some picks move"
    assert len(result.matched) + len(result.unmatched) == len(result.original)
    for m in result.matched:
        assert (m.converted.market, m.converted.outcome) == (m.original.market, m.original.outcome)
        assert names.same_team(m.converted.home, m.original.home)
        assert names.same_team(m.converted.away, m.original.away)


def test_every_pair_converts_and_new_code_round_trips(names):
    """All 22 x 21 demo pairs, both demo slips: something always moves, and the new code works.
    (22bet and Melbet have no made-up data; they only work with real OddsPapi odds.)"""
    companies = {c.id: make_company(c.id) for c in COMPANIES if c.id in DEMO_SETUP}
    assert len(companies) == 22
    for source, target in permutations(companies.values(), 2):
        for code in source.demo_codes():
            result = convert(code, source, target, names, TOLERANCE)
            assert result.matched, f"{code} {source.id} -> {target.id}: nothing matched"
            assert target.read_code(result.new_code) == [m.converted for m in result.matched]


def test_same_slip_gives_same_code(names):
    betpawa, betway = make_company("betpawa"), make_company("betway")
    a = convert(betpawa.demo_codes()[0], betpawa, betway, names, TOLERANCE).new_code
    b = convert(betpawa.demo_codes()[0], betpawa, betway, names, TOLERANCE).new_code
    assert a == b


def test_codes_ignore_case_spaces_and_dashes():
    betpawa = make_company("betpawa")
    code = betpawa.demo_codes()[0]                     # e.g. "BPW-7K2Q9X"
    messy = "  " + code.lower().replace("-", " ") + " "
    assert betpawa.read_code(messy) == betpawa.read_code(code)


def test_unknown_code(names):
    with pytest.raises(CodeNotFound, match="no booking code"):
        convert("NOPE999", make_company("betpawa"), make_company("betway"), names, TOLERANCE)


def test_expired_code(names):
    betpawa = make_company("betpawa")
    expired = [display for display, _, gone in betpawa._cfg.seed_codes if gone][0]
    with pytest.raises(CodeExpired, match="expired"):
        convert(expired, betpawa, make_company("betway"), names, TOLERANCE)


def test_nothing_matched_gives_no_code(names):
    """A one-pick slip on Man Utd v Liverpool can't move to Betsasa, which doesn't list it."""
    betpawa, betsasa = make_company("betpawa"), make_company("betsasa")
    code = betpawa.build_code([slip(betpawa, 0)[0]])
    result = convert(code, betpawa, betsasa, names, TOLERANCE)
    assert result.matched == []
    assert result.new_code is None
    assert result.new_total_odds is None
    assert result.old_total_odds == result.original[0].odds


def test_build_code_rejects_pick_not_offered():
    betpawa, betsasa = make_company("betpawa"), make_company("betsasa")
    with pytest.raises(ValueError, match="not offered"):
        betsasa.build_code([slip(betpawa, 0)[0]])
    with pytest.raises(ValueError):
        betsasa.build_code([])
