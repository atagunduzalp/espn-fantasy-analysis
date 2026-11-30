"""Opponent (Defense vs Position) factors built from this season's NBA game logs.

A factor of 1.12 for (BOS, C, REB) means centers grab ~12% more rebounds against
BOS than against an average team. Factors are shrunk toward 1.0 while the
opponent has only played a few games, so early-season noise stays small.
"""
import datetime
import os

import pandas as pd
import pytz

from config import get_season

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "cache")

# NBA game log column -> ESPN stat name used elsewhere in the app
NBA_TO_ESPN = {
    "PTS": "PTS", "REB": "REB", "AST": "AST", "STL": "STL", "BLK": "BLK",
    "TOV": "TO", "FG3M": "3PM", "FG3A": "3PA",
    "FGM": "FGM", "FGA": "FGA", "FTM": "FTM", "FTA": "FTA",
}
CATEGORIES = list(NBA_TO_ESPN.values())
POSITIONS = ["G", "F", "C"]

# NBA stats positions as a mix of G/F/C. Hybrids lean to the bigger position:
# G-F / F-G are mostly forwards, F-C / C-F mostly centers.
POSITION_MIX = {
    "G": {"G": 1.0},
    "G-F": {"F": 2 / 3, "G": 1 / 3}, "F-G": {"F": 2 / 3, "G": 1 / 3},
    "F": {"F": 1.0},
    "F-C": {"C": 2 / 3, "F": 1 / 3}, "C-F": {"C": 2 / 3, "F": 1 / 3},
    "C": {"C": 1.0},
}


def primary_position(nba_position):
    """'F-C' -> 'C', 'G-F' -> 'F', 'G' -> 'G'; '' when unknown."""
    mix = POSITION_MIX.get(nba_position)
    return max(mix, key=mix.get) if mix else ""

# Number of opponent games at which a raw factor counts half. Higher = more cautious.
SHRINK_GAMES = 10
# Low-count stats are noisier, so they are shrunk harder in projections.
RARE_CATEGORIES = ["BLK", "STL", "TO", "FTM", "FTA"]
RARE_SHRINK_GAMES = 20


def nba_season_string(espn_season=None):
    """ESPN season 2027 -> NBA stats season '2026-27'."""
    year = espn_season or get_season()
    return f"{year - 1}-{str(year)[-2:]}"


US_EASTERN = pytz.timezone("America/New_York")
# A new "NBA day" starts at this US Eastern hour (09:00 Istanbul), after the previous
# night's games are final; late West Coast games usually end by ~01:30 ET.
NBA_DAY_START_HOUR = 2


def nba_day(moment):
    """The NBA day a timezone-aware moment belongs to (US Eastern, rolling over at 02:00)."""
    return (moment.astimezone(US_EASTERN) - datetime.timedelta(hours=NBA_DAY_START_HOUR)).date()


def _cache_path(season):
    return os.path.join(CACHE_DIR, f"nba_game_logs_{season}.parquet")


def _cached_at(path):
    return datetime.datetime.fromtimestamp(os.path.getmtime(path), tz=US_EASTERN)


def _fetch_game_logs(season):
    """Download this season's player game logs with the NBA POSITION column (e.g. 'F-C')."""
    from nba_api.stats.endpoints import leaguegamelog, playerindex

    logs = leaguegamelog.LeagueGameLog(
        season=season, player_or_team_abbreviation="P", timeout=60
    ).get_data_frames()[0]
    players = playerindex.PlayerIndex(season=season, timeout=60).get_data_frames()[0]

    positions = players[["PERSON_ID", "POSITION"]].rename(columns={"PERSON_ID": "PLAYER_ID"})
    return logs.merge(positions, on="PLAYER_ID", how="left")


def _with_primary_position(logs):
    """Add POS (G/F/C) from POSITION; computed on load so cached files follow the current rule."""
    return logs.assign(POS=logs["POSITION"].fillna("").map(primary_position))


def load_game_logs(season=None):
    """Return (game_logs, fetched_at) where fetched_at is a US Eastern datetime.

    Refetches the full season at most once per NBA day (see nba_day), so last
    night's games are picked up the next morning regardless of the local timezone.
    If NBA stats is unreachable, falls back to the last cached file.
    """
    season = season or nba_season_string()
    path = _cache_path(season)
    now = datetime.datetime.now(US_EASTERN)

    if os.path.exists(path) and nba_day(_cached_at(path)) == nba_day(now):
        return _with_primary_position(pd.read_parquet(path)), _cached_at(path)

    try:
        logs = _fetch_game_logs(season)
    except Exception:
        if os.path.exists(path):
            return _with_primary_position(pd.read_parquet(path)), _cached_at(path)
        raise

    os.makedirs(CACHE_DIR, exist_ok=True)
    logs.to_parquet(path, index=False)
    return _with_primary_position(logs), now


def try_load_game_logs(season=None):
    """load_game_logs, or (None, None) when NBA stats is unreachable and nothing is cached
    (e.g. on a cloud host that stats.nba.com blocks)."""
    try:
        return load_game_logs(season)
    except Exception:
        return None, None


def parse_opponent(matchup):
    """'DET vs. BOS' or 'DET @ BOS' -> 'BOS'."""
    return matchup.split()[-1]


def _prepare(game_logs):
    logs = game_logs[game_logs["POS"].isin(POSITIONS)].copy()
    logs["OPPONENT"] = logs["MATCHUP"].map(parse_opponent)
    return logs.rename(columns=NBA_TO_ESPN)


def _shrink(raw, games, shrink_games):
    """Pull raw factors toward 1.0 based on how many games back them up."""
    weight = games / (games + shrink_games)
    factors = 1 + raw.sub(1).mul(weight, axis=0)
    factors["GAMES"] = games
    return factors


def compute_opponent_factors(game_logs, shrink_games=SHRINK_GAMES):
    """Raw method: what the opponent allowed per game vs the league average.

    Returns a DataFrame indexed by (OPPONENT, POS) with one factor column per
    category plus GAMES (how many games the opponent has played).
    """
    logs = _prepare(game_logs)

    # What each opponent allowed to each position in each game
    allowed = logs.groupby(["GAME_ID", "OPPONENT", "POS"])[CATEGORIES].sum().reset_index()

    league_avg = allowed.groupby("POS")[CATEGORIES].mean()
    opp_avg = allowed.groupby(["OPPONENT", "POS"])[CATEGORIES].mean()
    games = allowed.groupby(["OPPONENT", "POS"])["GAME_ID"].nunique()

    raw = opp_avg.div(league_avg, level="POS").fillna(1.0)
    return _shrink(raw, games, shrink_games)


def compute_adjusted_opponent_factors(game_logs, shrink_games=SHRINK_GAMES):
    """Adjusted method: what players did vs the opponent compared to their own norm.

    Each player's expected line in a game = their per-minute rate in their OTHER
    games x minutes played in this game. Factor = sum(actual) / sum(expected) per
    (OPPONENT, POS). This accounts for who the opponent faced and for minutes.
    Same output shape as compute_opponent_factors.
    """
    logs = _prepare(game_logs)
    logs = logs[logs["MIN"] > 0]

    totals = logs.groupby("PLAYER_ID")[CATEGORIES + ["MIN"]].transform("sum")
    other_min = totals["MIN"] - logs["MIN"]
    has_norm = other_min > 0
    logs, totals, other_min = logs[has_norm], totals[has_norm], other_min[has_norm]

    other_rate = (totals[CATEGORIES] - logs[CATEGORIES]).div(other_min, axis=0)
    expected = other_rate.mul(logs["MIN"], axis=0)
    expected[["OPPONENT", "POS"]] = logs[["OPPONENT", "POS"]]

    actual_sum = logs.groupby(["OPPONENT", "POS"])[CATEGORIES].sum()
    expected_sum = expected.groupby(["OPPONENT", "POS"])[CATEGORIES].sum()
    games = logs.groupby(["OPPONENT", "POS"])["GAME_ID"].nunique()

    raw = (actual_sum / expected_sum).replace([float("inf"), float("-inf")], float("nan")).fillna(1.0)
    return _shrink(raw, games, shrink_games)


def compute_projection_factors(game_logs):
    """Factors used by projections: adjusted method, rare stats shrunk harder."""
    factors = compute_adjusted_opponent_factors(game_logs, SHRINK_GAMES)
    rare = compute_adjusted_opponent_factors(game_logs, RARE_SHRINK_GAMES)
    factors[RARE_CATEGORIES] = rare[RARE_CATEGORIES]
    return factors


def get_factor(factors, opponent, position, category):
    """Factor for one opponent/position/category; 1.0 when unknown."""
    try:
        return float(factors.loc[(opponent, position), category])
    except KeyError:
        return 1.0


if __name__ == "__main__":
    # Usage: python opponent_factors.py [POS] [CATEGORY]   e.g. python opponent_factors.py C REB
    import sys

    pos = sys.argv[1].upper() if len(sys.argv) > 1 else "C"
    cat = sys.argv[2].upper() if len(sys.argv) > 2 else "REB"

    logs, as_of = load_game_logs()
    raw = compute_opponent_factors(logs).xs(pos, level="POS")
    adjusted = compute_adjusted_opponent_factors(logs).xs(pos, level="POS")

    adj = adjusted[cat].reindex(raw.index).fillna(1.0)
    table = pd.DataFrame({
        "RAW": raw[cat],
        "ADJUSTED": adj,
        "DIFF": adj - raw[cat],
        "GAMES": raw["GAMES"],
    }).sort_values("ADJUSTED", ascending=False)

    print(f"{cat} factors for {pos}: raw vs adjusted (data as of {as_of:%Y-%m-%d %H:%M} ET, "
          f"{logs['GAME_ID'].nunique()} games through {logs['GAME_DATE'].max()})\n")
    print(table.round(2).to_string())
    print(f"\nCorrelation raw vs adjusted: {table['RAW'].corr(table['ADJUSTED']):.2f}")
