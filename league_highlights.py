"""Tonight's standouts across every player on the fantasy league's rosters.

Projects all rostered players with a game tonight (opponent + teammate injuries)
and lists the best and worst matchups and the biggest injury-driven minute gains.
Saved to data/highlights/<date>.csv.

Usage: python league_highlights.py LEAGUE_ID [TOP_N]
"""
import os
import sys

import pandas as pd
from espn_api.basketball import League

from config import get_season
from predict_tonight import DATA_DIR, data_header, project_tonight, tonight_context

HIGHLIGHTS_DIR = os.path.join(DATA_DIR, "highlights")

# Categories in the matchup score; TO counts negatively (more turnovers is worse)
SCORE_CATEGORIES = ["PTS", "REB", "AST", "STL", "BLK", "3PM"]
SHOW = ["PLAYER", "OWNER", "OPPONENT", "MIN", "PTS", "REB", "AST", "STL", "BLK", "TO", "3PM", "%FG"]


def add_matchup_score(df):
    """MATCHUP = average % change vs baseline over PTS, REB, AST, STL, BLK, 3PM, -TO
    and FG%, combining opponent and teammate-injury effects."""
    changes = pd.DataFrame({cat: df[cat] / df[f"BASE_{cat}"].where(df[f"BASE_{cat}"] > 0) - 1
                            for cat in SCORE_CATEGORIES})
    changes["TO"] = -(df["TO"] / df["BASE_TO"].where(df["BASE_TO"] > 0) - 1)
    base_fg = df["BASE_FGM"] / df["BASE_FGA"].where(df["BASE_FGA"] > 0)
    changes["FG%"] = df["%FG"] / base_fg - 1
    return df.assign(MATCHUP=changes.mean(axis=1, skipna=True) * 100)


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    league_id = int(sys.argv[1])
    top_n = int(sys.argv[2]) if len(sys.argv) > 2 else 10

    league = League(league_id=league_id, year=get_season(), debug=False)
    ctx = tonight_context(league)

    frames = [project_tonight(team.roster, ctx).assign(OWNER=team.team_name) for team in league.teams]
    df = pd.concat([f for f in frames if not f.empty], ignore_index=True)
    df = add_matchup_score(df[df["STATUS"] != "OUT"])
    if df.empty:
        sys.exit(f"No games tonight ({ctx['tonight']}).")

    print(f"League highlights for {ctx['tonight']}: {len(df)} rostered players with a game ({data_header(ctx)})")
    print("MATCHUP = average % change vs the player's baseline (opponent + teammate injuries)\n")

    def show(title, rows, extra):
        print(title)
        print(rows[SHOW + extra].round({**{c: 1 for c in SHOW[3:]}, "%FG": 3, "MATCHUP": 1, "INJ_MIN": 1})
              .to_string(index=False))
        print()

    by_matchup = df.sort_values("MATCHUP", ascending=False)
    show(f"Best matchups (top {top_n})", by_matchup.head(top_n), ["MATCHUP"])
    show(f"Worst matchups (bottom {top_n})", by_matchup.tail(top_n).iloc[::-1], ["MATCHUP"])
    injured = df[df["INJ_MIN"] >= 1].sort_values("INJ_MIN", ascending=False)
    show(f"Injury opportunities (most minutes added, top {top_n})", injured.head(top_n), ["INJ_MIN", "MATCHUP"])

    os.makedirs(HIGHLIGHTS_DIR, exist_ok=True)
    path = os.path.join(HIGHLIGHTS_DIR, f"{ctx['tonight']}.csv")
    by_matchup.to_csv(path, index=False)
    print(f"Saved all {len(df)} players to {os.path.relpath(path)}")


if __name__ == "__main__":
    main()
