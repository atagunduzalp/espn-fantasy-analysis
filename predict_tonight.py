"""Tonight's per-game projections for one fantasy team, saved to data/predictions/.

Usage: python predict_tonight.py LEAGUE_ID "Team Name"
"""
import datetime
import os
import sys

import pandas as pd
from espn_api.basketball import League

from config import get_season
from opponent_factors import US_EASTERN, compute_projection_factors, nba_day, try_load_game_logs
from projections import game_date_us, nba_team, project_roster, team_totals
from teammate_injuries import injury_adjustments, out_players_by_team

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
PREDICTIONS_DIR = os.path.join(DATA_DIR, "predictions")

SHOW = ["MIN", "PTS", "REB", "AST", "STL", "BLK", "TO", "3PM", "%FG", "%FT"]
# Top free agents (by ESPN ownership) checked for OUT status in addition to all fantasy rosters
FREE_AGENT_SCAN = 25


def prediction_path(date, team_name):
    return os.path.join(PREDICTIONS_DIR, f"{date}_{team_name.replace(' ', '_')}.csv")


def opponent_effect_table(df, categories=("PTS", "REB", "AST", "STL", "BLK", "TO", "3PM")):
    """One row per player/game: '24.1->24.9 +3%' per category, plus the FG% change."""
    table = df[["PLAYER", "OPPONENT"]].copy()
    for cat in categories:
        base, factor = df[f"BASE_{cat}"], df[f"OPPF_{cat}"]
        table[cat] = [f"{b:.1f}->{b * f:.1f} {(f - 1) * 100:+.0f}%" for b, f in zip(base, factor)]
    fg_change = df["OPPF_FGM"] / df["OPPF_FGA"] - 1
    table["FG%"] = [f"{c * 100:+.1f}%" for c in fg_change]
    return table


def tonight_opponents(players, date):
    """{NBA team: NBA opponent} for games on `date`, read from the players' ESPN schedules.

    Free agents have no schedule, so pass rostered players; together they cover
    practically every NBA team.
    """
    opponents = {}
    for player in players:
        for game in (getattr(player, "schedule", None) or {}).values():
            if game_date_us(game["date"]) == date:
                opponents[nba_team(player.proTeam)] = nba_team(game["team"])
    return opponents


def tonight_context(league, nba_logs=None):
    """Everything needed to project tonight's games: NBA logs, opponent factors and
    teammate-injury adjustments (OUT players across every fantasy roster plus the top
    free agents, i.e. injured starters nobody rostered). Also tonight's NBA matchups
    and the DAY_TO_DAY players per team, who are not in the adjustments.

    nba_logs: optional (logs, fetched_at) already loaded; loaded here when None.
    Without NBA data (logs None) projections are ESPN averages only: no opponent
    factors or teammate-injury adjustments.
    """
    logs, fetched_at = nba_logs or try_load_game_logs()
    rostered = [p for t in league.teams for p in t.roster]
    scanned = rostered + league.free_agents(size=FREE_AGENT_SCAN)
    out_by_team = out_players_by_team(scanned, nba_team)
    adjustments = {}
    if logs is not None:
        for nba_abbr, names in out_by_team.items():
            adjustments.update(injury_adjustments(logs, nba_abbr, names))
    tonight = nba_day(datetime.datetime.now(US_EASTERN))
    return {
        "logs": logs,
        "fetched_at": fetched_at,
        # get_factor returns 1.0 (no effect) for anything missing from an empty table
        "factors": compute_projection_factors(logs) if logs is not None else pd.DataFrame(),
        "out_by_team": out_by_team,
        "day_to_day_by_team": out_players_by_team(scanned, nba_team, status="DAY_TO_DAY"),
        "adjustments": adjustments,
        "tonight": tonight,
        "opponents": tonight_opponents(rostered, tonight),
    }


def project_tonight(roster, ctx):
    """Tonight's projections for a roster, with INJ_MIN = minutes added by teammate injuries."""
    df = project_roster(roster, ctx["factors"], ctx["tonight"], ctx["tonight"], adjustments=ctx["adjustments"])
    if not df.empty:
        unadjusted = project_roster(roster, ctx["factors"], ctx["tonight"], ctx["tonight"])
        df["INJ_MIN"] = df["MIN"] - unadjusted["MIN"]
    return df


def data_header(ctx):
    if ctx["logs"] is None:
        return "NBA data unavailable: ESPN averages only, no opponent or teammate-injury effects"
    return (f"NBA data as of {ctx['fetched_at']:%Y-%m-%d %H:%M} ET, "
            f"games through {ctx['logs']['GAME_DATE'].max()}")


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    league_id, team_name = int(sys.argv[1]), sys.argv[2]

    league = League(league_id=league_id, year=get_season(), debug=False)
    team = next((t for t in league.teams if t.team_name == team_name), None)
    if team is None:
        sys.exit(f"Team not found. Teams: {[t.team_name for t in league.teams]}")

    ctx = tonight_context(league)
    tonight, out_by_team = ctx["tonight"], ctx["out_by_team"]
    df = project_tonight(team.roster, ctx)
    if df.empty:
        sys.exit(f"No games for {team_name} on {tonight}.")

    print(f"{team_name}: projections for {tonight} ({data_header(ctx)})\n")
    print(df[["PLAYER", "POS", "STATUS", "OPPONENT"] + SHOW + ["INJ_MIN"]].round(2).to_string(index=False))

    print("\nOpponent effect: baseline -> after opponent (% change), before teammate injuries")
    print(opponent_effect_table(df).to_string(index=False))

    print(f"\nOUT players used for teammate adjustments (rosters + top {FREE_AGENT_SCAN} free agents):")
    for nba_abbr, names in sorted(out_by_team.items()):
        print(f"  {nba_abbr}: {', '.join(names)}")

    print("\nTotals (OUT players excluded):")
    print(pd.Series(team_totals(df))[SHOW[1:]].round(2).to_string())

    os.makedirs(PREDICTIONS_DIR, exist_ok=True)
    path = prediction_path(tonight, team_name)
    df.assign(CREATED_AT=datetime.datetime.now(US_EASTERN).isoformat(timespec="minutes")).to_csv(path, index=False)
    print(f"\nSaved to {os.path.relpath(path)}")


if __name__ == "__main__":
    main()
