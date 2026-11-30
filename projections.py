"""Per-game 9-cat projections: ESPN recent-form blend x opponent factor.

    recent     = blend(last_7, last_15, total averages)
    baseline   = (GP x recent + K x ESPN preseason projection) / (GP + K)
    projection = baseline x opponent factor

The preseason projection keeps early-season baselines from swinging on 2-3 games
and fades out as the player's games played (GP) grows.

Opponent factors come from opponent_factors.compute_projection_factors and are
keyed by NBA team abbreviation and coarse position (G/F/C).
"""
import datetime

import pandas as pd
import pytz

from config import get_season
from opponent_factors import CATEGORIES, get_factor
from teammate_injuries import MAX_MINUTES
from utils import normalize_name, percentage_calculation

# Minutes are projected from the baseline only; opponent factors apply to CATEGORIES
BASELINE_STATS = ["MIN"] + CATEGORIES

BLEND_WEIGHTS = {"last_7": 0.4, "last_15": 0.4, "total": 0.2}
# Games at which the preseason projection and actual form weigh the same
PROJECTION_PRIOR_GAMES = 5

# ESPN uses different abbreviations than NBA stats for these two teams
ESPN_TO_NBA_TEAM = {"PHL": "PHI", "PHO": "PHX"}

POSITION_GROUP = {"PG": "G", "SG": "G", "G": "G", "SF": "F", "PF": "F", "F": "F", "C": "C"}

US_EASTERN = pytz.timezone("America/New_York")


def nba_team(espn_abbr):
    return ESPN_TO_NBA_TEAM.get(espn_abbr, espn_abbr)


def position_group(espn_position):
    """'PG' -> 'G', 'PF/C' -> 'F', unknown -> 'F'."""
    return POSITION_GROUP.get(str(espn_position).split("/")[0], "F")


def _window_avg(stats_map, season, window):
    avg = (stats_map.get(f"{season}_{window}") or {}).get("avg")
    return avg if isinstance(avg, dict) and avg else None


def recent_form(player, season=None):
    """Weighted average of the player's ESPN last_7 / last_15 / total per-game averages.

    Missing windows are dropped and the remaining weights renormalized.
    Returns {} when none of the windows has averages.
    """
    season = season or get_season()
    stats_map = getattr(player, "stats", None) or {}

    windows = [(avg, weight) for window, weight in BLEND_WEIGHTS.items()
               if (avg := _window_avg(stats_map, season, window))]
    if not windows:
        return {}

    total_weight = sum(weight for _, weight in windows)
    return {
        stat: sum(avg.get(stat, 0) * weight for avg, weight in windows) / total_weight
        for stat in BASELINE_STATS
    }


def blended_baseline(player, season=None, prior_games=PROJECTION_PRIOR_GAMES):
    """Recent form pulled toward ESPN's preseason projection by games played.

    baseline = (GP x recent + prior_games x projected) / (GP + prior_games)
    Uses recent form alone when there is no projection, and the projection alone
    when the player has no games yet. Returns {} when neither exists.
    """
    season = season or get_season()
    stats_map = getattr(player, "stats", None) or {}

    recent = recent_form(player, season)
    projected = _window_avg(stats_map, season, "projected")
    if not projected:
        return recent
    if not recent:
        return {stat: projected.get(stat, 0) for stat in BASELINE_STATS}

    season_avg = _window_avg(stats_map, season, "total") or _window_avg(stats_map, season, "last_15") or {}
    games = season_avg.get("GP", 0)
    return {
        stat: (games * recent[stat] + prior_games * projected.get(stat, 0)) / (games + prior_games)
        for stat in BASELINE_STATS
    }


def project_game(baseline, position, opponent, factors):
    """Apply opponent factors to a baseline for one game. Adds MIN and %FG / %FT / %3PM."""
    projection = {"MIN": baseline.get("MIN", 0)}
    projection.update({cat: baseline.get(cat, 0) * get_factor(factors, opponent, position, cat)
                       for cat in CATEGORIES})
    percentage_calculation(projection)
    return projection


def game_date_us(game_datetime):
    """ESPN gives naive local-time datetimes; convert to the US Eastern calendar date."""
    if isinstance(game_datetime, datetime.datetime):
        return game_datetime.astimezone(US_EASTERN).date()
    return game_datetime


def apply_adjustment(projection, multipliers):
    """Multiply projected stats (e.g. teammate-injury multipliers) and refresh percentages.

    Projected minutes are capped at MAX_MINUTES, scaling counting stats down with them.
    """
    adjusted = {stat: value * multipliers.get(stat, 1.0) for stat, value in projection.items()}
    if adjusted.get("MIN", 0) > MAX_MINUTES:
        scale = MAX_MINUTES / adjusted["MIN"]
        adjusted = {stat: value * scale for stat, value in adjusted.items()}
    percentage_calculation(adjusted)
    return adjusted


def project_player_games(player, factors, start_date, end_date, season=None, adjustments=None):
    """Projections for each of the player's games with start_date <= US date <= end_date.

    adjustments: optional {normalized name: {stat: multiplier}} (teammate injuries).
    Returns a list of dicts: DATE, OPPONENT, one key per projected stat, plus
    BASE_<CAT> (baseline before opponent/injury) and OPPF_<CAT> (opponent factor).
    Empty when the player has no ESPN averages.
    """
    baseline = blended_baseline(player, season)
    if not baseline:
        return []

    position = position_group(getattr(player, "position", ""))
    multipliers = (adjustments or {}).get(normalize_name(getattr(player, "name", "")), {})
    games = []
    for game in (getattr(player, "schedule", None) or {}).values():
        date = game_date_us(game["date"])
        if not start_date <= date <= end_date:
            continue
        opponent = nba_team(game["team"])
        projection = project_game(baseline, position, opponent, factors)
        games.append({"DATE": date, "OPPONENT": opponent, **apply_adjustment(projection, multipliers),
                      **{f"BASE_{cat}": baseline.get(cat, 0) for cat in CATEGORIES},
                      **{f"OPPF_{cat}": get_factor(factors, opponent, position, cat) for cat in CATEGORIES}})

    return sorted(games, key=lambda g: g["DATE"])


def project_roster(roster, factors, start_date, end_date, season=None, adjustments=None):
    """One row per (player, game) for a roster: PLAYER, POS, STATUS, DATE, OPPONENT, stats."""
    rows = []
    for player in roster:
        for game in project_player_games(player, factors, start_date, end_date, season, adjustments):
            rows.append({"PLAYER": player.name, "POS": position_group(player.position),
                         "STATUS": player.injuryStatus, **game})
    return pd.DataFrame(rows)


def team_totals(rows):
    """Sum counting stats over rows (players marked OUT excluded) and derive percentages."""
    active = rows[rows["STATUS"] != "OUT"] if "STATUS" in rows else rows
    totals = {cat: active[cat].sum() for cat in CATEGORIES if cat in active}
    percentage_calculation(totals)
    return totals
