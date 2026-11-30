import datetime
import json

import pandas as pd
from espn_api.basketball.player import Player

from config import get_season
from opponent_factors import NBA_TO_ESPN, US_EASTERN
from predict_tonight import project_tonight
from projections import nba_team
from utils import normalize_name, percentage_calculation

PERCENT_CATEGORIES = {"%FG": ("FGM", "FGA"), "%FT": ("FTM", "FTA"), "%3PM": ("3PM", "3PA")}
# Score weight of close categories that are not marked as primary
SECONDARY_WEIGHT = 0.5
RECENT_GAMES = 5
# Z-score reference population: NBA players with at least this many games / minutes per game
REFERENCE_MIN_GAMES = 5
REFERENCE_MIN_MINUTES = 15


def free_agent_pool(league, size):
    """league.free_agents(size) plus each player's `waiver_until` (US Eastern date he can
    be added; None for a free agent available now).

    Same ESPN request as espn_api's free_agents, which returns both free agents and
    players on waivers but drops the status field.
    """
    filters = {"players": {"filterStatus": {"value": ["FREEAGENT", "WAIVERS"]}, "limit": size,
                           "sortPercOwned": {"sortPriority": 1, "sortAsc": False},
                           "sortDraftRanks": {"sortPriority": 100, "sortAsc": True, "value": "STANDARD"}}}
    data = league.espn_request.league_get(params={"view": "kona_player_info", "scoringPeriodId": league.current_week},
                                          headers={"x-fantasy-filter": json.dumps(filters)})
    players = []
    for entry in data["players"]:
        player = Player(entry, league.year)
        process_ms = entry.get("waiverProcessDate") if entry.get("status") == "WAIVERS" else None
        player.waiver_until = (datetime.datetime.fromtimestamp(process_ms / 1000, tz=US_EASTERN).date()
                               if process_ms else None)
        players.append(player)
    return players


def get_player_snapshot(player):
    """Return the player's current-season last-15-day averages, or {} if unavailable."""
    stats_map = getattr(player, "stats", None) or {}
    last_15 = stats_map.get(f"{get_season()}_last_15") or {}
    avg = last_15.get("avg")
    if not isinstance(avg, dict) or not avg:
        return {}

    snapshot = avg.copy()
    percentage_calculation(snapshot)
    return snapshot


def _reference_from_averages(averages):
    """{cat: {"mean", "std"}} over per-player per-game averages (one row per player).

    Percentage categories are measured as impact = (player % - league %) x attempts per
    game, so a 70% shooter on 2 shots barely counts; their entry also holds the league
    percentage ("league").
    """
    reference = {cat: {"mean": averages[cat].mean(), "std": averages[cat].std()}
                 for cat in NBA_TO_ESPN.values()}
    for cat, (made, attempted) in PERCENT_CATEGORIES.items():
        league_pct = averages[made].sum() / averages[attempted].sum()
        impact = (averages[made] / averages[attempted] - league_pct).fillna(0) * averages[attempted]
        reference[cat] = {"mean": impact.mean(), "std": impact.std(), "league": league_pct}
    return reference


def category_reference(logs):
    """Z-score yardstick from this season's NBA rotation players (see _reference_from_averages)."""
    played = logs[logs["MIN"] > 0].rename(columns=NBA_TO_ESPN)
    averages = played.groupby("PLAYER_ID").agg(
        GP=("MIN", "size"), MIN=("MIN", "mean"),
        **{cat: (cat, "mean") for cat in NBA_TO_ESPN.values()})
    rotation = averages[(averages["GP"] >= REFERENCE_MIN_GAMES) & (averages["MIN"] >= REFERENCE_MIN_MINUTES)]
    return _reference_from_averages(rotation)


def espn_category_reference(players):
    """Z-score yardstick from ESPN last-15 averages, for when NBA stats is unreachable:
    the given players (e.g. every roster plus top free agents) averaging enough minutes."""
    snapshots = pd.DataFrame([get_player_snapshot(player) for player in players])
    snapshots = snapshots.reindex(columns=["MIN"] + list(NBA_TO_ESPN.values())).fillna(0)
    return _reference_from_averages(snapshots[snapshots["MIN"] >= REFERENCE_MIN_MINUTES])


def category_z(df, cat, reference):
    """Z-score of each row in one category vs the reference; TO negated (fewer is better).

    Percentage categories need the attempts column (e.g. FGA for %FG) in df.
    """
    ref = reference[cat]
    if cat in PERCENT_CATEGORIES:
        values = (df[cat] - ref["league"]) * df[PERCENT_CATEGORIES[cat][1]]
    else:
        values = df[cat]
    z = (values - ref["mean"]) / ref["std"]
    return -z if cat == "TO" else z


def add_score(df, categories, reference, primary=None):
    """Score = weighted sum of category z-scores, so standing out in a scarce category
    (e.g. blocks) is worth more than in one where most players are alike (e.g. TO).

    Categories outside `primary` count SECONDARY_WEIGHT; all count fully when primary is None.
    Returns df sorted by Score.
    """
    df = df.copy()
    df["Score"] = 0.0
    for cat in categories:
        if cat not in df.columns or cat not in reference or not reference[cat]["std"]:
            continue

        weight = 1.0 if primary is None or cat in primary else SECONDARY_WEIGHT
        df["Score"] += weight * category_z(df, cat, reference).fillna(0)

    return df.sort_values(by="Score", ascending=False)


def recommend_players(league, close_categories, reference, pool_size=100, primary=None):
    """Return all eligible free agents ranked by how much they help in the close categories.

    reference comes from category_reference. The UI handles pagination, so the full
    sorted list is returned. Players on waivers are kept, with the date they clear.
    """
    if not close_categories:
        return pd.DataFrame()

    free_agents = free_agent_pool(league, pool_size)
    free_agents = [player for player in free_agents if not getattr(player, "injured", False)]

    data = []
    for player in free_agents:
        player_stats = get_player_snapshot(player)
        if not player_stats:
            continue

        row = {
            "Name": player.name,
            "Position": player.position,
            "Team": getattr(player, "proTeam", ""),
            "Waivers until": getattr(player, "waiver_until", None) or "",
        }

        for cat in close_categories:
            row[cat] = player_stats.get(cat, 0)
            if cat in PERCENT_CATEGORIES:
                attempted = PERCENT_CATEGORIES[cat][1]
                row[attempted] = player_stats.get(attempted, 0)

        data.append(row)

    if not data:
        return pd.DataFrame()

    df = add_score(pd.DataFrame(data), close_categories, reference, primary)
    cols = ["Name", "Position", "Team"] + close_categories + ["Score", "Waivers until"]
    return df[cols].reset_index(drop=True)


def game_log_summary(logs, categories, names):
    """{normalized name: stats} from this season's NBA games played, for the given names.

    MIN L5 = average minutes over the last RECENT_GAMES games. Per counting category:
    '<cat> med' (median) and '<cat> range' (25th-75th percentile, the middle half of his
    nights). Per percentage category: '<cat> season' from season made / attempted totals.
    """
    played = logs[logs["MIN"] > 0].rename(columns=NBA_TO_ESPN)
    played = played.assign(KEY=played["PLAYER_NAME"].map(normalize_name))
    played = played[played["KEY"].isin(names)].sort_values("GAME_DATE")

    summary = {}
    for key, games in played.groupby("KEY"):
        row = {"GP": len(games), "MIN L5": games["MIN"].tail(RECENT_GAMES).mean()}
        for cat in categories:
            if cat in PERCENT_CATEGORIES:
                made, attempted = PERCENT_CATEGORIES[cat]
                total = games[attempted].sum()
                row[f"{cat} season"] = games[made].sum() / total if total else None
            elif cat in games:
                low, high = games[cat].quantile([0.25, 0.75])
                row[f"{cat} med"] = games[cat].median()
                row[f"{cat} range"] = f"{low:.0f}-{high:.0f}"
        summary[key] = row
    return summary


def recommend_tonight(league, close_categories, ctx, reference, pool_size=100, primary=None):
    """Free agents with a game tonight, ranked by their projections in the close categories.

    ctx comes from predict_tonight.tonight_context (opponent factors, teammate injuries),
    reference from category_reference.
    Players on waivers are left out (they cannot be added for tonight). Free agents have
    no ESPN schedule, so each gets tonight's game from ctx['opponents'].
    Adds the median / middle-half range of his games and DAY_TO_DAY teammates, which
    the projection does not account for. Without NBA data (ctx['logs'] None) the list
    is ESPN-only: projection from ESPN averages, no median / range columns.
    """
    if not close_categories:
        return pd.DataFrame()

    pool = []
    for player in free_agent_pool(league, pool_size):
        team = nba_team(getattr(player, "proTeam", ""))
        if getattr(player, "injured", False) or player.waiver_until or team not in ctx["opponents"]:
            continue
        player.schedule = {0: {"date": ctx["tonight"], "team": ctx["opponents"][team]}}
        pool.append(player)

    df = project_tonight(pool, ctx)
    if df.empty:
        return df

    teams = {player.name: nba_team(player.proTeam) for player in pool}
    summary = (game_log_summary(ctx["logs"], close_categories, {normalize_name(name) for name in teams})
               if ctx["logs"] is not None else {})
    df = df.assign(Team=df["PLAYER"].map(teams))
    df = df.join(pd.DataFrame([summary.get(normalize_name(name), {}) for name in df["PLAYER"]], index=df.index))
    df["Unsure teammates"] = [
        ", ".join(name for name in ctx["day_to_day_by_team"].get(team, []) if name != player)
        for player, team in zip(df["PLAYER"], df["Team"])
    ]
    # Rank on the average of projection and median, so neither one outlier night nor
    # a stale preseason projection dominates; percentages use the projection only.
    ranked = df.copy()
    for cat in close_categories:
        if f"{cat} med" in ranked:
            ranked[cat] = (df[cat] + df[f"{cat} med"].fillna(df[cat])) / 2
    df["Score"] = add_score(ranked, close_categories, reference, primary)["Score"]
    df = df.sort_values(by="Score", ascending=False)

    category_cols = []
    for cat in close_categories:
        category_cols += [cat, f"{cat} season"] if cat in PERCENT_CATEGORIES else [cat, f"{cat} med", f"{cat} range"]
    cols = ["PLAYER", "POS", "STATUS", "Team", "OPPONENT", "GP", "MIN", "MIN L5", "INJ_MIN"] \
        + category_cols + ["Score", "Unsure teammates"]
    df = df[[col for col in cols if col in df.columns]]

    decimals = {col: 3 if col.split(" ")[0] in PERCENT_CATEGORIES else 1 for col in df.columns}
    decimals["Score"] = 2
    return (df.round(decimals)
            .rename(columns={"PLAYER": "Name", "POS": "Position", "STATUS": "Status", "OPPONENT": "Opp",
                             "INJ_MIN": "Injury MIN"})
            .reset_index(drop=True))
