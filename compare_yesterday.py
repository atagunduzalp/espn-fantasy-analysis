"""Compare last night's saved predictions with actual NBA box scores.

Reads data/predictions/<date>_<team>.csv (written by predict_tonight.py) and
saves the comparison to data/comparisons/<date>_<team>.csv.

Usage: python compare_yesterday.py "Team Name" [YYYY-MM-DD]
"""
import datetime
import os
import re
import sys
import unicodedata

import pandas as pd

from opponent_factors import NBA_TO_ESPN, US_EASTERN, load_game_logs, nba_day
from predict_tonight import DATA_DIR, prediction_path
from projections import team_totals

COMPARISONS_DIR = os.path.join(DATA_DIR, "comparisons")

STATS = ["MIN", "PTS", "REB", "AST", "STL", "BLK", "TO", "3PM", "3PA", "FGM", "FGA", "FTM", "FTA"]
SHOW = ["MIN", "PTS", "REB", "AST", "STL", "BLK", "TO", "3PM"]


def normalize_name(name):
    """'Nikola Jokić' / 'Nikola Jokic' -> 'nikola jokic'; drops punctuation and Jr./II-style suffixes."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    words = re.sub(r"[^a-z ]", "", ascii_name.lower()).split()
    return " ".join(w for w in words if w not in {"jr", "sr", "ii", "iii", "iv"})


def compare(predictions, game_logs, date):
    """One row per predicted player with <STAT>_PRED and <STAT>_ACT columns.

    PLAYED is False when the player has no box score that day (DNP / OUT).
    """
    actual = game_logs[game_logs["GAME_DATE"] == str(date)].rename(columns=NBA_TO_ESPN)
    actual = actual.assign(KEY=actual["PLAYER_NAME"].map(normalize_name))

    pred = predictions.assign(KEY=predictions["PLAYER"].map(normalize_name))
    keep = ["PLAYER", "STATUS", "OPPONENT", "KEY"] + [s for s in STATS if s in pred]
    merged = pred[keep].merge(actual[["KEY"] + STATS], on="KEY", how="left", suffixes=("_PRED", "_ACT"))

    # Stats missing from the prediction file only exist on the actual side; name them explicitly
    for stat in STATS:
        if stat in merged:
            merged = merged.rename(columns={stat: f"{stat}_ACT"})
        if f"{stat}_PRED" not in merged:
            merged[f"{stat}_PRED"] = float("nan")

    merged["PLAYED"] = merged["MIN_ACT"].notna()
    return merged.drop(columns="KEY")


def _cell(pred, act):
    left = "-" if pd.isna(pred) else f"{pred:.1f}"
    right = "-" if pd.isna(act) else f"{act:g}"
    return f"{left}/{right}"


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    team_name = sys.argv[1]
    if len(sys.argv) > 2:
        date = datetime.date.fromisoformat(sys.argv[2])
    else:
        date = nba_day(datetime.datetime.now(US_EASTERN)) - datetime.timedelta(days=1)

    path = prediction_path(date, team_name)
    if not os.path.exists(path):
        sys.exit(f"No saved predictions at {os.path.relpath(path)}")
    predictions = pd.read_csv(path)

    logs, _ = load_game_logs()
    if str(date) > logs["GAME_DATE"].max():
        sys.exit(f"NBA data only goes through {logs['GAME_DATE'].max()}; results for {date} are not in yet.")

    result = compare(predictions, logs, date)

    print(f"{team_name}: predicted / actual for {date}\n")
    table = pd.DataFrame({"PLAYER": result["PLAYER"], "OPP": result["OPPONENT"]})
    for stat in SHOW:
        table[stat] = [_cell(p, a) for p, a in zip(result[f"{stat}_PRED"], result[f"{stat}_ACT"])]
    table["NOTE"] = ["" if played else f"did not play ({status})"
                     for played, status in zip(result["PLAYED"], result["STATUS"])]
    print(table.to_string(index=False))

    pred_totals = team_totals(predictions)
    played = result[result["PLAYED"]]
    actual_stats = played[[f"{stat}_ACT" for stat in STATS]].set_axis(STATS, axis=1)
    act_totals = team_totals(actual_stats)
    print("\nTeam totals (predicted excludes OUT players):")
    totals = pd.DataFrame({"PREDICTED": pd.Series(pred_totals), "ACTUAL": pd.Series(act_totals)})
    order = [s for s in ["PTS", "REB", "AST", "STL", "BLK", "TO", "3PM", "%FG", "%FT"] if s in totals.index]
    print(totals.loc[order].round(2).to_string())

    errors = {stat: (played[f"{stat}_PRED"] - played[f"{stat}_ACT"]).abs().mean() for stat in SHOW}
    print("\nAverage miss per player who played:")
    print(pd.Series(errors).dropna().round(2).to_string())

    os.makedirs(COMPARISONS_DIR, exist_ok=True)
    out = os.path.join(COMPARISONS_DIR, os.path.basename(path))
    result.to_csv(out, index=False)
    print(f"\nSaved to {os.path.relpath(out)}")


if __name__ == "__main__":
    main()
