from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.matcher import find_match
from app.teams import TeamNames, normalize

KO = datetime(2030, 1, 2, 15, 0, tzinfo=timezone.utc)
FIVE_MIN = timedelta(minutes=5)


@dataclass
class Fx:
    home: str
    away: str
    kickoff: datetime


def test_normalize_handles_case_spaces_dots_and_accents():
    assert normalize("  Bayern   München ") == "bayern munchen"
    assert normalize("R. Madrid") == "r madrid"


def test_aliases_map_different_spellings_to_one_name(names):
    assert names.same_team("Man Utd", "Manchester United")
    assert names.same_team("Man United", "manchester united fc")
    assert names.same_team("Spurs", "Tottenham Hotspur")
    assert names.same_team("Yanga", "Young Africans SC")
    assert names.same_team("Bayern München", "Bayern Munich")
    assert not names.same_team("AC Milan", "Inter Milan")


def test_unknown_names_still_match_themselves():
    names = TeamNames({})
    assert names.same_team("Some New FC", "some new fc")


def test_exact_match(names):
    fx = Fx("Manchester United", "Liverpool FC", KO)
    assert find_match("Man Utd", "Liverpool", KO, [fx], names, FIVE_MIN) is fx


def test_kickoff_a_few_minutes_apart_is_same_match(names):
    fx = Fx("Manchester United", "Liverpool", KO + timedelta(minutes=3))
    assert find_match("Man Utd", "Liverpool", KO, [fx], names, FIVE_MIN) is fx


def test_kickoff_tolerance_boundary(names):
    at_limit = Fx("Arsenal", "Spurs", KO - timedelta(minutes=5))
    too_far = Fx("Arsenal", "Spurs", KO + timedelta(minutes=6))
    assert find_match("Arsenal", "Tottenham", KO, [at_limit], names, FIVE_MIN) is at_limit
    assert find_match("Arsenal", "Tottenham", KO, [too_far], names, FIVE_MIN) is None


def test_same_teams_on_another_day_is_a_different_match(names):
    fx = Fx("Arsenal", "Spurs", KO + timedelta(days=7))
    assert find_match("Arsenal", "Spurs", KO, [fx], names, FIVE_MIN) is None


def test_picks_the_closest_kickoff(names):
    far = Fx("Arsenal", "Spurs", KO + timedelta(minutes=4))
    near = Fx("Arsenal", "Spurs", KO + timedelta(minutes=1))
    assert find_match("Arsenal", "Spurs", KO, [far, near], names, FIVE_MIN) is near


def test_swapped_home_and_away_does_not_match(names):
    fx = Fx("Liverpool", "Manchester United", KO)
    assert find_match("Man Utd", "Liverpool", KO, [fx], names, FIVE_MIN) is None


def test_no_candidates(names):
    assert find_match("Arsenal", "Spurs", KO, [], names, FIVE_MIN) is None
