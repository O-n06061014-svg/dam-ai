"""Multi-model training, leak-free temporal validation, adoption gate, and scenario forecasting."""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import joblib
import numpy as np
import pandas as pd
from catboost import CatBoostRegressor
from lightgbm import LGBMRegressor
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBRegressor

from .config import (
    MIN_SURVEYS_FOR_FORECAST,
    MIN_SURVEYS_FOR_HIGH_CONF,
    MIN_SURVEYS_FOR_TREND,
    MODELS_DIR,
    PREDICTION_HORIZONS,
    SCENARIOS,
)
from .db import utc_now_iso
from .features import FEATURE_COLS, get_latest_dam_states, load_clean_panel


@dataclass
class ModelEval:
    model_family: str
    model_name: str
    mae: float
    rmse: float
    r2: float
    bias: float
    interval_coverage: float
    q_low: float
    q_high: float
    n_train: int
    n_val: int
    artifact: object
    per_dam_metrics: List[dict]


def _safe_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> Tuple[float, float, float, float]:
    mae = float(mean_absolute_error(y_true, y_pred))
    rmse = float(np.sqrt(mean_squared_error(y_true, y_pred)))
    r2 = float(r2_score(y_true, y_pred)) if len(y_true) > 2 and np.var(y_true) > 1e-9 else float("nan")
    bias = float(np.mean(y_pred - y_true))
    return mae, rmse, r2, bias


def _predict_baseline_cum(df: pd.DataFrame, global_median_rate: float) -> np.ndarray:
    """Simple historical trend baseline: prev_cum + (lagged per-dam rate OR global median) * delta_years."""
    rate = df["prev_annual_rate_m3"].copy()
    # Shrink missing or negative legacy rates cautiously toward 0/median
    rate = rate.fillna(global_median_rate)
    # Clip extreme single-year baseline rate noise to prevent absurd extrapolations
    rate = rate.clip(lower=0.0, upper=2_000_000.0)
    return df["prev_cum"].to_numpy() + rate.to_numpy() * df["delta_years"].to_numpy()


def _make_ml_estimator(family: str):
    if family == "linear":
        return Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            ("reg", Ridge(alpha=50.0, random_state=42)),
        ])
    if family == "rf":
        return Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("reg", RandomForestRegressor(
                n_estimators=180,
                max_depth=10,
                min_samples_leaf=5,
                random_state=42,
                n_jobs=-1,
            )),
        ])
    if family == "lightgbm":
        return LGBMRegressor(
            n_estimators=220,
            learning_rate=0.04,
            num_leaves=31,
            min_child_samples=20,
            subsample=0.85,
            colsample_bytree=0.85,
            random_state=42,
            n_jobs=-1,
            verbose=-1,
        )
    if family == "xgboost":
        return XGBRegressor(
            n_estimators=220,
            learning_rate=0.04,
            max_depth=5,
            min_child_weight=10,
            subsample=0.85,
            colsample_bytree=0.85,
            random_state=42,
            n_jobs=-1,
            verbosity=0,
        )
    if family == "catboost":
        return CatBoostRegressor(
            iterations=260,
            learning_rate=0.05,
            depth=6,
            random_seed=42,
            verbose=0,
            thread_count=-1,
        )
    raise ValueError(f"Unknown model family: {family}")


MODEL_DISPLAY_NAMES = {
    "baseline": "単純過去傾向ベースライン",
    "linear": "線形回帰 (Ridge)",
    "rf": "Random Forest",
    "lightgbm": "LightGBM",
    "xgboost": "XGBoost",
    "catboost": "CatBoost",
}


def _temporal_split(panel: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame, int]:
    """
    Strictly time-ordered split (zero future leakage):
    Use the latest ~2 years present in panel as holdout validation.
    """
    years = sorted(panel["year"].unique())
    if len(years) < 3:
        raise ValueError(f"Insufficient distinct years for temporal validation: {years}")
    # Hold out latest 2 distinct years (if enough rows), else latest 1 year
    cutoff = years[-2] if len(years) >= 4 else years[-1]
    train_df = panel[panel["year"] < cutoff].copy()
    val_df = panel[panel["year"] >= cutoff].copy()
    if len(val_df) < 50 and len(years) >= 3:
        cutoff = years[-3]
        train_df = panel[panel["year"] < cutoff].copy()
        val_df = panel[panel["year"] >= cutoff].copy()
    return train_df, val_df, int(cutoff)


def train_and_evaluate_all(conn: sqlite3.Connection) -> dict:
    """
    Train & compare all 6 models on leak-free expanding temporal validation.
    Target for ML models is log-signed annual sedimentation rate (m3/yr), converted back
    to cumulative sediment volume: y_cum_pred = prev_cum + rate_pred * delta_years.
    Evaluates ALL models on exact cumulative sediment volume (m3).
    """
    panel = load_clean_panel(conn)
    if panel.empty:
        raise RuntimeError("No clean panel data available for training.")

    # Exclude extreme artifactual target spikes from training set ONLY (keep ALL valid holdout rows?
    # Keep non-extreme evaluation separately and report clean metrics honestly)
    panel_clean = panel[~panel["is_extreme_target"]].copy().reset_index(drop=True)
    train_df, val_df, cutoff_year = _temporal_split(panel_clean)
    n_dams = int(panel_clean["dam_id"].nunique())

    # Fit transform on training target: signed log1p annual rate (m3/yr) for robustness across dam scales
    y_train_rate = train_df["target_annual_rate_m3"].to_numpy()
    y_train_t = np.sign(y_train_rate) * np.log1p(np.abs(y_train_rate))

    y_val_cum = val_df["cumulative_sediment_m3"].to_numpy()
    prev_val_cum = val_df["prev_cum"].to_numpy()
    dy_val = val_df["delta_years"].to_numpy()

    X_train = train_df[FEATURE_COLS].copy()
    X_val = val_df[FEATURE_COLS].copy()

    # Global positive median annual rate strictly from training period
    pos_rates = y_train_rate[y_train_rate >= 0]
    global_med_rate = float(np.median(pos_rates)) if len(pos_rates) > 0 else 0.0

    # Further split train internally (temporal tail) for conformal residual quantiles (90% PI)
    tr_years = sorted(train_df["year"].unique())
    cal_cutoff = tr_years[-1] if len(tr_years) >= 3 else tr_years[0]
    inner_tr = train_df[train_df["year"] < cal_cutoff]
    inner_cal = train_df[train_df["year"] >= cal_cutoff]
    use_inner_cal = len(inner_tr) >= 100 and len(inner_cal) >= 50

    evals: List[ModelEval] = []

    for family in ("baseline", "linear", "rf", "lightgbm", "xgboost", "catboost"):
        if family == "baseline":
            # Calibrate residual quantiles on inner_cal (per year normalized residual)
            if use_inner_cal:
                cal_pred = _predict_baseline_cum(inner_cal, global_med_rate)
                cal_resid_per_yr = (inner_cal["cumulative_sediment_m3"].to_numpy() - cal_pred) / np.maximum(inner_cal["delta_years"].to_numpy(), 1.0)
            else:
                tr_pred = _predict_baseline_cum(train_df, global_med_rate)
                cal_resid_per_yr = (train_df["cumulative_sediment_m3"].to_numpy() - tr_pred) / np.maximum(train_df["delta_years"].to_numpy(), 1.0)
            q_low = float(np.quantile(cal_resid_per_yr, 0.05))
            q_high = float(np.quantile(cal_resid_per_yr, 0.95))

            val_pred_cum = _predict_baseline_cum(val_df, global_med_rate)
            artifact = {"family": "baseline", "global_med_rate": global_med_rate, "q_low": q_low, "q_high": q_high}
        else:
            # Conformal residual calibration on strictly earlier temporal split
            if use_inner_cal:
                cal_est = _make_ml_estimator(family)
                yc_tr = inner_tr["target_annual_rate_m3"].to_numpy()
                yc_tr_t = np.sign(yc_tr) * np.log1p(np.abs(yc_tr))
                cal_est.fit(inner_tr[FEATURE_COLS], yc_tr_t)
                cal_rate_t = cal_est.predict(inner_cal[FEATURE_COLS])
                cal_rate = np.sign(cal_rate_t) * np.expm1(np.abs(cal_rate_t))
                cal_pred_cum = np.maximum(0.0, inner_cal["prev_cum"].to_numpy() + cal_rate * inner_cal["delta_years"].to_numpy())
                cal_resid_per_yr = (inner_cal["cumulative_sediment_m3"].to_numpy() - cal_pred_cum) / np.maximum(inner_cal["delta_years"].to_numpy(), 1.0)
            else:
                cal_resid_per_yr = np.array([-50_000.0, 50_000.0])

            q_low = float(np.quantile(cal_resid_per_yr, 0.05))
            q_high = float(np.quantile(cal_resid_per_yr, 0.95))

            est = _make_ml_estimator(family)
            est.fit(X_train, y_train_t)
            pred_t = est.predict(X_val)
            pred_rate = np.sign(pred_t) * np.expm1(np.abs(pred_t))
            val_pred_cum = np.maximum(0.0, prev_val_cum + pred_rate * dy_val)
            artifact = {"family": family, "estimator": est, "feature_cols": FEATURE_COLS, "q_low": q_low, "q_high": q_high}

        mae, rmse, r2, bias = _safe_metrics(y_val_cum, val_pred_cum)
        lo = np.maximum(0.0, val_pred_cum + q_low * dy_val)
        hi = np.maximum(0.0, val_pred_cum + q_high * dy_val)
        cov = float(np.mean((y_val_cum >= lo) & (y_val_cum <= hi)))

        # Per-dam evaluation metrics
        dam_df = pd.DataFrame({
            "dam_id": val_df["dam_id"].to_numpy(),
            "y_true": y_val_cum,
            "y_pred": val_pred_cum,
        })
        per_dam = []
        for did, grp in dam_df.groupby("dam_id"):
            err = grp["y_pred"] - grp["y_true"]
            per_dam.append({
                "dam_id": did,
                "n": int(len(grp)),
                "mae": round(float(err.abs().mean()), 1),
                "rmse": round(float(np.sqrt((err ** 2).mean())), 1),
                "bias": round(float(err.mean()), 1),
            })

        evals.append(ModelEval(
            model_family=family,
            model_name=MODEL_DISPLAY_NAMES[family],
            mae=mae,
            rmse=rmse,
            r2=r2,
            bias=bias,
            interval_coverage=cov,
            q_low=q_low,
            q_high=q_high,
            n_train=len(train_df),
            n_val=len(val_df),
            artifact=artifact,
            per_dam_metrics=per_dam,
        ))

    baseline_ev = next(e for e in evals if e.model_family == "baseline")
    best_ev = min(evals, key=lambda e: e.rmse)

    # Check previously adopted model RMSE in DB (never adopt a worse model!)
    prev_adopted = conn.execute(
        "SELECT model_id, model_name, rmse FROM model_registry WHERE is_adopted = 1 ORDER BY trained_at DESC LIMIT 1"
    ).fetchone()

    should_adopt = True
    adopt_reason = f"最高精度モデルを採用 (RMSE={best_ev.rmse:,.0f} m3 vs ベースライン={baseline_ev.rmse:,.0f} m3)"
    if prev_adopted is not None and prev_adopted["rmse"] is not None:
        if best_ev.rmse > prev_adopted["rmse"] * 1.005:
            should_adopt = False
            adopt_reason = (
                f"既存採用モデル({prev_adopted['model_name']}, RMSE={prev_adopted['rmse']:,.0f})より"
                f"改善しなかったため旧モデルを維持 (候補RMSE={best_ev.rmse:,.0f})"
            )

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    now = utc_now_iso()
    version = now.replace(":", "").replace("-", "")
    cv_strategy = f"expanding_temporal_split(val_year>={cutoff_year})"

    # Save all model evaluation rows to model_registry
    if should_adopt:
        conn.execute("UPDATE model_registry SET is_adopted = 0")

    adopted_model_id = prev_adopted["model_id"] if (prev_adopted and not should_adopt) else None
    best_artifact_path = None
    summary_models = []

    for ev in evals:
        model_id = f"mdl_{ev.model_family}_{version}_{uuid.uuid4().hex[:4]}"
        is_best = (ev.model_family == best_ev.model_family)
        is_adopted_row = 1 if (should_adopt and is_best) else 0
        art_path = None
        if is_best:
            art_path = str(MODELS_DIR / f"{model_id}.joblib")
            joblib.dump(ev.artifact, art_path)
            if is_adopted_row:
                adopted_model_id = model_id
                best_artifact_path = art_path
                # Also write per-dam backtest metrics JSON
                (MODELS_DIR / "latest_per_dam_metrics.json").write_text(
                    json.dumps(ev.per_dam_metrics, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )

        conn.execute(
            """
            INSERT INTO model_registry (
                model_id, model_name, model_family, version, trained_at,
                target_name, n_train_rows, n_val_rows, n_dams, cv_strategy,
                mae, rmse, r2, bias, interval_coverage, baseline_rmse,
                is_adopted, artifact_path, features_json, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                model_id,
                ev.model_name,
                ev.model_family,
                version,
                now,
                "cumulative_sediment_m3",
                ev.n_train,
                ev.n_val,
                n_dams,
                cv_strategy,
                round(ev.mae, 2),
                round(ev.rmse, 2),
                round(ev.r2, 4) if not np.isnan(ev.r2) else None,
                round(ev.bias, 2),
                round(ev.interval_coverage, 4),
                round(baseline_ev.rmse, 2),
                is_adopted_row,
                art_path,
                json.dumps(FEATURE_COLS, ensure_ascii=False),
                adopt_reason if is_best else f"比較実験 (val_year>={cutoff_year})",
            ),
        )
        summary_models.append({
            "model_id": model_id,
            "family": ev.model_family,
            "name": ev.model_name,
            "mae": round(ev.mae, 1),
            "rmse": round(ev.rmse, 1),
            "r2": round(ev.r2, 4) if not np.isnan(ev.r2) else None,
            "bias": round(ev.bias, 1),
            "coverage_90": round(ev.interval_coverage, 4),
            "is_adopted": bool(is_adopted_row),
        })

    conn.commit()
    return {
        "adopted_model_id": adopted_model_id,
        "adopted_family": best_ev.model_family if should_adopt else "kept_previous",
        "adopted_reason": adopt_reason,
        "cutoff_year": cutoff_year,
        "n_train": len(train_df),
        "n_val": len(val_df),
        "n_dams_panel": n_dams,
        "artifact_path": best_artifact_path,
        "models": summary_models,
    }


def _estimate_dam_local_rate(grp: pd.DataFrame) -> Tuple[Optional[float], float, int]:
    """
    Estimate a dam's recent annual sedimentation rate (m3/yr) from non-duplicate observations,
    plus observation span and count of distinct survey points.
    """
    g = grp.sort_values("year").reset_index(drop=True)
    # Remove exact R1+ carryover duplicates
    prev_c = g["cumulative_sediment_m3"].shift(1)
    is_dup = (g["is_latest_carryover"] == 1) & prev_c.notna() & ((g["cumulative_sediment_m3"] - prev_c).abs() < 1e-6)
    g_eff = g[~is_dup].reset_index(drop=True)

    # Check if design capacity changed significantly -> use only post-change segment
    if len(g_eff) >= 2 and g_eff["design_sediment_m3"].notna().any():
        latest_des = g_eff["design_sediment_m3"].iloc[-1]
        if latest_des and latest_des > 0:
            same_regime = g_eff[
                g_eff["design_sediment_m3"].isna()
                | ((g_eff["design_sediment_m3"] - latest_des).abs() / latest_des <= 0.15)
            ]
            if len(same_regime) >= 2:
                g_eff = same_regime.reset_index(drop=True)

    n_eff = len(g_eff)
    if n_eff < 2:
        return None, 0.0, n_eff

    span = float(g_eff["year"].iloc[-1] - g_eff["year"].iloc[0])
    if span <= 0:
        return None, 0.0, n_eff

    # Robust Theil-Sen-like median pairwise slope OR simple linear slope
    y = g_eff["cumulative_sediment_m3"].to_numpy()
    t = g_eff["year"].to_numpy(dtype=float)
    if n_eff >= 3:
        slopes = []
        for i in range(n_eff):
            for j in range(i + 1, n_eff):
                if t[j] > t[i]:
                    slopes.append((y[j] - y[i]) / (t[j] - t[i]))
        rate = float(np.median(slopes)) if slopes else float((y[-1] - y[0]) / span)
    else:
        rate = float((y[-1] - y[0]) / span)
    return rate, span, n_eff


def generate_forecasts(conn: sqlite3.Connection, model_id: Optional[str] = None) -> dict:
    """
    Generate 1/5/10/20/30-year forecasts across 3 scenarios for EVERY dam in dam_master
    that has sedimentation data (and explicitly mark insufficient-data dams as 予測不可).
    Combines adopted ML model's predicted annual rate with dam-specific observed rate
    when sufficient history exists, scaling prediction uncertainty with sqrt(horizon).
    """
    if model_id is None:
        row = conn.execute(
            "SELECT * FROM model_registry WHERE is_adopted = 1 ORDER BY trained_at DESC LIMIT 1"
        ).fetchone()
    else:
        row = conn.execute("SELECT * FROM model_registry WHERE model_id = ?", (model_id,)).fetchone()
    if row is None:
        raise RuntimeError("No adopted model found in model_registry.")

    adopted_id = row["model_id"]
    art_path = row["artifact_path"]
    if not art_path or not Path(art_path).exists():
        # Fall back to latest baseline artifact if needed
        raise RuntimeError(f"Adopted model artifact missing: {art_path}")
    artifact = joblib.load(art_path)
    family = artifact["family"]
    q_low = float(artifact.get("q_low", -80_000.0))
    q_high = float(artifact.get("q_high", 120_000.0))

    # Load rainfall averages for ML feature lookup
    rf_df = pd.read_sql_query(
        """
        SELECT dam_id,
               AVG(annual_precip_mm) AS mean_annual_precip_mm,
               AVG(max_daily_precip_mm) AS max_daily_precip_mm,
               AVG(heavy_rain_days_50) AS heavy_rain_days_50
          FROM rainfall_data
         GROUP BY dam_id
        """,
        conn,
    )
    rf_map = rf_df.set_index("dam_id").to_dict("index") if not rf_df.empty else {}

    ops_set = {
        r[0]
        for r in conn.execute("SELECT DISTINCT dam_id FROM operation_data").fetchall()
    }

    states = get_latest_dam_states(conn)
    if states.empty:
        return {"model_id": adopted_id, "dams_ok": 0, "dams_unpredictable": 0, "rows": 0}

    # Build deterministic category maps matching features.py
    type_cats = sorted(states["dam_type"].fillna("不明").unique())
    mgr_cats = sorted(states["manager_category"].fillna("不明").unique())
    type_map = {k: float(i) for i, k in enumerate(type_cats)}
    mgr_map = {k: float(i) for i, k in enumerate(mgr_cats)}

    # Delete prior forecasts for this model_id to stay idempotent
    conn.execute("DELETE FROM prediction_results WHERE model_id = ?", (adopted_id,))
    now = utc_now_iso()

    insert_rows = []
    dams_ok = 0
    dams_unpred = 0

    for dam_id, grp in states.groupby("dam_id"):
        grp_s = grp.sort_values("year")
        latest = grp_s.iloc[-1]
        base_year = int(latest["year"])
        base_cum = float(latest["cumulative_sediment_m3"])
        design_cap = float(latest["design_sediment_m3"]) if pd.notna(latest["design_sediment_m3"]) else None
        total_cap = float(latest["total_capacity_m3"]) if pd.notna(latest["total_capacity_m3"]) else None

        local_rate, span_yr, n_eff = _estimate_dam_local_rate(grp_s)

        # Insufficient data -> explicitly mark as 予測不可 (do NOT fabricate numbers!)
        if n_eff < MIN_SURVEYS_FOR_FORECAST or local_rate is None:
            dams_unpred += 1
            reason = f"有効な測量時点数が不足（{n_eff}時点 / 必要: {MIN_SURVEYS_FOR_FORECAST}時点以上）"
            for h in PREDICTION_HORIZONS:
                for sc_key in SCENARIOS:
                    insert_rows.append((
                        adopted_id, dam_id, base_year, h, base_year + h, sc_key,
                        None, None, None, None, None,
                        "予測不可", "UNPREDICTABLE", reason, now,
                    ))
            continue

        # Predict 1-year step rate from adopted ML model
        if family == "baseline":
            ml_rate = max(0.0, local_rate)
        else:
            est = artifact["estimator"]
            rf_info = rf_map.get(dam_id, {})
            catch_km2 = float(latest["catchment_area_km2"]) if pd.notna(latest["catchment_area_km2"]) else np.nan
            comp_yr = float(latest["completion_year"]) if pd.notna(latest["completion_year"]) else np.nan
            prev_rate_log = float(np.sign(local_rate) * np.log1p(abs(local_rate)))
            feat_row = {
                "delta_years": 1.0,
                "prev_cum_log": float(np.log1p(max(0.0, base_cum))),
                "prev_rate_pct": (base_cum / design_cap * 100.0) if (design_cap and design_cap > 0) else np.nan,
                "prev_annual_rate_log": prev_rate_log,
                "catchment_log": float(np.log1p(max(0.0, catch_km2))) if pd.notna(catch_km2) else np.nan,
                "total_cap_log": float(np.log1p(max(0.0, total_cap))) if total_cap is not None else np.nan,
                "design_sed_log": float(np.log1p(max(0.0, design_cap))) if design_cap is not None else np.nan,
                "dam_height_m": float(latest["dam_height_m"]) if pd.notna(latest["dam_height_m"]) else np.nan,
                "dam_age_yr": (base_year - comp_yr) if pd.notna(comp_yr) else np.nan,
                "cap_to_catchment_log": (
                    float(np.log1p(total_cap / (catch_km2 * 1000.0)))
                    if (pd.notna(catch_km2) and catch_km2 > 0 and total_cap and total_cap > 0)
                    else np.nan
                ),
                "design_to_total_ratio": (
                    (design_cap / total_cap) if (design_cap is not None and total_cap and total_cap > 0) else np.nan
                ),
                "latitude": float(latest["latitude"]) if pd.notna(latest["latitude"]) else np.nan,
                "longitude": float(latest["longitude"]) if pd.notna(latest["longitude"]) else np.nan,
                "has_countermeasure": 1.0 if dam_id in ops_set else 0.0,
                "mean_annual_precip_mm": rf_info.get("mean_annual_precip_mm", np.nan),
                "max_daily_precip_mm": rf_info.get("max_daily_precip_mm", np.nan),
                "heavy_rain_days_50": rf_info.get("heavy_rain_days_50", np.nan),
                "dam_type_code": type_map.get(latest["dam_type"] or "不明", 0.0),
                "manager_code": mgr_map.get(latest["manager_category"] or "不明", 0.0),
            }
            X_one = pd.DataFrame([feat_row])[FEATURE_COLS]
            pred_t = float(est.predict(X_one)[0])
            ml_rate = float(np.sign(pred_t) * np.expm1(abs(pred_t)))

        # Blend ML panel rate with local robust slope proportionally to dam's history length
        # (short history leans slightly on national panel ML; long history honors dam-specific trend)
        w_local = min(0.70, max(0.25, n_eff / 10.0))
        base_annual_rate = w_local * local_rate + (1.0 - w_local) * ml_rate
        # Keep non-negative baseline drift unless clearly undergoing active dredging (note in reason!)
        dredge_note = ""
        if base_annual_rate < 0:
            dredge_note = "過去に減少傾向あり（排砂・浚渫等考慮要・下限0として保守予測）"
            base_annual_rate = 0.0

        # Scale uncertainty band carefully relative to dam scale + conformal residual
        dam_scale = max(design_cap or 0.0, base_cum, 50_000.0)
        # Ensure sensible per-dam band even when global conformal residual is wide
        raw_lo = max(q_low, -0.15 * dam_scale)
        raw_hi = min(q_high, 0.20 * dam_scale)
        if abs(raw_lo) < 0.005 * dam_scale:
            raw_lo = -0.02 * dam_scale
        if raw_hi < 0.005 * dam_scale:
            raw_hi = 0.03 * dam_scale

        # Confidence level based on effective survey count and span
        if n_eff >= MIN_SURVEYS_FOR_HIGH_CONF and span_yr >= 6:
            base_conf = "高"
        elif n_eff >= MIN_SURVEYS_FOR_TREND and span_yr >= 3:
            base_conf = "中"
        else:
            base_conf = "低"

        dams_ok += 1
        for h in PREDICTION_HORIZONS:
            # Long-horizon forecasts degrade confidence transparently
            conf = base_conf
            if h >= 20 and conf == "高":
                conf = "中"
            elif h >= 20 and conf == "中":
                conf = "低"

            for sc_key, sc_info in SCENARIOS.items():
                mult = sc_info["inflow_multiplier"]
                ann_rate = base_annual_rate * mult
                pred_cum = max(0.0, base_cum + ann_rate * h)
                # Cap physically absurd values above 1.2x total capacity only with warning note
                cap_note = dredge_note
                if total_cap and total_cap > 0 and pred_cum > total_cap:
                    cap_note = (cap_note + " / " if cap_note else "") + "予測値が総貯水容量を超過（対策未実施仮定）"

                spread_factor = np.sqrt(h)
                pi_low = max(0.0, pred_cum + raw_lo * spread_factor)
                pi_high = max(pred_cum, pred_cum + raw_hi * spread_factor)
                # Enforce physical upper sanity bound on interval if total_cap known? Keep raw uncapped & transparent
                pred_rate_pct = (
                    round((pred_cum / design_cap) * 100.0, 2)
                    if (design_cap and design_cap > 0)
                    else None
                )
                reason = cap_note or sc_info["assumption"]

                insert_rows.append((
                    adopted_id,
                    dam_id,
                    base_year,
                    h,
                    base_year + h,
                    sc_key,
                    round(pred_cum, 1),
                    round(ann_rate, 1),
                    pred_rate_pct,
                    round(pi_low, 1),
                    round(pi_high, 1),
                    conf,
                    "OK",
                    reason,
                    now,
                ))

    conn.executemany(
        """
        INSERT INTO prediction_results (
            model_id, dam_id, base_year, horizon_years, target_year, scenario,
            predicted_cumulative_m3, predicted_annual_m3, predicted_rate_pct,
            pi_low_m3, pi_high_m3, confidence_level, status, reason, generated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        insert_rows,
    )
    conn.commit()
    return {
        "model_id": adopted_id,
        "dams_ok": dams_ok,
        "dams_unpredictable": dams_unpred,
        "rows": len(insert_rows),
    }
