import datetime

import pandas as pd
import pytz

from opponent_factors import (
    CATEGORIES,
    US_EASTERN,
    nba_day,
    compute_adjusted_opponent_factors,
    compute_opponent_factors,
    get_factor,
    nba_season_string,
    parse_opponent,
)


def _row(game_id, team, opp, pos, reb, home=True, player_id=0, minutes=30, ast=0):
    matchup = f"{team} vs. {opp}" if home else f"{team} @ {opp}"
    row = {"GAME_ID": game_id, "MATCHUP": matchup, "POS": pos,
           "PLAYER_ID": player_id, "MIN": minutes}
    row.update({col: 0 for col in ["PTS", "REB", "AST", "STL", "BLK", "TOV",
                                   "FG3M", "FG3A", "FGM", "FGA", "FTM", "FTA"]})
    row["REB"] = reb
    row["AST"] = ast
    return row


def test_nba_day_rolls_over_at_2am_eastern():
    istanbul = pytz.timezone("Europe/Istanbul")
    # 00:13 Istanbul on Oct 27 = 17:13 ET on Oct 26, before that night's games
    before_games = istanbul.localize(datetime.datetime(2026, 10, 27, 0, 13))
    # 01:30 ET on Oct 27 = still the Oct 26 NBA day (late games may be running)
    late_night = US_EASTERN.localize(datetime.datetime(2026, 10, 27, 1, 30))
    # 09:49 Istanbul = 02:49 ET -> new NBA day, last night's games are in
    next_morning = istanbul.localize(datetime.datetime(2026, 10, 27, 9, 49))

    assert nba_day(before_games) == datetime.date(2026, 10, 26)
    assert nba_day(late_night) == datetime.date(2026, 10, 26)
    assert nba_day(next_morning) == datetime.date(2026, 10, 27)


def test_nba_season_string():
    assert nba_season_string(2027) == "2026-27"


def test_parse_opponent():
    assert parse_opponent("DET vs. BOS") == "BOS"
    assert parse_opponent("DET @ BOS") == "BOS"


def test_soft_defense_gets_factor_above_one_but_shrunk():
    # Centers grab 20 REB vs SOFT and 10 REB vs everyone else
    logs = pd.DataFrame([
        _row("1", "AAA", "SOFT", "C", 20),
        _row("2", "BBB", "HARD", "C", 10),
        _row("3", "CCC", "HARD", "C", 10),
    ])

    factors = compute_opponent_factors(logs, shrink_games=10)

    raw = 20 / (40 / 3)  # opponent avg / league avg = 1.5
    expected = 1 + (raw - 1) * 1 / (1 + 10)
    assert abs(get_factor(factors, "SOFT", "C", "REB") - expected) < 1e-9
    assert get_factor(factors, "HARD", "C", "REB") < 1.0
    assert factors.loc[("SOFT", "C"), "GAMES"] == 1


def test_more_games_means_less_shrinkage():
    logs = pd.DataFrame(
        [_row(f"s{i}", "AAA", "SOFT", "C", 20) for i in range(20)]
        + [_row(f"h{i}", "BBB", "HARD", "C", 10) for i in range(20)]
    )

    few = compute_opponent_factors(logs.iloc[[0, 20]], shrink_games=10)
    many = compute_opponent_factors(logs, shrink_games=10)

    assert get_factor(many, "SOFT", "C", "REB") > get_factor(few, "SOFT", "C", "REB")


def test_unknown_opponent_or_zero_category_is_neutral():
    logs = pd.DataFrame([_row("1", "AAA", "BOS", "G", 5)])
    factors = compute_opponent_factors(logs)

    assert get_factor(factors, "XXX", "G", "REB") == 1.0
    assert get_factor(factors, "BOS", "G", "BLK") == 1.0  # 0/0 -> neutral
    assert set(CATEGORIES) <= set(factors.columns)


def test_adjusted_accounts_for_who_the_opponent_faced():
    # DAL only faced a playmaker who always has 10 AST; LAL faced a non-passer with 2 AST.
    # Raw method says DAL "allows" lots of assists; adjusted method says DAL is average.
    logs = pd.DataFrame([
        _row("1", "IND", "DAL", "G", 0, player_id=1, ast=10),
        _row("2", "IND", "BOS", "G", 0, player_id=1, ast=10),
        _row("3", "MEM", "LAL", "G", 0, player_id=2, ast=2),
        _row("4", "MEM", "BOS", "G", 0, player_id=2, ast=2),
    ])

    raw = compute_opponent_factors(logs, shrink_games=0)
    adjusted = compute_adjusted_opponent_factors(logs, shrink_games=0)

    assert get_factor(raw, "DAL", "G", "AST") > 1.5
    assert abs(get_factor(adjusted, "DAL", "G", "AST") - 1.0) < 1e-9


def test_adjusted_compares_against_per_minute_norm():
    # Player averages 0.2 AST/min elsewhere; vs DAL plays 20 min and gets 8 AST (expected 4).
    logs = pd.DataFrame([
        _row("1", "IND", "DAL", "G", 0, player_id=1, minutes=20, ast=8),
        _row("2", "IND", "BOS", "G", 0, player_id=1, minutes=30, ast=6),
        _row("3", "IND", "NYK", "G", 0, player_id=1, minutes=30, ast=6),
    ])

    adjusted = compute_adjusted_opponent_factors(logs, shrink_games=0)

    assert abs(get_factor(adjusted, "DAL", "G", "AST") - 2.0) < 1e-9


def test_adjusted_skips_players_without_other_games():
    logs = pd.DataFrame([_row("1", "IND", "DAL", "G", 0, player_id=1, ast=10)])

    adjusted = compute_adjusted_opponent_factors(logs)

    assert get_factor(adjusted, "DAL", "G", "AST") == 1.0
