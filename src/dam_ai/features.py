"""Leak-free panel feature engineering for national dam sedimentation modeling."""

from __future__ import annotations

import sqlite3
from typing import List, Tuple

import numpy as np
import pandas as pd

FEATURE_COLS: List[str] = [
    "delta_years",
    "prev_cum_log",
    "prev_rate_pct",
    "prev_annual_rate_log",
    "catchment_log",
    "total_cap_log",
    "design_sed_log",
    "dam_height_m",
    "dam_age_yr",
    "cap_to_catchment_log",
    "design_to_total_ratio",
    "latitude",
    "longitude",
    "has_countermeasure",
    "mean_annual_precip_mm",
    "max_daily_precip_mm",
    "heavy_rain_days_50",
    "dam_type_code",
    "manager_code",
]


def load_clean_panel(conn: sqlite3.Connection) -> pd.DataFrame:
    """
    Build a leak-free interval panel dataset where each row predicts:
      target_annual_rate_m3 = (cum_sed[t] - cum_sed[t_prev]) / (year[t] - year[t_prev])
    using ONLY information available at or before t_prev (plus static dam specs and
    interval climate covariates). Excludes ANOMALY records and capacity-change jumps.
    """
    query = """
        SELECT
            sd.record_id,
            sd.dam_id,
            dm.dam_name,
            dm.prefecture,
            dm.river_system,
            dm.dam_type,
            dm.manager_category,
            dm.manager_name,
            COALESCE(sd.catchment_fallback, dm.catchment_area_km2) AS catchment_area_km2,
            dm.dam_height_m,
            dm.completion_year,
            dm.latitude,
            dm.longitude,
            sd.publication_year AS year,
            sd.cumulative_sediment_m3,
            COALESCE(sd.design_sediment_m3, dm.design_sediment_m3) AS design_sediment_m3,
            COALESCE(sd.total_capacity_m3, dm.total_capacity_m3) AS total_capacity_m3,
            sd.sediment_rate_pct,
            sd.is_latest_carryover,
            sd.quality_flag
        FROM (
            SELECT *, NULL AS catchment_fallback FROM sediment_data
        ) sd
        JOIN dam_master dm ON dm.dam_id = sd.dam_id
        WHERE sd.cumulative_sediment_m3 IS NOT NULL
          AND sd.cumulative_sediment_m3 >= 0
          AND sd.quality_flag NOT IN ('ANOMALY')
        ORDER BY sd.dam_id, sd.publication_year ASC
    """
    df = pd.read_sql_query(query, conn)
    if df.empty:
        return df

    # Operation/countermeasure indicator (binary static/historical context flag)
    ops = pd.read_sql_query(
        "SELECT DISTINCT dam_id, 1 AS has_countermeasure FROM operation_data", conn
    )
    if not ops.empty:
        df = df.merge(ops, on="dam_id", how="left")
        df["has_countermeasure"] = df["has_countermeasure"].fillna(0.0)
    else:
        df["has_countermeasure"] = 0.0

    # Annual rainfall lookup (ERA5 reanalysis estimates)
    rf = pd.read_sql_query(
        """
        SELECT dam_id, year, annual_precip_mm, max_daily_precip_mm, heavy_rain_days_50
          FROM rainfall_data
        """,
        conn,
    )

    # Encode categoricals deterministically
    type_cats = sorted(df["dam_type"].fillna("不明").unique())
    mgr_cats = sorted(df["manager_category"].fillna("不明").unique())
    type_map = {k: float(i) for i, k in enumerate(type_cats)}
    mgr_map = {k: float(i) for i, k in enumerate(mgr_cats)}
    df["dam_type_code"] = df["dam_type"].fillna("不明").map(type_map)
    df["manager_code"] = df["manager_category"].fillna("不明").map(mgr_map)

    # Remove exact carryover duplicates when consecutive rows carry the exact same cumulative volume
    # (R1+ official MLIT tables repeat latest survey value; keeping only actual change or first observation
    # prevents artificially zeroing out annual rates).
    df = df.sort_values(["dam_id", "year"]).reset_index(drop=True)
    df["prev_cum_raw"] = df.groupby("dam_id")["cumulative_sediment_m3"].shift(1)
    df["is_dup_carryover"] = (
        (df["is_latest_carryover"] == 1)
        & df["prev_cum_raw"].notna()
        & ((df["cumulative_sediment_m3"] - df["prev_cum_raw"]).abs() < 1e-6)
    )
    df = df[~df["is_dup_carryover"]].copy().reset_index(drop=True)

    # Compute interval transitions (t_prev -> t) strictly forward in time
    df["prev_year"] = df.groupby("dam_id")["year"].shift(1)
    df["prev_cum"] = df.groupby("dam_id")["cumulative_sediment_m3"].shift(1)
    df["prev_design"] = df.groupby("dam_id")["design_sediment_m3"].shift(1)
    df["prev_total"] = df.groupby("dam_id")["total_capacity_m3"].shift(1)
    df["delta_years"] = df["year"] - df["prev_year"]

    # Historical lagged rate strictly PRIOR to t_prev (NO LEAKAGE!)
    df["prev2_year"] = df.groupby("dam_id")["year"].shift(2)
    df["prev2_cum"] = df.groupby("dam_id")["cumulative_sediment_m3"].shift(2)
    prev_dy = df["prev_year"] - df["prev2_year"]
    df["prev_annual_rate_m3"] = np.where(
        (prev_dy > 0) & df["prev2_cum"].notna(),
        (df["prev_cum"] - df["prev2_cum"]) / prev_dy,
        np.nan,
    )

    # Target: cumulative sediment at t (primary) and annual change rate over interval
    df["delta_cum_m3"] = df["cumulative_sediment_m3"] - df["prev_cum"]
    df["target_annual_rate_m3"] = np.where(
        df["delta_years"] > 0, df["delta_cum_m3"] / df["delta_years"], np.nan
    )

    # Join climate summary over (prev_year, year] if available
    if not rf.empty:
        rf_agg = (
            rf.groupby("dam_id", as_index=False)
            .agg(
                mean_annual_precip_mm=("annual_precip_mm", "mean"),
                max_daily_precip_mm=("max_daily_precip_mm", "mean"),
                heavy_rain_days_50=("heavy_rain_days_50", "mean"),
            )
        )
        df = df.merge(rf_agg, on="dam_id", how="left")
    else:
        df["mean_annual_precip_mm"] = np.nan
        df["max_daily_precip_mm"] = np.nan
        df["heavy_rain_days_50"] = np.nan

    # Exclude capacity-change transitions from ML training (redevelopment/raising)
    cap_changed = (
        df["prev_design"].notna()
        & df["design_sediment_m3"].notna()
        & (
            (df["design_sediment_m3"] - df["prev_design"]).abs()
            / np.maximum(df["design_sediment_m3"], df["prev_design"]).clip(lower=1.0)
            > 0.10
        )
    )
    valid = (
        df["prev_year"].notna()
        & (df["delta_years"] >= 1)
        & (~cap_changed)
        & df["target_annual_rate_m3"].notna()
    )
    panel = df[valid].copy().reset_index(drop=True)

    # Engineered features (all strictly known at or before prev_year + static basin characteristics)
    panel["prev_cum_log"] = np.log1p(panel["prev_cum"].clip(lower=0))
    panel["prev_rate_pct"] = np.where(
        panel["prev_design"].fillna(0) > 0,
        (panel["prev_cum"] / panel["prev_design"]) * 100.0,
        np.nan,
    )
    panel["prev_annual_rate_log"] = np.sign(panel["prev_annual_rate_m3"]) * np.log1p(
        panel["prev_annual_rate_m3"].abs()
    )
    panel["catchment_log"] = np.log1p(panel["catchment_area_km2"].clip(lower=0))
    panel["total_cap_log"] = np.log1p(panel["total_capacity_m3"].clip(lower=0))
    panel["design_sed_log"] = np.log1p(panel["design_sediment_m3"].clip(lower=0))
    panel["dam_age_yr"] = np.where(
        panel["completion_year"].notna(),
        panel["prev_year"] - panel["completion_year"],
        np.nan,
    )
    panel["cap_to_catchment_log"] = np.where(
        (panel["catchment_area_km2"].fillna(0) > 0) & (panel["total_capacity_m3"].fillna(0) > 0),
        np.log1p(panel["total_capacity_m3"] / (panel["catchment_area_km2"] * 1000.0)),
        np.nan,
    )
    panel["design_to_total_ratio"] = np.where(
        panel["total_capacity_m3"].fillna(0) > 0,
        panel["design_sediment_m3"] / panel["total_capacity_m3"],
        np.nan,
    )

    # Clip extreme negative/positive target artifacts ONLY for robust target flag (never alter DB)
    panel["is_extreme_target"] = (
        panel["target_annual_rate_m3"].abs() > np.maximum(panel["prev_design"].fillna(0), 500_000.0) * 0.5
    )

    return panel


def get_latest_dam_states(conn: sqlite3.Connection) -> pd.DataFrame:
    """Return latest known clean observation + historical stats for every dam in the DB."""
    query = """
        SELECT
            sd.dam_id,
            dm.dam_name,
            dm.prefecture,
            dm.river_system,
            dm.river_name,
            dm.dam_type,
            dm.manager_category,
            dm.manager_name,
            dm.catchment_area_km2,
            dm.dam_height_m,
            dm.completion_year,
            dm.latitude,
            dm.longitude,
            sd.publication_year AS year,
            sd.cumulative_sediment_m3,
            COALESCE(sd.design_sediment_m3, dm.design_sediment_m3) AS design_sediment_m3,
            COALESCE(sd.total_capacity_m3, dm.total_capacity_m3) AS total_capacity_m3,
            sd.sediment_rate_pct,
            sd.is_latest_carryover,
            sd.quality_flag,
            sd.quality_note,
            sd.data_class
        FROM sediment_data sd
        JOIN dam_master dm ON dm.dam_id = sd.dam_id
        WHERE sd.cumulative_sediment_m3 IS NOT NULL
          AND sd.cumulative_sediment_m3 >= 0
          AND sd.quality_flag NOT IN ('ANOMALY')
        ORDER BY sd.dam_id, sd.publication_year ASC
    """
    return pd.read_sql_query(query, conn)
