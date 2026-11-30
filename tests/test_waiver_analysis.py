import pandas as pd
import pytest

from config import get_season
from waiver_analysis import add_score, category_reference, espn_category_reference

REFERENCE = {
    "BLK": {"mean": 0.5, "std": 0.4},
    "TO": {"mean": 1.5, "std": 0.8},
    "%FG": {"mean": 0.0, "std": 0.5, "league": 0.47},
}


def test_scarce_category_outweighs_common_one():
    # Equal raw gaps above / below the mean: +1.0 BLK is 2.5 std, -1.0 TO only 1.25 std
    df = pd.DataFrame({"Name": ["blocker", "careful"], "BLK": [1.5, 0.5], "TO": [1.5, 0.5]})
    scored = add_score(df, ["BLK", "TO"], REFERENCE).set_index("Name")["Score"]
    assert scored["blocker"] == pytest.approx(2.5)
    assert scored["careful"] == pytest.approx(1.25)


def test_fg_percentage_is_weighted_by_attempts():
    df = pd.DataFrame({"Name": ["two shots", "volume"], "%FG": [0.70, 0.55], "FGA": [2, 15]})
    scored = add_score(df, ["%FG"], REFERENCE).set_index("Name")["Score"]
    assert scored["volume"] > scored["two shots"]


def test_secondary_categories_count_half():
    df = pd.DataFrame({"Name": ["a"], "BLK": [0.9], "TO": [1.5]})
    assert add_score(df, ["BLK", "TO"], REFERENCE, primary=["TO"])["Score"].iloc[0] == pytest.approx(0.5)


def test_reference_uses_rotation_players_only():
    rows = []
    for game in range(5):
        rows.append({"PLAYER_ID": 1, "MIN": 30, "BLK": 2, "FGM": 5, "FGA": 10})
        rows.append({"PLAYER_ID": 2, "MIN": 20, "BLK": 0, "FGM": 4, "FGA": 10})
        rows.append({"PLAYER_ID": 3, "MIN": 5, "BLK": 9, "FGM": 0, "FGA": 1})  # bench, excluded
    logs = pd.DataFrame(rows)
    for col in ["PTS", "REB", "AST", "STL", "TOV", "FG3M", "FG3A", "FTM", "FTA"]:
        logs[col] = 1

    reference = category_reference(logs)
    assert reference["BLK"]["mean"] == pytest.approx(1.0)
    assert reference["%FG"]["league"] == pytest.approx(0.45)


class FakePlayer:
    def __init__(self, last_15):
        self.stats = {f"{get_season()}_last_15": {"avg": last_15}}


def test_espn_reference_uses_players_with_enough_minutes():
    players = [
        FakePlayer({"MIN": 30, "BLK": 2.0, "FGM": 5, "FGA": 10}),
        FakePlayer({"MIN": 20, "BLK": 0.0, "FGM": 4, "FGA": 10}),
        FakePlayer({"MIN": 5, "BLK": 9.0, "FGM": 0, "FGA": 1}),  # bench, excluded
    ]
    reference = espn_category_reference(players)
    assert reference["BLK"]["mean"] == pytest.approx(1.0)
    assert reference["%FG"]["league"] == pytest.approx(0.45)
