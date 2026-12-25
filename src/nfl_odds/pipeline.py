import polars as pl
import os
import argparse
import asyncio
from nfl_odds.data.collect_nfl import (
    load_player_stats, load_schedules, load_historical_pbp, 
    load_snap_counts, load_pfr_rush, load_ftn_charting, 
    load_injuries, load_depth_charts, load_player_ids
)
from nfl_odds.features.build_features import build_player_features
from nfl_odds.features.patch_week1 import patch_week1_teams
from nfl_odds.models.train import PlayerPropModel, split_temporal
from nfl_odds.betting.ev_calc import analyze_opportunities

def _load_bookmaker_odds(parquet_path: str, links_path: str) -> pl.DataFrame:
    if not os.path.exists(parquet_path):
        return pl.DataFrame()
    df_part = pl.read_parquet(parquet_path)
    if os.path.exists(links_path) and "match_url" in df_part.columns:
        with open(links_path, "r") as f:
            active_links = [
                line.strip().rstrip("/")
                for line in f
                if line.strip() and not line.strip().startswith("#")
            ]
        if active_links:
            df_part = df_part.filter(
                pl.col("match_url").str.strip_chars().str.strip_chars_end("/").is_in(active_links)
            )
    return df_part


def load_live_odds(bookmaker: str = "betclic") -> pl.DataFrame:
    """Loads live scraped odds from Betclic, Bet365 França, or both (keeping best odds per line)."""
    sources = []
    if bookmaker in ("betclic", "all"):
        df_bc = _load_bookmaker_odds("data/betclic_parsed_odds.parquet", "data/links.txt")
        if len(df_bc) > 0:
            sources.append(df_bc)
    if bookmaker in ("bet365", "all"):
        df_b365 = _load_bookmaker_odds("data/bet365_parsed_odds.parquet", "data/bet365_links.txt")
        if len(df_b365) > 0:
            sources.append(df_b365)

    if not sources:
        raise FileNotFoundError(
            f"Nenhum arquivo de odds encontrado para bookmaker='{bookmaker}'. "
            f"Execute o scraper primeiro (ex: python scripts/run_scraper.py --bookmaker {bookmaker if bookmaker != 'all' else 'bet365'})."
        )

    df_odds = pl.concat(sources, how="diagonal_relaxed") if len(sources) > 1 else sources[0]
    if bookmaker == "all" and len(sources) > 1:
        # Mantém a melhor odd por jogador/mercado/lado/linha entre as casas
        df_odds = (
            df_odds.sort("odds", descending=True)
            .unique(subset=["player_name", "market", "side", "line"], keep="first")
        )
    return df_odds


def run_pipeline(live=False, week=4, bookmaker="betclic"):
    print(f"1. Collecting NFL Data (2022-2026) for Week {week}...")
    years_to_load = [2022, 2023, 2024, 2025, 2026]
    
    try:
        df_stats = load_player_stats(years_to_load)
    except Exception as e:
        print(f"Warning: Could not load 2026 stats ({e}). Falling back to 2022-2025.")
        years_to_load = [2022, 2023, 2024, 2025]
        df_stats = load_player_stats(years_to_load)
        
    df_sched = load_schedules(years_to_load + [2026] if 2026 not in years_to_load else years_to_load)
    df_snaps = load_snap_counts(years_to_load)
    df_pbp = load_historical_pbp(years_to_load)
    print("Loading additional advanced stats...")
    df_pfr = load_pfr_rush(years_to_load)
    df_ftn = load_ftn_charting(years_to_load)
    df_inj = load_injuries(years_to_load)
    df_dc = load_depth_charts(years_to_load)
    df_ids = load_player_ids()

    if week > 1 and 2026 in years_to_load:
        df_2026 = df_stats.filter(pl.col("season") == 2026)
        if len(df_2026) > 0:
            players_with_week = set(
                df_2026.filter(pl.col("week") == week)["player_id"].drop_nulls().to_list()
            )
            latest_active = (
                df_2026.filter(pl.col("week") < week)
                .sort(["player_id", "week"])
                .group_by("player_id")
                .last()
            )
            if players_with_week:
                latest_active = latest_active.filter(~pl.col("player_id").is_in(list(players_with_week)))
            if len(latest_active) > 0:
                w_placeholder = latest_active.with_columns([
                    pl.lit(week).alias("week"),
                    pl.lit(None).alias("game_id")
                ])
                stat_cols = [
                    "passing_yards", "attempts", "completions", "rushing_yards", "carries", 
                    "receiving_yards", "receptions", "targets", "receiving_yards_after_catch", 
                    "passing_epa", "passing_cpoe", "sacks_suffered", "passing_air_yards", 
                    "wopr", "target_share", "air_yards_share", "receiving_air_yards"
                ]
                null_exprs = [pl.lit(None).cast(latest_active[c].dtype).alias(c) for c in stat_cols if c in latest_active.columns]
                w_placeholder = w_placeholder.with_columns(null_exprs)
                df_stats = pl.concat([df_stats, w_placeholder], how="diagonal_relaxed")
    
    print("2. Building Features...")
    df_features = build_player_features(
        df_stats, df_sched, df_snaps, df_pbp, 
        df_pfr, df_ftn, df_inj, df_dc, df_ids
    )
    
    latest_season = df_features["season"].max()
    print(f"-> Latest season available in features: {latest_season}")
    
    print(f"3. Generating or Fetching Odds for {latest_season} season...")
    df_test_base = df_features.filter(pl.col("season") == latest_season)
    
    if live:
        print(f"-> USING REAL LINES FROM SCRAPER / PARQUET (bookmaker={bookmaker})")
        df_odds = load_live_odds(bookmaker=bookmaker)
        
        mapping_df = df_test_base.select(["player_id", "player_display_name"]).drop_nulls().unique()
        mapping_df = mapping_df.with_columns(
            pl.col("player_display_name").str.to_lowercase().str.replace_all(r"[.\s']", "").alias("name_clean")
        )
        
        df_odds = df_odds.with_columns(
            pl.col("player_name").str.to_lowercase().str.replace_all(r"[.\s']", "").alias("name_clean")
        )
        
        df_odds = df_odds.join(
            mapping_df, 
            on="name_clean", 
            how="inner"
        )
        
        latest_week_df = df_test_base.group_by("player_id").agg(pl.col("week").max())
        df_odds = df_odds.join(latest_week_df, on="player_id", how="inner")
        df_odds = df_odds.with_columns(pl.lit(latest_season).alias("season"))
    else:
        print("-> Run with --live to use real odds!")
        return
        
    print(f"4. Training XGBoost Models & Predicting for all markets...")
    
    markets_config = {
        "rushing_yards": {
            "features": [
                "rushing_yards_avg_3", "rushing_yards_avg_5", "rushing_yards_avg_10", 
                "rushing_yards_season_avg", "rushing_yards_shrunk_season_avg", "rushing_yards_std_5",
                "carries_avg_3", "carries_avg_5", "carries_avg_10", "carries_season_avg",
                "carries_ewm_3", "rushing_yards_ewm_3",
                "def_rush_yds_allowed_avg_5", "def_rush_yds_allowed_season_avg", "total_line",
                # New Advanced Features
                "rybc_avg_3", "ryac_avg_3",
                "light_box_pct_avg_3", "avg_box_count_avg_3",
                "def_rush_epa_avg_5", "def_run_stop_rate_avg_5",
                "offense_pct_ewm_3", "rz_carry_share_ewm_3", "carry_share_ewm_3", "carry_share_shrunk_season_avg",
                "committee_entropy_avg_3", "implied_spread", "is_turf", "weather_temp",
                "light_box_x_def_rush_epa", "implied_spread_x_rz_carry_share",
                "team_plays_per_game_avg_5", "opp_plays_per_game_avg_5", "proe_avg_5", "neutral_script_pass_rate_avg_5",
                "role_stability_score"
            ],
            "positions": ["RB", "WR", "QB"],
            "active_col": "carries_avg_5",
            "active_min": 2.0
        },
        "receiving_yards": {
            "features": [
                "receiving_yards_avg_3", "receiving_yards_avg_5", "receiving_yards_avg_10",
                "receiving_yards_season_avg", "receiving_yards_shrunk_season_avg", "receiving_yards_std_5",
                "targets_avg_3", "targets_avg_5", "targets_avg_10", "targets_season_avg",
                "receptions_avg_3", "receptions_avg_5", "receptions_avg_10", "receptions_season_avg",
                "catch_rate_avg_3", "catch_rate_avg_5", "catch_rate_season_avg",
                "receiving_yards_after_catch_avg_3", "receiving_yards_after_catch_avg_5", "receiving_yards_after_catch_season_avg",
                "def_pass_yds_allowed_avg_5", "def_pass_yds_allowed_season_avg", "total_line",
                # New features
                "wopr_avg_5", "wopr_season_avg", "wopr_ewm_5", "wopr_shrunk_season_avg",
                "target_share_avg_5", "target_share_season_avg", "target_share_ewm_5", "target_share_shrunk_season_avg",
                "air_yards_share_avg_5", "air_yards_share_season_avg", "air_yards_share_ewm_5",
                "receiving_adot_avg_5", "receiving_adot_season_avg",
                "offense_pct_avg_5", "red_zone_targets_avg_5", "rz_efficiency_offense_avg_5",
                "spread_line", "def_pass_epa_allowed_avg_5", "team_qb_epa_per_dropback_avg_5",
                "wopr_x_implied_total", "rz_targets_x_rz_efficiency",
                "team_plays_per_game_avg_5", "opp_plays_per_game_avg_5", "proe_avg_5", "neutral_script_pass_rate_avg_5",
                "role_stability_score"
            ],
            "positions": ["WR", "TE", "RB"],
            "active_col": "targets_avg_5",
            "active_min": 1.5
        },
        "passing_yards": {
            "features": [
                "passing_yards_avg_3", "passing_yards_avg_5", "passing_yards_avg_10",
                "passing_yards_season_avg", "passing_yards_shrunk_season_avg", "passing_yards_std_5",
                "attempts_avg_3", "attempts_avg_5", "attempts_avg_10", "attempts_season_avg",
                "completions_avg_3", "completions_avg_5", "completions_avg_10", "completions_season_avg",
                "passing_cpoe_avg_5", "passing_cpoe_season_avg",
                "epa_per_dropback_avg_5", "epa_per_dropback_season_avg",
                "sack_rate_avg_5", "sack_rate_season_avg",
                "adot_avg_5", "adot_season_avg",
                "def_pass_yds_allowed_avg_5", "def_pass_yds_allowed_season_avg", 
                "total_line", "implied_team_total", "spread_line", "wind",
                "def_pass_epa_allowed_avg_5", "def_pressure_rate_generated_avg_5",
                "days_rest", "is_short_week", "implied_team_total_x_proe", "sack_rate_x_def_pressure",
                "team_plays_per_game_avg_5", "opp_plays_per_game_avg_5", "proe_avg_5", "neutral_script_pass_rate_avg_5",
                "role_stability_score"
            ],
            "positions": ["QB"],
            "active_col": "attempts_avg_5",
            "active_min": 10.0
        }
    }
    
    all_results = []
    
    df_test_base = patch_week1_teams(df_test_base, week=week)

    os.makedirs("data", exist_ok=True)
    df_features_full = pl.concat([
        df_features.filter(pl.col("season") != latest_season),
        df_test_base
    ], how="diagonal_relaxed")
    df_features_full.write_parquet("data/live_features_tmp.parquet")
    os.replace("data/live_features_tmp.parquet", "data/live_features.parquet")
    
    for market, config in markets_config.items():
        print(f"   -> Processing {market}...")
        
        df_odds_market = df_odds.filter(pl.col("market") == market)
        if len(df_odds_market) == 0:
            print(f"      No odds found for {market}")
            continue
            
        import numpy as np
        from nfl_odds.models.calibration import ProbabilityCalibrator

        active_col = config.get("active_col")
        active_min = config.get("active_min", 0.0)
        active_expr = (
            pl.col(active_col).is_not_null() & (pl.col(active_col) >= active_min)
            if active_col and active_col in df_features.columns
            else pl.lit(True)
        )

        pre_season_train = (
            df_features.filter(pl.col("season") < latest_season)
            .filter(pl.col("position").is_in(config["positions"]))
            .filter(active_expr)
        )
        oos_current_season = (
            df_features.filter(
                (pl.col("season") == latest_season) & (pl.col("week") < week) & pl.col(market).is_not_null()
            )
            .filter(pl.col("position").is_in(config["positions"]))
        )

        # Fit strictly out-of-sample dual-side calibrator on completed current-season weeks when enough data exists
        cal_path = f"data/{market}_calibrator.joblib"
        calibrator = None
        if len(oos_current_season) >= 150 and len(pre_season_train) > 0:
            pre_seasons = pre_season_train.select("season").to_series().to_numpy()
            pre_weights = np.where(
                pre_seasons == 2025, 1.0,
                np.where(pre_seasons == 2024, 0.90,
                         np.where(pre_seasons == 2023, 0.80, 0.70))
            )
            cal_model = PlayerPropModel(target=market)
            cal_model.fit(pre_season_train, config["features"], sample_weight=pre_weights)

            min_line = 20.0 if market == "passing_yards" else 5.0
            line_col = f"{market}_avg_5"
            sub_cal = oos_current_season.filter(pl.col(market).is_not_null())
            if line_col in sub_cal.columns:
                sub_cal = sub_cal.filter(pl.col(line_col).is_not_null() & (pl.col(line_col) > min_line))
                base_lines = sub_cal[line_col].to_numpy()
            else:
                preds = cal_model.predict_distribution(sub_cal)
                base_lines = preds[:, len(cal_model.quantiles) // 2]

            if len(sub_cal) >= 100:
                p_o_all, y_o_all, p_u_all, y_u_all = [], [], [], []
                for mult in [0.85, 0.95, 1.0, 1.05, 1.15]:
                    cal_lines = np.round(base_lines * mult * 2) / 2.0
                    raw_po, raw_pu = cal_model.probability_both_sides(sub_cal, cal_lines, distribution="linear", calibrate=False)
                    act_o = (sub_cal[market].to_numpy() > cal_lines).astype(float)
                    p_o_all.extend(raw_po)
                    y_o_all.extend(act_o)
                    p_u_all.extend(raw_pu)
                    y_u_all.extend(1.0 - act_o)

                calibrator = ProbabilityCalibrator(method="platt", C=0.5, max_slope=1.0)
                calibrator.fit_sides(p_o_all, y_o_all, p_u_all, y_u_all)
                calibrator.save(cal_path)
                print(
                    f"      Calibrated {market} OOS on {len(sub_cal)} 2026 rows ({len(p_o_all)} evals) | "
                    f"OVER(w={calibrator.over_calibrator.slope_:.3f}, b={calibrator.over_calibrator.intercept_:.3f}) "
                    f"UNDER(w={calibrator.under_calibrator.slope_:.3f}, b={calibrator.under_calibrator.intercept_:.3f})"
                )

        if calibrator is None and os.path.exists(cal_path):
            calibrator = ProbabilityCalibrator.load(cal_path)

        # Train final production model including completed current-season weeks (1..week-1)
        train_df = (
            df_features.filter(
                (pl.col("season") < latest_season) |
                ((pl.col("season") == latest_season) & (pl.col("week") < week) & pl.col(market).is_not_null())
            )
            .filter(pl.col("position").is_in(config["positions"]))
            .filter(active_expr)
        )
        test_df = df_test_base.filter(pl.col("position").is_in(config["positions"]))

        # Apply time-decay sample weights: 2026: 1.0, 2025: 0.90, 2024: 0.80, 2023: 0.70, 2022: 0.60
        train_seasons = train_df.select("season").to_series().to_numpy()
        sample_weights = np.where(
            train_seasons == latest_season, 1.0,
            np.where(train_seasons == 2025, 0.90,
                     np.where(train_seasons == 2024, 0.80,
                              np.where(train_seasons == 2023, 0.70, 0.60)))
        )

        model = PlayerPropModel(target=market)
        model.fit(train_df, config["features"], sample_weight=sample_weights)

        if calibrator is not None:
            model.calibrator = calibrator
        
        model.save(f"data/{market}_model_tmp.joblib")
        os.replace(f"data/{market}_model_tmp.joblib", f"data/{market}_model.joblib")
            
        test_df_clean = test_df
        
        # In live betting evaluation, evaluate each player with their latest available feature vector
        if "is_latest" in test_df_clean.columns:
            latest_stats = test_df_clean.sort(["is_latest", "week"], descending=[True, True]).group_by("player_id").first()
        else:
            latest_stats = test_df_clean.sort("week").group_by("player_id").last()
            
        test_eval = latest_stats.join(df_odds_market.drop(["season", "week"], strict=False), on="player_id", how="inner")
            
        if len(test_eval) > 0:
            lines = test_eval["line"].to_numpy()
            probs_over, probs_under = model.probability_both_sides(test_eval, lines, distribution="linear", calibrate=True)
            
            df_eval_with_odds = test_eval.select(["player_name", "team", "season", "week", "market", "line", "odds", "side", "espn_id"])
            results = analyze_opportunities(df_eval_with_odds, probs_over, probs_under)
            all_results.append(results)
    
    if len(all_results) > 0:
        final_results = pl.concat(all_results)
        try:
            from nfl_odds.data.depth_chart import enrich_with_depth_chart
            final_results = enrich_with_depth_chart(final_results)
        except Exception as e:
            print(f"Warning: Could not enrich with depth charts: {e}")

        try:
            from nfl_odds.odds.schedule_manager import get_upcoming_games
            df_sched_w = get_upcoming_games(2026, week)
            sched_map = {}
            for row in df_sched_w.iter_rows(named=True):
                sched_map[row["home_team"]] = (row["game_id"], row["away_team"])
                sched_map[row["away_team"]] = (row["game_id"], row["home_team"])
            
            game_ids = [sched_map.get(t, (None, None))[0] for t in final_results["team"]]
            opps = [sched_map.get(t, (None, None))[1] for t in final_results["team"]]
            final_results = final_results.with_columns([
                pl.lit(2026).alias("season"),
                pl.lit(week).alias("week"),
                pl.Series("game_id", game_ids),
                pl.Series("opponent", opps)
            ])
            # Descartar atletas cujo time não joga nesta semana (Bye week / sem partida válida)
            final_results = final_results.filter(
                pl.col("game_id").is_not_null() & pl.col("opponent").is_not_null()
            )
        except Exception as e:
            print(f"Warning: Could not attach schedule info: {e}")
            
        final_results.write_parquet("data/live_value_bets_tmp.parquet")
        os.replace("data/live_value_bets_tmp.parquet", "data/live_value_bets.parquet")
        print("Pipeline completed. Results saved to data/live_value_bets.parquet.")

        try:
            from nfl_odds.ai.summary_generator import generate_summaries_for_recommended
            print("\n5. Generating AI Summaries for Recommended Picks (Gemini Flash)...")
            generate_summaries_for_recommended("data/live_value_bets.parquet", "data/live_features.parquet")
        except Exception as e:
            print(f"Warning: Could not generate AI summaries: {e}")

        print("\n🔥 TOP VALUE BETS FOUND (Todos os mercados): 🔥")
        print(final_results.head(15))
    else:
        print("Nenhuma oportunidade avaliada. Verifica o matching de nomes.")

def main():
    parser = argparse.ArgumentParser(description="NFL Odds EV Pipeline")
    parser.add_argument("--live", action="store_true", help="Use live/extracted sportsbook odds")
    parser.add_argument("--week", type=int, default=4, help="NFL Week number (default: 4)")
    parser.add_argument(
        "--bookmaker",
        choices=["betclic", "bet365", "all"],
        default="betclic",
        help="Odds source: betclic (default), bet365 (Bet365 França), or all (best odds across both)."
    )
    args = parser.parse_args()
    run_pipeline(live=args.live, week=args.week, bookmaker=args.bookmaker)

if __name__ == "__main__":
    main()
