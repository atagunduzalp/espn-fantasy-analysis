import datetime

import pandas as pd
import pytz

from config import get_season
from opponent_factors import CATEGORIES
from projections import (
    blended_baseline,
    game_date_us,
    nba_team,
    position_group,
    project_game,
    project_player_games,
)


class FakePlayer:
    def __init__(self, stats, schedule=None, position="C"):
        self.stats = stats
        self.schedule = schedule or {}
        self.position = position


def _factors(rows):
    """rows: {(opponent, pos): {category: factor}} -> factor table like compute_projection_factors."""
    index = pd.MultiIndex.from_tuples(list(rows), names=["OPPONENT", "POS"])
    data = [{cat: values.get(cat, 1.0) for cat in CATEGORIES} for values in rows.values()]
    return pd.DataFrame(data, index=index)


def test_team_and_position_mapping():
    assert nba_team("PHL") == "PHI"
    assert nba_team("PHO") == "PHX"
    assert nba_team("BOS") == "BOS"
    assert position_group("PG") == "G"
    assert position_group("PF/C") == "F"
    assert position_group("C") == "C"


def test_blend_weights_windows():
    season = get_season()
    player = FakePlayer({
        f"{season}_last_7": {"avg": {"PTS": 24.0}},
        f"{season}_last_15": {"avg": {"PTS": 20.0}},
        f"{season}_total": {"avg": {"PTS": 18.0}},
    })

    assert abs(blended_baseline(player)["PTS"] - 21.2) < 1e-9


def test_blend_renormalizes_missing_windows():
    season = get_season()
    player = FakePlayer({
        f"{season}_last_15": {"avg": {"PTS": 20.0}},
        f"{season}_total": {"avg": None},
    })

    assert blended_baseline(player)["PTS"] == 20.0
    assert blended_baseline(FakePlayer({})) == {}


def test_project_game_applies_opponent_factor_and_percentages():
    factors = _factors({("PHI", "C"): {"REB": 1.2, "FGM": 1.1}})
    baseline = {"REB": 10.0, "FGM": 5.0, "FGA": 10.0}

    projection = project_game(baseline, "C", "PHI", factors)

    assert abs(projection["REB"] - 12.0) < 1e-9
    assert abs(projection["%FG"] - 0.55) < 1e-9
    # Unknown opponent -> neutral
    assert project_game(baseline, "C", "XXX", factors)["REB"] == 10.0


def test_game_date_uses_us_eastern_calendar():
    # 02:00 in Istanbul on Oct 28 is 19:00 ET on Oct 27
    istanbul = pytz.timezone("Europe/Istanbul")
    tipoff = istanbul.localize(datetime.datetime(2026, 10, 28, 2, 0))

    assert game_date_us(tipoff) == datetime.date(2026, 10, 27)


def test_project_player_games_filters_window_and_maps_team():
    season = get_season()
    et = pytz.timezone("America/New_York")
    schedule = {
        "1": {"team": "PHL", "date": et.localize(datetime.datetime(2026, 10, 27, 19, 0))},
        "2": {"team": "BOS", "date": et.localize(datetime.datetime(2026, 10, 29, 19, 0))},
        "3": {"team": "NYK", "date": et.localize(datetime.datetime(2026, 11, 5, 19, 0))},
    }
    player = FakePlayer({f"{season}_last_15": {"avg": {"REB": 10.0}}}, schedule, position="C")
    factors = _factors({("PHI", "C"): {"REB": 1.2}})

    games = project_player_games(player, factors,
                                 datetime.date(2026, 10, 27), datetime.date(2026, 11, 2))

    assert [g["OPPONENT"] for g in games] == ["PHI", "BOS"]
    assert abs(games[0]["REB"] - 12.0) < 1e-9
    assert games[1]["REB"] == 10.0


def test_baseline_pulls_recent_form_toward_projection_by_games_played():
    season = get_season()
    player = FakePlayer({
        f"{season}_total": {"avg": {"GP": 2, "STL": 3.5}},
        f"{season}_projected": {"avg": {"STL": 1.0}},
    })

    # (2 x 3.5 + 5 x 1.0) / (2 + 5)
    assert abs(blended_baseline(player)["STL"] - 12 / 7) < 1e-9


def test_projection_fades_out_with_more_games():
    season = get_season()

    def stl(games):
        return blended_baseline(FakePlayer({
            f"{season}_total": {"avg": {"GP": games, "STL": 3.0}},
            f"{season}_projected": {"avg": {"STL": 1.0}},
        }))["STL"]

    assert stl(2) < stl(20) < 3.0
    assert stl(20) == (20 * 3.0 + 5 * 1.0) / 25


def test_baseline_uses_projection_alone_before_first_game():
    player = FakePlayer({f"{get_season()}_projected": {"avg": {"PTS": 15.0}}})

    assert blended_baseline(player)["PTS"] == 15.0


def test_adjusted_minutes_are_capped_and_stats_scale_down():
    from projections import apply_adjustment

    projection = {"MIN": 33.0, "PTS": 20.0, "FGM": 8.0, "FGA": 16.0}

    adjusted = apply_adjustment(projection, {"MIN": 1.3, "PTS": 1.3, "FGM": 1.3, "FGA": 1.3})

    assert abs(adjusted["MIN"] - 40.0) < 1e-9
    assert abs(adjusted["PTS"] - 20.0 * 40 / 33) < 1e-9
    assert abs(adjusted["%FG"] - 0.5) < 1e-9


def test_opponent_effect_table_formats_base_after_and_percent():
    from predict_tonight import opponent_effect_table

    row = {"PLAYER": "Mo Bamba", "OPPONENT": "SAS", "OPPF_FGM": 1.04, "OPPF_FGA": 1.07}
    for cat in ["PTS", "REB", "AST", "STL", "BLK", "TO", "3PM"]:
        row[f"BASE_{cat}"], row[f"OPPF_{cat}"] = 10.0, 1.0
    row["OPPF_REB"] = 0.94

    table = opponent_effect_table(pd.DataFrame([row]))

    assert table.loc[0, "REB"] == "10.0->9.4 -6%"
    assert table.loc[0, "PTS"] == "10.0->10.0 +0%"
    assert table.loc[0, "FG%"] == "-2.8%"


def test_matchup_score_averages_changes_and_penalizes_turnovers():
    from league_highlights import add_matchup_score

    row = {"%FG": 0.5, "BASE_FGM": 5.0, "BASE_FGA": 10.0}
    for cat in ["PTS", "REB", "AST", "STL", "BLK", "3PM", "TO"]:
        row[cat], row[f"BASE_{cat}"] = 10.0, 10.0
    row["PTS"] = 12.0   # +20%
    row["TO"] = 12.0    # +20% turnovers -> -20%

    score = add_matchup_score(pd.DataFrame([row]))["MATCHUP"].iloc[0]

    assert abs(score - 0.0) < 1e-9
