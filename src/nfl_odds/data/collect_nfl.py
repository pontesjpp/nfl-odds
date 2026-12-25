import nflreadpy as nfl
import polars as pl
import pandas as pd
from typing import List

def load_historical_pbp(years: List[int]) -> pl.DataFrame:
    """Load play-by-play data for the given years."""
    df = nfl.load_pbp(years)
    if isinstance(df, pd.DataFrame):
        return pl.from_pandas(df)
    return df

def load_player_stats(years: List[int]) -> pl.DataFrame:
    """Load player-level weekly stats for the given years."""
    df = nfl.load_player_stats(years)
    if isinstance(df, pd.DataFrame):
        return pl.from_pandas(df)
    return df

def load_rosters(years: List[int]) -> pl.DataFrame:
    """Load seasonal rosters to map player IDs."""
    df = nfl.load_roster_data(years)
    if isinstance(df, pd.DataFrame):
        return pl.from_pandas(df)
    return df

def load_schedules(years: List[int]) -> pl.DataFrame:
    """Load game schedules including Vegas odds and weather."""
    df = nfl.load_schedules(years)
    if isinstance(df, pd.DataFrame):
        return pl.from_pandas(df)
    return df

def load_snap_counts(years: List[int]) -> pl.DataFrame:
    """Load snap count data for players."""
    df = nfl.load_snap_counts(years)
    if isinstance(df, pd.DataFrame):
        return pl.from_pandas(df)
    return df

def load_pfr_rush(years: List[int]) -> pl.DataFrame:
    df = nfl.load_pfr_advstats(years, stat_type='rush')
    if isinstance(df, pd.DataFrame):
        return pl.from_pandas(df)
    return df

def _normalize_datetimes(df: pl.DataFrame) -> pl.DataFrame:
    """Strip timezones from Datetime columns so multi-year concats succeed."""
    tz_cols = [
        c for c, dt in df.schema.items()
        if isinstance(dt, pl.Datetime) and dt.time_zone is not None
    ]
    if not tz_cols:
        return df
    return df.with_columns([pl.col(c).dt.replace_time_zone(None) for c in tz_cols])


def _load_with_tz_fallback(loader_fn, years: List[int]) -> pl.DataFrame:
    try:
        df = loader_fn(years)
        return pl.from_pandas(df) if isinstance(df, pd.DataFrame) else df
    except pl.exceptions.SchemaError:
        dfs = []
        for y in years:
            try:
                part = loader_fn([y])
                if isinstance(part, pd.DataFrame):
                    part = pl.from_pandas(part)
                if len(part) > 0:
                    dfs.append(_normalize_datetimes(part))
            except Exception as e:
                print(f"Warning: skipping year {y} in {getattr(loader_fn, '__name__', 'loader')}: {e}")
        return pl.concat(dfs, how="diagonal_relaxed") if dfs else pl.DataFrame()


def load_ftn_charting(years: List[int]) -> pl.DataFrame:
    return _load_with_tz_fallback(nfl.load_ftn_charting, years)

def load_injuries(years: List[int]) -> pl.DataFrame:
    return _load_with_tz_fallback(nfl.load_injuries, years)

def load_depth_charts(years: List[int]) -> pl.DataFrame:
    return _load_with_tz_fallback(nfl.load_depth_charts, years)

def load_player_ids() -> pl.DataFrame:
    df = nfl.load_ff_playerids()
    if isinstance(df, pd.DataFrame):
        return pl.from_pandas(df)
    return df
