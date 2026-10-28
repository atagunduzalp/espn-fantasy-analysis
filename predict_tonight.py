"""Tonight's per-game projections for one fantasy team, saved to data/predictions/.

Usage: python predict_tonight.py LEAGUE_ID "Team Name"
"""
import datetime
import os
import sys

import pandas as pd
from espn_api.basketball import League

from config import get_season
from opponent_factors import US_EASTERN, compute_projection_factors, load_game_logs, nba_day
from projections import project_roster, team_totals

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
PREDICTIONS_DIR = os.path.join(DATA_DIR, "predictions")

SHOW = ["MIN", "PTS", "REB", "AST", "STL", "BLK", "TO", "3PM", "%FG", "%FT"]


def prediction_path(date, team_name):
    return os.path.join(PREDICTIONS_DIR, f"{date}_{team_name.replace(' ', '_')}.csv")


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    league_id, team_name = int(sys.argv[1]), sys.argv[2]

    league = League(league_id=league_id, year=get_season(), debug=False)
    team = next((t for t in league.teams if t.team_name == team_name), None)
    if team is None:
        sys.exit(f"Team not found. Teams: {[t.team_name for t in league.teams]}")

    logs, fetched_at = load_game_logs()
    factors = compute_projection_factors(logs)

    tonight = nba_day(datetime.datetime.now(US_EASTERN))
    df = project_roster(team.roster, factors, tonight, tonight)
    if df.empty:
        sys.exit(f"No games for {team_name} on {tonight}.")

    print(f"{team_name}: projections for {tonight} "
          f"(NBA data as of {fetched_at:%Y-%m-%d %H:%M} ET, games through {logs['GAME_DATE'].max()})\n")
    print(df[["PLAYER", "POS", "STATUS", "OPPONENT"] + SHOW].round(2).to_string(index=False))

    print("\nTotals (OUT players excluded):")
    print(pd.Series(team_totals(df))[SHOW[1:]].round(2).to_string())

    os.makedirs(PREDICTIONS_DIR, exist_ok=True)
    path = prediction_path(tonight, team_name)
    df.assign(CREATED_AT=datetime.datetime.now(US_EASTERN).isoformat(timespec="minutes")).to_csv(path, index=False)
    print(f"\nSaved to {os.path.relpath(path)}")


if __name__ == "__main__":
    main()
