"""Teammate injury adjustments: when rotation players are OUT, their minutes and
stat volume go to the teammates who play.

Uses each team's shares from this season's games (no with/without data needed):
  1. Minutes: an OUT player's average minutes go to rotation teammates in
     proportion to their own minutes, weighted by position similarity
     (hybrids like F-C count as a G/F/C mix, see POSITION_MIX).
  2. Volume: per category, part of the team's usual production that the
     remaining players would not reach at their normal per-minute rates
     (REDISTRIBUTION of that gap) is given back in proportion to those rates.
  3. Efficiency: extra shot volume costs a little FG% (USAGE_EFFICIENCY_COST).
  4. With-share: each player's adjustment is scaled by the share of his games in
     which the missing players actually played, so averages already built without
     them are not boosted twice. It fades to 0 as games without them pile up.

Returns per-player multipliers that projections apply on top of the opponent factor.
"""
import numpy as np

from opponent_factors import CATEGORIES, NBA_TO_ESPN, POSITION_MIX
from utils import normalize_name

POSITION_SIMILARITY = {
    ("G", "G"): 1.0, ("F", "F"): 1.0, ("C", "C"): 1.0,
    ("G", "F"): 0.5, ("F", "G"): 0.5, ("F", "C"): 0.5, ("C", "F"): 0.5,
    ("G", "C"): 0.1, ("C", "G"): 0.1,
}
# Share of the missing production that the remaining players absorb
REDISTRIBUTION = 0.6
# Each +10% shot volume lowers FG% by 1% (relative)
USAGE_EFFICIENCY_COST = 0.1
ROTATION_MIN = 10
RECENT_DATES = 5
MAX_MINUTES = 40
# A missing player "was there" in a game if he played at least this share of his usual minutes
PRESENT_SHARE = 0.5


def position_similarity(out_position, receiver_position):
    """Similarity of two NBA positions ('G', 'F-C', ...) as a weighted mix of G/F/C pairs.

    e.g. F-C -> C = 2/3*1.0 + 1/3*0.5 = 0.83, F-C -> F = 0.67, F-C -> G = 0.23
    """
    out_mix = POSITION_MIX.get(out_position, {"F": 1.0})
    receiver_mix = POSITION_MIX.get(receiver_position, {"F": 1.0})
    return sum(out_share * receiver_share * POSITION_SIMILARITY[(a, b)]
               for a, out_share in out_mix.items()
               for b, receiver_share in receiver_mix.items())


def team_profiles(game_logs, team):
    """Current players of an NBA team (played in its last RECENT_DATES games) with
    POS, average MIN and per-minute rates (rate_<CAT>), indexed by normalized name.
    Also returns the team's average per-game totals per category."""
    logs = game_logs[(game_logs["TEAM_ABBREVIATION"] == team) & (game_logs["MIN"] > 0)]
    logs = logs.rename(columns=NBA_TO_ESPN)
    if logs.empty:
        return None, None

    team_per_game = logs.groupby("GAME_ID")[CATEGORIES].sum().mean()

    recent_dates = sorted(logs["GAME_DATE"].unique())[-RECENT_DATES:]
    current = logs.loc[logs["GAME_DATE"].isin(recent_dates), "PLAYER_ID"].unique()
    logs = logs[logs["PLAYER_ID"].isin(current)]

    grouped = logs.groupby("PLAYER_ID")
    profiles = grouped.agg(PLAYER_NAME=("PLAYER_NAME", "first"), POSITION=("POSITION", "first"),
                           MIN=("MIN", "mean"))
    totals = grouped[CATEGORIES + ["MIN"]].sum()
    for cat in CATEGORIES:
        profiles[f"rate_{cat}"] = totals[cat] / totals["MIN"]
    profiles.index = profiles["PLAYER_NAME"].map(normalize_name)
    return profiles, team_per_game


def injury_adjustments(game_logs, team, out_names):
    """{normalized player name: {stat: multiplier}} for one NBA team's healthy players.

    Empty when none of out_names is a rotation player of that team.
    """
    profiles, team_per_game = team_profiles(game_logs, team)
    if profiles is None:
        return {}

    out_keys = {normalize_name(name) for name in out_names}
    is_out = profiles.index.isin(out_keys)
    missing = profiles[is_out & (profiles["MIN"] >= ROTATION_MIN)]
    remaining = profiles[~is_out]
    rotation = remaining[remaining["MIN"] >= ROTATION_MIN]
    if missing.empty or rotation.empty:
        return {}

    # 1. Minutes
    new_min = remaining["MIN"].copy()
    for _, out in missing.iterrows():
        weights = rotation["POSITION"].map(lambda pos: position_similarity(out["POSITION"], pos)) * rotation["MIN"]
        new_min[rotation.index] += out["MIN"] * weights / weights.sum()
    new_min = np.maximum(remaining["MIN"], new_min.clip(upper=MAX_MINUTES))

    # 2. Volume: refill part of the gap between the team's usual output and what
    # the remaining players produce at their normal rates in their new minutes
    boosts = {}
    for cat in CATEGORIES:
        expected = (remaining[f"rate_{cat}"] * new_min).sum()
        gap = max(team_per_game[cat] - expected, 0)
        boosts[cat] = 1 + REDISTRIBUTION * gap / expected if expected > 0 else 1.0

    # 3. Efficiency
    fg_efficiency = 1 - USAGE_EFFICIENCY_COST * (boosts["FGA"] - 1)

    # 4. Only adjust the part of each player's averages that came WITH the missing
    # players; games they already played without them are already "boosted"
    with_share = _with_share(game_logs, team, missing, remaining.index)

    adjustments = {}
    for key, player in remaining.iterrows():
        minutes_mult = new_min[key] / player["MIN"]
        mult = {cat: minutes_mult * boosts[cat] for cat in CATEGORIES}
        mult["FGM"] *= fg_efficiency
        mult["MIN"] = minutes_mult
        adjustments[key] = {stat: 1 + (value - 1) * with_share[key] for stat, value in mult.items()}
    return adjustments


def _with_share(game_logs, team, missing, player_keys):
    """Per player: share of his games in which the missing players were really there
    (at least PRESENT_SHARE of their usual minutes), weighted by missing players' minutes."""
    logs = game_logs[(game_logs["TEAM_ABBREVIATION"] == team) & (game_logs["MIN"] > 0)]
    keys = logs["PLAYER_NAME"].map(normalize_name)
    games_by_player = logs.groupby(keys)["GAME_ID"].apply(set)

    share = {}
    for key in player_keys:
        games = games_by_player.get(key, set())
        weighted = 0.0
        for out_key, out in missing.iterrows():
            out_games = logs[(keys == out_key) & (logs["MIN"] >= PRESENT_SHARE * out["MIN"])]["GAME_ID"]
            weighted += out["MIN"] * (len(games & set(out_games)) / len(games) if games else 1.0)
        share[key] = weighted / missing["MIN"].sum()
    return share


def out_players_by_team(players, espn_to_nba_team, status="OUT"):
    """{NBA team: [names]} for ESPN players whose injuryStatus is `status` (OUT by default)."""
    out = {}
    for player in players:
        if getattr(player, "injuryStatus", None) == status:
            out.setdefault(espn_to_nba_team(player.proTeam), []).append(player.name)
    return out
