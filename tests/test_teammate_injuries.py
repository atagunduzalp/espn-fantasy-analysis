import pandas as pd

from opponent_factors import primary_position
from teammate_injuries import injury_adjustments, out_players_by_team, position_similarity, team_profiles

# Per game: star guard 35 min / 20 FGA, backup guard 20 min / 6 FGA,
# forward 30 min / 10 FGA, center 28 min / 6 FGA
ROSTER = [
    (1, "Star Guard", "G", 35, 20, 9, 5),
    (2, "Backup Guard", "G", 20, 6, 3, 2),
    (3, "Wing Forward", "F", 30, 10, 5, 2),
    (4, "Big Center", "C", 28, 6, 4, 1),
]


def _logs(games=4):
    rows = []
    for game in range(games):
        for pid, name, pos, minutes, fga, fgm, ast in ROSTER:
            row = {"PLAYER_ID": pid, "PLAYER_NAME": name, "POSITION": pos, "TEAM_ABBREVIATION": "MIN",
                   "GAME_ID": f"g{game}", "GAME_DATE": f"2026-10-2{game}", "MIN": minutes,
                   "FGA": fga, "FGM": fgm, "AST": ast}
            row.update({col: 0 for col in ["PTS", "REB", "STL", "BLK", "TOV", "FG3M", "FG3A", "FTM", "FTA"]})
            row["PTS"] = 2 * fgm
            rows.append(row)
    return pd.DataFrame(rows)


class FakePlayer:
    def __init__(self, name, pro_team, status):
        self.name, self.proTeam, self.injuryStatus = name, pro_team, status


def test_team_profiles_rates():
    profiles, team_per_game = team_profiles(_logs(), "MIN")

    assert abs(profiles.loc["star guard", "rate_FGA"] - 20 / 35) < 1e-9
    assert team_per_game["FGA"] == 42


def test_no_adjustment_when_nobody_out():
    assert injury_adjustments(_logs(), "MIN", []) == {}
    assert injury_adjustments(_logs(), "MIN", ["Someone Else"]) == {}


def test_star_out_boosts_teammates_minutes_and_volume():
    adj = injury_adjustments(_logs(), "MIN", ["Star Guard"])

    assert "star guard" not in adj
    backup, forward, center = adj["backup guard"], adj["wing forward"], adj["big center"]

    # Everyone plays more; the same-position backup gains the most relative minutes
    assert backup["MIN"] > forward["MIN"] > 1.0
    assert backup["MIN"] > center["MIN"] > 1.0
    # Volume rises beyond minutes alone (usage redistribution)
    assert backup["FGA"] > backup["MIN"]
    # Efficiency cost: FGM rises less than FGA
    assert backup["FGM"] < backup["FGA"]


def test_minutes_are_capped():
    adj = injury_adjustments(_logs(), "MIN", ["Star Guard", "Wing Forward", "Big Center"])

    assert 20 * adj["backup guard"]["MIN"] <= 40 + 1e-9


def test_out_players_by_team_maps_espn_abbreviations():
    players = [FakePlayer("Anthony Edwards", "MIN", "OUT"),
               FakePlayer("Joel Embiid", "PHL", "OUT"),
               FakePlayer("Healthy Guy", "MIN", "ACTIVE")]

    out = out_players_by_team(players, lambda abbr: {"PHL": "PHI"}.get(abbr, abbr))

    assert out == {"MIN": ["Anthony Edwards"], "PHI": ["Joel Embiid"]}


def test_primary_position_leans_to_bigger_position():
    assert primary_position("F-C") == "C"
    assert primary_position("C-F") == "C"
    assert primary_position("G-F") == "F"
    assert primary_position("F-G") == "F"
    assert primary_position("G") == "G"
    assert primary_position("") == ""


def test_hybrid_big_out_favors_centers_then_forwards_then_guards():
    to_c = position_similarity("F-C", "C")
    to_f = position_similarity("F-C", "F")
    to_g = position_similarity("F-C", "G")

    assert to_c > to_f > to_g
    assert abs(to_c - (2 / 3 + 1 / 3 * 0.5)) < 1e-9


def test_hybrid_wing_out_favors_forwards_then_guards():
    assert position_similarity("G-F", "F") > position_similarity("G-F", "G") > position_similarity("G-F", "C")
    assert position_similarity("G", "G") == 1.0


def test_hybrid_big_out_gives_center_more_than_forward():
    logs = _logs()
    logs.loc[logs["PLAYER_NAME"] == "Star Guard", "POSITION"] = "F-C"

    adj = injury_adjustments(logs, "MIN", ["Star Guard"])

    center_added = 28 * (adj["big center"]["MIN"] - 1)
    forward_added = 30 * (adj["wing forward"]["MIN"] - 1)
    guard_added = 20 * (adj["backup guard"]["MIN"] - 1)
    assert center_added > forward_added > guard_added


def test_adjustment_scaled_by_games_played_with_the_missing_player():
    # Game 4: star leaves after 5 min (injury); a new center plays only that game
    logs = _logs(games=4)
    extra = logs[logs["GAME_ID"] == "g3"].copy()
    extra["GAME_ID"], extra["GAME_DATE"] = "g4", "2026-10-24"
    extra.loc[extra["PLAYER_NAME"] == "Star Guard", "MIN"] = 5
    new_center = extra[extra["PLAYER_NAME"] == "Big Center"].assign(PLAYER_ID=5, PLAYER_NAME="New Center")
    logs = pd.concat([logs, extra, new_center], ignore_index=True)

    adj = injury_adjustments(logs, "MIN", ["Star Guard"])

    # Only played without the star -> already boosted, no adjustment
    assert all(abs(v - 1.0) < 1e-9 for v in adj["new center"].values())
    # 4 of 5 games with the star -> 4/5 of the full adjustment
    full = injury_adjustments(_logs(), "MIN", ["Star Guard"])["backup guard"]["MIN"]
    partial = adj["backup guard"]["MIN"]
    assert 1.0 < partial < full
