# ESPN Fantasy Analysis — Claude Handoff

## Project summary
This repo is a Streamlit app for ESPN Fantasy Basketball analysis. It lets a user:

- enter a league ID
- select their team and opponent
- compare matchup stats for a chosen date
- analyze 9-cat and 9-cat + 3% scoring formats
- view team radar comparison and league heatmap standings

The app is built around ESPN fantasy data and is intended for entertainment/decision support, not official analysis.

## Important files
- `streamlit_competition_selection.py` — main app/landing page and weekly analysis flow
- `team_radar_streamlit.py` — team radar chart page
- `heatmap_standings.py` — heatmap standings page
- `weekly_analysis.py` — ESPN API access, stat aggregation, category logic, matchup calculations
- `config.py` — season config with environment override via `ESPN_FANTASY_SEASON`
- `readme.md` — project overview and setup notes
- `requirements.txt` — Python dependencies

## Current app behavior
The main app in `streamlit_competition_selection.py` does the following:

1. asks for a league ID
2. validates the ID and loads teams in that league
3. lets the user select their team and opponent
4. optionally gates private teams behind a secret key from `st.secrets`
5. asks for league stat format (`9-Cat` or `9-Cat + 3%`)
6. lets the user choose a matchup date
7. loads each team’s matchup stats and displays comparison tables

There is also a sidebar menu with three pages:
- Weekly Analysis
- Team Radar Chart
- Heatmap Standing Analysis

## Run the app
Use the virtual environment already present in the repo:

```bash
cd /Users/atagunduzalp/Desktop/github_folders/espn-fantasy-analysis
source nba-env/bin/activate
streamlit run streamlit_competition_selection.py
```

If dependencies need reinstall:

```bash
source nba-env/bin/activate
pip install -r requirements.txt
```

## Season config
`config.py` sets the default season year to 2027 and supports a runtime override:

```bash
ESPN_FANTASY_SEASON=2028 streamlit run streamlit_competition_selection.py
```

## Secret handling
The app checks for:
- `OWNER_TEAMS`
- `OWNER_PASS`

These are read from Streamlit secrets in the local environment. If a selected team is in `OWNER_TEAMS`, the user is prompted for the owner password before access is allowed.

## Known repo details
- The README references `streamlit_main.py`, but the actual entry point in this workspace is `streamlit_competition_selection.py`.
- The project depends on `espn-api`, `streamlit`, `pandas`, `matplotlib`, and related analytics packages.
- Default season logic is centralized in `config.py` and used in `weekly_analysis.py`.

## Why this project matters
This app is a custom ESPN fantasy basketball toolkit focused on weekly matchup analysis, comparing production and category trends, and generating quick decision-support views for a league matchup.

## Suggested next tasks for Claude
- check if the weekly analysis flow is stable for all ESPN weeks/dates
- fix any issue with stat keys or date windows in `weekly_analysis.py`
- improve the table styling and percentage calculations
- make the app more robust with better error handling and loading states
- add tests for league/team parsing and stat aggregation logic

## Local workspace path
`/Users/atagunduzalp/Desktop/github_folders/espn-fantasy-analysis`

---

## Session notes — 2026-10-25

### Done (commit `4305923`, merged to `main` and pushed)
- `config.py`: `get_season()` (default 2027, `ESPN_FANTASY_SEASON` override); hardcoded `year=2026` removed everywhere.
- `get_player_snapshot()` (`waiver_analysis.py`) now uses **only** `{season}_last_15` → `avg`. No fallback to projected/total/last_30/other seasons (the old fallback could treat season totals as averages). Players without last_15 avg are skipped in waivers and count as 0 in weekly analysis.
- `recommend_players(league, close_categories, pool_size=50)` returns the full ranked list; the UI paginates (starts at 20, "Load More Players" +10). Pool size 50 is intentional (200 was too many).
- Private-team gate no longer crashes without `st.secrets`. Note: if `OWNER_PASS` is missing the gate is skipped (fail-open).
- Tests: `tests/test_merge_regression.py` (run with `.venv/bin/python -m pytest tests -q`).

### Roadmap
1. **Now:** add new algorithms/features to the Streamlit app; the user tests them by actually using the app.
2. **Later:** turn it into a phone app and monetize. Planned path: pull analysis logic out of Streamlit into pure functions → FastAPI backend → web/PWA → native mobile only if needed. Open concerns: `espn_api` is unofficial, private leagues need `espn_s2`/`SWID`, real auth instead of `OWNER_PASS`.
- Rule for new code: keep calculations in pure Python (no `st.*`), UI separate.

### Next feature: per-game stat projections (agreed direction, not started)
**Goal:** for each player's next game(s), predict 9-cat stats (PTS, REB, AST, STL, BLK, TO, 3PM, FGM/FGA, FTM/FTA; FG%/FT% derived from makes/attempts). Use it to make weekly category analysis easier.

**Model (v1):**
```
game_projection = blend(last_7.avg, last_15.avg, total.avg) × opponent_factor
```
- Use ESPN's own `{season}_last_7 / _last_15 / _total` `avg` blocks (do NOT compute L7/L15 ourselves). `MIN` is available too (per-minute × expected minutes is an option).
- Opponent factor = what the opponent allows to that position in that category ÷ league average (Defense vs Position). Example: a team allowing 12% more REB to centers → 1.12 for centers.
- Data for opponent factor: `nba_api` (league game logs, one call, cache daily). `espn_api` gives schedule/opponent, injuryStatus and game logs but not DvP or pace.

**Plan:**
1. `projections.py` (pure Python) — single-game projection.
2. Opponent/DvP table from `nba_api`, cached daily.
3. Weekly analysis: replace `last_15 avg × match_count` with the sum of per-game projections; add a "tonight's players" table (player, opponent, projected stats).
4. Backtest vs past weeks: is it better than plain `last_15 × games`?
- v2 later: pace, injuries/usage redistribution (teammates out), rest/home-away.

**Open questions for the user (unanswered):**
1. OK to add `nba_api`? Risk: stats.nba.com sometimes blocks cloud IPs (e.g. Streamlit Cloud); fine locally, may need a daily cached data file for deploy.
2. Start v1 on a new branch with a quick spike checking that `nba_api` gives the opponent data we need?
