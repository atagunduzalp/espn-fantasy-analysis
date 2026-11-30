from espn_api.basketball import League, Player, Team
import pandas as pd

pd.set_option('display.max_columns', None)
pd.set_option('display.max_rows', None)
import datetime
import streamlit as st
import pytz
from config import get_season
from waiver_analysis import (REFERENCE_MIN_MINUTES, category_reference, espn_category_reference,
                             get_player_snapshot, recommend_players, recommend_tonight)
from opponent_factors import US_EASTERN, nba_day, try_load_game_logs
from predict_tonight import data_header, tonight_context
from utils import percentage_calculation

nine_cat_stats = ['PTS', 'BLK', 'STL', 'AST', 'REB', 'TO', '3PM', 'FGM', 'FGA', 'FTM', 'FTA']
three_point_percentage_league = ['PTS', 'BLK', 'STL', 'AST', 'REB', 'TO', '3PM', '3PA', 'FGM', 'FGA', 'FTM', 'FTA']


def get_teams_in_league(league_id):
    """Team names in the league and this week's {team: opponent} matchups."""
    league = get_league_info(league_id)
    # Store league_id in session state for later use
    st.session_state['league_id'] = league_id
    team_list = []
    for team in league.teams:
        team_list.append(team.team_name)
    return team_list, current_opponents(league)


def is_within_week(date_dict, param_date):
    # eastern = pytz.timezone('America/New_York')
    local_tz = pytz.timezone('America/New_York')

    if isinstance(param_date, datetime.date) and not isinstance(param_date, datetime.datetime):
        param_date = datetime.datetime.combine(param_date, datetime.datetime.min.time())
    param_date = local_tz.localize(param_date)

    day_of_week = param_date.weekday()  # 0 = Pazartesi, 6 = Pazar

    # Haftanın başlangıç tarihi (Pazartesi)
    start_of_week = param_date - datetime.timedelta(days=day_of_week)
    start_of_week = start_of_week + datetime.timedelta(days=0, hours=7, minutes=59, seconds=59)

    # Haftanın bitiş tarihi (Pazar)
    end_of_week = start_of_week + datetime.timedelta(days=7, hours=7, minutes=59, seconds=59)

    today = datetime.datetime.now(local_tz)

    count = 0
    for date_elem in date_dict:
        match_date = date_dict[date_elem]['date']
        if isinstance(match_date, datetime.date) and not isinstance(match_date, datetime.datetime):
            match_date = datetime.datetime.combine(match_date, datetime.datetime.min.time())
        if match_date.tzinfo is None:
            match_date = local_tz.localize(match_date)
        # `match_date`'i Doğu saatine göre ayarla
        # match_date = eastern.localize(match_date)

        if today <= match_date <= end_of_week:
            count += 1

    return count


def shared_league_id_input():
    """League ID text box prefilled with the league entered on any page (session state).

    A new ID entered here becomes the shared league and clears the Weekly Analysis
    selections made for the old one. Returns the ID as int, or None if empty / invalid.
    """
    current = st.session_state.get("league_id", "")
    entered = st.text_input("League ID", value=str(current or ""), placeholder="ex: 123456789").strip()
    if not entered:
        return None
    try:
        league_id = int(entered)
    except ValueError:
        st.error("Lütfen geçerli bir sayı girin.")
        return None
    if league_id != current:
        st.session_state.league_id = league_id
        st.session_state.league_id_submitted = False
        st.session_state.teams_submitted = False
    return league_id


def current_opponents(league):
    """{team name: opponent team name} for this week's matchups (teams on a bye are left out)."""
    opponents = {}
    for matchup in league.scoreboard():
        home, away = matchup.home_team, matchup.away_team
        if hasattr(home, "team_name") and hasattr(away, "team_name"):
            opponents[home.team_name], opponents[away.team_name] = away.team_name, home.team_name
    return opponents


def default_index(options, value):
    """Index of value in options for a selectbox default, 0 when absent."""
    return options.index(value) if value in options else 0


# @st.cache_data(show_spinner=False)
def get_league_info(league_id):
    return League(league_id=league_id, year=get_season(), debug=False)


@st.cache_data(ttl=3600, show_spinner=False)
def get_nba_logs(nba_date):
    """(game logs, fetched_at), or (None, None) when NBA stats is unreachable; cached for an
    hour so a blocked host waits on the NBA request once, not on every rerun."""
    return try_load_game_logs()


@st.cache_data(ttl=3600, show_spinner=False)
def get_tonight_context(league_id, nba_date):
    """predict_tonight.tonight_context, cached per league and NBA day for an hour
    (it scans every roster)."""
    return tonight_context(get_league_info(league_id), nba_logs=get_nba_logs(nba_date))


@st.cache_data(ttl=3600, show_spinner=False)
def get_category_reference(league_id, nba_date):
    """(z-score reference, source label): from NBA rotation players, or from ESPN last-15
    averages of every roster plus top free agents when NBA stats is unreachable."""
    logs, _ = get_nba_logs(nba_date)
    if logs is not None:
        return category_reference(logs), f"NBA players averaging {REFERENCE_MIN_MINUTES}+ minutes"
    league = get_league_info(league_id)
    players = [p for team in league.teams for p in team.roster] + league.free_agents(size=100)
    return (espn_category_reference(players),
            f"ESPN last-15 averages of rostered players and top free agents ({REFERENCE_MIN_MINUTES}+ minutes; "
            "NBA data unavailable)")


def get_teams_stats(team_name, date, league, stats_type):
    all_players_stats_dict = {}
    category_stats = {}

    stat_selection, is_3_percentage = get_selected_stat(stats_type)
    current_stats = current_state(team_name, league, date, stat_selection)

    for team in league.teams:
        if team.team_name == team_name:
            category_stats = category_analysis(team, team_name)
            roster = team.roster
            stat_dict = {}
            for player in roster:
                if player.injuryStatus != 'OUT':
                    player_stats_dict = {}

                    match_count = is_within_week(player.schedule, date)
                    snapshot = get_player_snapshot(player)
                    if snapshot:
                        last_15_days_avg = {}
                        for key in stat_selection:
                            val = snapshot.get(key, 0)
                            if isinstance(val, (int, float)):
                                stat_dict[key] = val * match_count
                                last_15_days_avg[key] = val * match_count
                            else:
                                last_15_days_avg[key] = 0

                        percentage_calculation(last_15_days_avg)

                        last_15_days_avg['match_count'] = match_count
                        player_stats_dict['latest_snapshot'] = last_15_days_avg
                        all_players_stats_dict[player.name] = last_15_days_avg
    # print(all_players_stats_dict)
    all_players_stats_dict['current'] = current_stats
    df = pd.DataFrame(all_players_stats_dict)
    df['total'] = df.sum(axis=1)
    df.loc['%FG', "total"] = df['total']['FGM'] / df['total']['FGA']
    df.loc['%FT', "total"] = df['total']['FTM'] / df['total']['FTA']
    if is_3_percentage:
        df.loc['%3PM', "total"] = df['total']['3PM'] / df['total']['3PA']

    st.write(df)
    st.write("Team's category results" + str(category_stats))
    return df


def category_analysis(team, team_name):
    stat_dict = {}
    week_count = 0
    schedule = team.schedule
    for ones in schedule:
        if ones.winner == 'UNDECIDED':
            break
        else:
            week_count += 1
            if ones.away_team.team_name == team_name:
                team_cats = ones.away_team_cats
            elif ones.home_team.team_name == team_name:
                team_cats = ones.home_team_cats
            else:
                continue
            for stat_name in team_cats:
                stat = team_cats[stat_name]
                if stat['result'] == 'WIN':
                    if stat_name in stat_dict.keys():
                        stat_dict[stat_name] = 1 + stat_dict[stat_name]
                    else:
                        stat_dict[stat_name] = 1
    stat_dict['week_count'] = week_count
    return stat_dict


def get_selected_stat(league_stat):
    if league_stat == '9-Cat':
        return nine_cat_stats, False
    elif league_stat == '9-Cat + 3%':
        return three_point_percentage_league, True





def current_state(team_name, league, date, stat_selection):
    current_team_stats = {}

    if is_date_in_current_week(date):
        box_score = league.box_scores()
        for game in box_score:
            if game.home_team.team_name == team_name:
                team_stats = game.home_stats
            elif game.away_team.team_name == team_name:
                team_stats = game.away_stats
            else:
                continue

            if len(team_stats) > 0:
                for key in stat_selection:
                    if key == '3PTM':
                        key = '3PM'
                    current_team_stats[key] = team_stats.get(key)['value']
                percentage_calculation(current_team_stats)
            return current_team_stats
    return current_team_stats


def is_date_in_current_week(date_to_check):
    import datetime
    today = datetime.datetime.today()

    if isinstance(date_to_check, datetime.date) and not isinstance(date_to_check, datetime.datetime):
        date_to_check = datetime.datetime.combine(date_to_check, datetime.datetime.min.time())

    start_of_week = today - datetime.timedelta(days=today.weekday())  # Pazartesi 00:00
    start_of_week = start_of_week.replace(hour=0, minute=0, second=0, microsecond=0)

    end_of_week = start_of_week + datetime.timedelta(days=6, hours=23, minutes=59, seconds=59)

    return start_of_week <= date_to_check <= end_of_week


def color_table(df_1, df_2):
    cats = ['%FG', '%FT','%3PM', '3PM', 'REB', 'AST', 'STL', 'BLK', 'TO', 'PTS']

    # İki df’de de bulunan kategorileri al
    valid_cats = sorted(set(df_1.index).intersection(set(df_2.index)).intersection(set(cats)))

    # Yalnızca ortak kategorileri sırayla reindex et
    df_1 = df_1.reindex(valid_cats)
    df_2 = df_2.reindex(valid_cats)

    team = st.session_state.get('team_name')
    opp = st.session_state.get('opponent_team_name')

    # Eğer isimler aynıysa, rakip ismine küçük ek yap
    if team == opp:
        opp_display = f"{opp} (opp)"
    else:
        opp_display = opp

    comparison = pd.DataFrame({
        "Category": valid_cats,
        team: df_1['total'].values,
        opp_display: df_2['total'].values
    })

    styled = comparison.style.apply(
        highlight_rows,
        axis=1,
        subset=[team, opp_display],
        cats=comparison["Category"].tolist()
    )

    st.dataframe(styled, use_container_width=True)

    # ---- SMART WAIVER RECOMMENDATIONS ----
    close_cats = get_close_categories(comparison, team, opp_display)
    
    if close_cats:
        st.info(f"🔥 **Close Categories Detected:** {', '.join(close_cats)}")
        
        # Initialize session state for showing recommendations
        if 'show_waiver_recs' not in st.session_state:
            st.session_state.show_waiver_recs = False
            
        if st.button("Get Waiver Recommendations for These Categories"):
            st.session_state.show_waiver_recs = True
            
        if st.session_state.show_waiver_recs:
            mode = st.radio("Pickups for:", ["This week", "Tonight"], horizontal=True, key="waiver_mode")
            primary = st.multiselect("Primary categories (the others count half):", close_cats,
                                     default=close_cats, key="waiver_primary")
            with st.spinner("Scouting Free Agents..."):
                # We need the league object. It's not passed here directly,
                # but we can get it from session state or re-fetch if needed.
                # Assuming 'league' is available or we can pass it.
                # Looking at the code, 'league' is passed to 'get_teams_stats' but not 'color_table'.
                # We might need to store league in st.session_state or pass it down.

                if 'league_id' in st.session_state:
                    league = get_league_info(st.session_state['league_id'])

                    # Fetch recommendations (full sorted list; paginated below)
                    today_nba = nba_day(datetime.datetime.now(US_EASTERN))
                    reference, reference_source = get_category_reference(st.session_state['league_id'], today_nba)
                    if mode == "Tonight":
                        ctx = get_tonight_context(st.session_state['league_id'], today_nba)
                        recs = recommend_tonight(league, close_cats, ctx, reference, primary=primary)
                        if ctx["logs"] is None:
                            st.warning("NBA stats is unreachable, so this list uses ESPN averages only: "
                                       "no opponent or teammate-injury effects and no median / range.")
                        st.caption(f"Free agents with a game on {ctx['tonight']} ({data_header(ctx)}). "
                                   "Category = tonight's projection (opponent + OUT teammates); "
                                   "med / range = median and middle half of his games this season. "
                                   "Score = sum of category z-scores on the average of projection and median. "
                                   "Unsure teammates (DAY_TO_DAY) are not in the projection.")
                    else:
                        recs = recommend_players(league, close_cats, reference, primary=primary)
                    st.caption(f"Score = sum of z-scores vs {reference_source}: "
                               "standing out in a scarce category (e.g. BLK) counts more. "
                               "FG% / FT% are weighted by attempts; non-primary categories count half.")

                    if not recs.empty:
                        # Initialize pagination state
                        if 'waiver_limit' not in st.session_state:
                            st.session_state.waiver_limit = 20
                            
                        # Display sliced dataframe
                        st.success("Top Recommended Pickups:")
                        st.dataframe(recs.head(st.session_state.waiver_limit), use_container_width=True)
                        
                        # Load More Button
                        if len(recs) > st.session_state.waiver_limit:
                            if st.button("Load More Players"):
                                st.session_state.waiver_limit += 10
                                st.rerun()
                    elif mode == "Tonight":
                        st.warning("No free agents with a game tonight.")
                    else:
                        st.warning("No free agents with last-15-day stats found.")
                else:
                    st.error("League ID not found in session.")
    else:
        st.write("No close categories detected this week.")

def get_close_categories(df, team_col, opp_col):
    """
    Identifies categories where the matchup is close.
    df: The comparison DataFrame used in color_table
    """
    close_cats = []
    
    for index, row in df.iterrows():
        cat = row['Category']
        your_val = row[team_col]
        opp_val = row[opp_col]
        
        # Logic copied from highlight_rows for consistency
        if cat in ["%FG", "%FT",'%3PM']:
            diff = abs(your_val - opp_val)
            threshold = 0.03
            is_close = diff < threshold
        else:
            if opp_val == 0:
                diff_ratio = 1
            else:
                diff_ratio = abs(your_val - opp_val) / max(your_val, opp_val)
            threshold = 0.12
            is_close = diff_ratio < threshold
            
        if is_close:
            close_cats.append(cat)
            
    return close_cats


def highlight_rows(row, cats):
    cat = cats[row.name]
    higher_is_better = cat not in ["TO"]
    your_val = row[st.session_state.get('team_name')]
    opp_val = row[st.session_state.get('opponent_team_name')]

    # renk paleti
    soft_green = "#17a331"
    soft_red = "#87161d"
    soft_orange = "#c4b316"
    soft_gray = "#8a8888"

    # eşitlik kontrolü
    if your_val == opp_val:
        return [f"background-color: {soft_gray}"] * 2

    # metrik bazlı fark hesaplama
    if cat in ["%FG", "%FT",'%3PM']:
        diff = abs(your_val - opp_val)  # örn. 0.51 - 0.47 = 0.04
        threshold = 0.03  # 3 yüzde puanı eşiği
        is_close = diff < threshold
    else:
        if opp_val == 0:
            diff_ratio = 1
        else:
            diff_ratio = abs(your_val - opp_val) / max(your_val, opp_val)
        threshold = 0.10  # diğer metriklerde %10 fark eşiği
        is_close = diff_ratio < threshold

    # turuncu: yakın fark
    if is_close:
        return [f"background-color: {soft_orange}"] * 2

    # normal yeşil / kırmızı renklendirme
    if higher_is_better:
        style_you = f"background-color: {soft_green}" if your_val > opp_val else f"background-color: {soft_red}"
        style_opp = f"background-color: {soft_green}" if opp_val > your_val else f"background-color: {soft_red}"
    else:
        style_you = f"background-color: {soft_green}" if your_val < opp_val else f"background-color: {soft_red}"
        style_opp = f"background-color: {soft_green}" if opp_val < your_val else f"background-color: {soft_red}"

    return [style_you, style_opp]