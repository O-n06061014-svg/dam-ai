"""SQLite database schema, connection management, and safe backup/restore."""

from __future__ import annotations

import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .config import BACKUP_DIR, DB_PATH, MAX_BACKUPS, ensure_dirs

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

-- 1. dam_master: ダム基本情報
CREATE TABLE IF NOT EXISTS dam_master (
    dam_id              TEXT PRIMARY KEY,          -- 正規化ID（原則KSJダムコード、未一致はMLITハッシュID）
    ksj_dam_code        TEXT,                      -- 国土数値情報 W01_002 ダムコード
    dam_name            TEXT NOT NULL,             -- ダム名称（正規化）
    dam_name_raw        TEXT,                      -- 元資料表記
    dam_name_norm       TEXT NOT NULL,             -- 照合用正規化名称（空白・ダム除去等）
    prefecture          TEXT,                      -- 都道府県（所在地）
    municipality        TEXT,                      -- 市区町村
    river_system        TEXT,                      -- 水系名
    river_name          TEXT,                      -- 河川名
    dam_type            TEXT,                      -- 形式（重力式コンクリート等）
    purpose             TEXT,                      -- 目的コード/内容
    manager_category    TEXT,                      -- 管理者区分（国交省・水資源・都道府県・電力等）
    manager_name        TEXT,                      -- 管理者名称
    catchment_area_km2  REAL,                      -- 流域面積 (km2)
    dam_height_m        REAL,                      -- 堤高 (m)
    crest_length_m      REAL,                      -- 堤頂長 (m)
    total_capacity_m3   REAL,                      -- 総貯水容量 (m3)
    effective_capacity_m3 REAL,                    -- 有効貯水容量 (m3)
    design_sediment_m3  REAL,                      -- 計画堆砂容量 (m3)
    completion_year     INTEGER,                   -- 竣工年（西暦）
    latitude            REAL,                      -- 緯度 (JGD2011)
    longitude           REAL,                      -- 経度 (JGD2011)
    source_id           TEXT REFERENCES source_registry(source_id),
    data_class          TEXT NOT NULL DEFAULT '公表資料からの転記値',
    updated_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dam_master_name_norm ON dam_master(dam_name_norm);
CREATE INDEX IF NOT EXISTS idx_dam_master_pref ON dam_master(prefecture);

-- 2. sediment_data: 年度別堆砂データ
CREATE TABLE IF NOT EXISTS sediment_data (
    record_id               INTEGER PRIMARY KEY AUTOINCREMENT,
    dam_id                  TEXT NOT NULL REFERENCES dam_master(dam_id),
    survey_year             INTEGER,               -- 測量年度（西暦・年度ベース、不明はNULL）
    publication_year        INTEGER NOT NULL,      -- 資料の公表年度（西暦・対象年度）
    is_latest_carryover     INTEGER NOT NULL DEFAULT 0, -- 1=R1以降の最新測量値再掲（測量年度不明含む）
    annual_sediment_m3      REAL,                  -- 年度別堆砂増加量 (m3) ※単純差分を土砂流入量とは断定しない
    cumulative_sediment_m3  REAL,                  -- 累積堆砂量 (m3)
    sediment_rate_pct       REAL,                  -- 堆砂率 (%) = 累積堆砂量 / 計画堆砂容量 * 100
    design_sediment_m3      REAL,                  -- 当該資料記載の計画堆砂容量 (m3)
    total_capacity_m3       REAL,                  -- 当該資料記載の総貯水容量 (m3)
    original_unit           TEXT,                  -- 元資料の単位 (例: 千m3, 万m3, m3)
    original_value_text     TEXT,                  -- 元資料の生文字列（追跡用）
    survey_method_note      TEXT,                  -- 測量方法・基準変更等の注記
    data_class              TEXT NOT NULL DEFAULT '公表資料からの転記値',
    quality_flag            TEXT NOT NULL DEFAULT 'OK', -- OK / WARN / ANOMALY / DUPLICATE / UNIT_CHECK
    quality_note            TEXT,
    source_id               TEXT NOT NULL REFERENCES source_registry(source_id),
    collected_at            TEXT NOT NULL,
    UNIQUE(dam_id, survey_year, publication_year, source_id)
);
CREATE INDEX IF NOT EXISTS idx_sediment_dam_year ON sediment_data(dam_id, survey_year, publication_year);
CREATE INDEX IF NOT EXISTS idx_sediment_quality ON sediment_data(quality_flag);

-- 3. rainfall_data: 降雨データ
CREATE TABLE IF NOT EXISTS rainfall_data (
    record_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    dam_id              TEXT NOT NULL REFERENCES dam_master(dam_id),
    year                INTEGER NOT NULL,
    annual_precip_mm    REAL,                      -- 年間降水量 (mm)
    max_daily_precip_mm REAL,                      -- 年最大日降水量 (mm)
    heavy_rain_days_50  INTEGER,                   -- 日降水50mm以上の日数
    heavy_rain_days_100 INTEGER,                   -- 日降水100mm以上の日数
    source_id           TEXT NOT NULL REFERENCES source_registry(source_id),
    data_class          TEXT NOT NULL DEFAULT '推定値', -- 再解析値(ERA5)は推定値として明示区分
    collected_at        TEXT NOT NULL,
    UNIQUE(dam_id, year, source_id)
);
CREATE INDEX IF NOT EXISTS idx_rainfall_dam_year ON rainfall_data(dam_id, year);

-- 4. inflow_data: 流入量データ
CREATE TABLE IF NOT EXISTS inflow_data (
    record_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    dam_id              TEXT NOT NULL REFERENCES dam_master(dam_id),
    year                INTEGER NOT NULL,
    annual_inflow_m3    REAL,                      -- 年間流入量 (m3)
    annual_outflow_m3   REAL,                      -- 年間放流量 (m3)
    max_inflow_m3s      REAL,                      -- 最大流入量 (m3/s)
    flood_event_count   INTEGER,                   -- 洪水発生回数
    mean_water_level_m  REAL,                      -- 平均貯水位 (EL.m)
    source_id           TEXT NOT NULL REFERENCES source_registry(source_id),
    data_class          TEXT NOT NULL DEFAULT '不明値',
    collected_at        TEXT NOT NULL,
    UNIQUE(dam_id, year, source_id)
);

-- 5. operation_data: 排砂・浚渫・掘削等の実績
CREATE TABLE IF NOT EXISTS operation_data (
    record_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    dam_id              TEXT NOT NULL REFERENCES dam_master(dam_id),
    year                INTEGER,
    operation_type      TEXT NOT NULL,             -- 浚渫 / 掘削 / 排砂 / バイパス / 置土 / 対策検討中 等
    removed_volume_m3   REAL,                      -- 除去土砂量 (m3) ※不明ならNULL
    status_note         TEXT,                      -- 公表資料記載の対策状況
    source_id           TEXT NOT NULL REFERENCES source_registry(source_id),
    data_class          TEXT NOT NULL DEFAULT '公表資料からの転記値',
    collected_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_operation_dam ON operation_data(dam_id);

-- 6. source_registry: 資料の出典情報
CREATE TABLE IF NOT EXISTS source_registry (
    source_id           TEXT PRIMARY KEY,
    source_name         TEXT NOT NULL,
    publisher           TEXT,
    source_url          TEXT NOT NULL UNIQUE,
    source_type         TEXT NOT NULL,             -- PDF / GML_ZIP / EXCEL / CSV / WEB / API
    publication_year    INTEGER,
    local_path          TEXT,
    sha256              TEXT,
    etag                TEXT,
    last_modified       TEXT,
    content_length      INTEGER,
    http_status         INTEGER,
    status              TEXT NOT NULL DEFAULT 'OK', -- OK / UPDATED / FAILED / REMOVED
    error_message       TEXT,
    retry_count         INTEGER NOT NULL DEFAULT 0,
    first_collected_at  TEXT NOT NULL,
    last_checked_at     TEXT NOT NULL
);

-- 7. model_registry: 学習モデルの履歴
CREATE TABLE IF NOT EXISTS model_registry (
    model_id            TEXT PRIMARY KEY,
    model_name          TEXT NOT NULL,
    model_family        TEXT NOT NULL,             -- baseline / linear / rf / lightgbm / xgboost / catboost
    version             TEXT NOT NULL,
    trained_at          TEXT NOT NULL,
    target_name         TEXT NOT NULL,             -- cumulative_sediment_m3 / annual_rate_m3_per_yr
    n_train_rows        INTEGER NOT NULL,
    n_val_rows          INTEGER NOT NULL,
    n_dams              INTEGER NOT NULL,
    cv_strategy         TEXT NOT NULL,             -- 例: expanding_time_split
    mae                 REAL,
    rmse                REAL,
    r2                  REAL,
    bias                REAL,
    interval_coverage   REAL,                      -- 予測区間(90%)被覆率
    baseline_rmse       REAL,
    is_adopted          INTEGER NOT NULL DEFAULT 0, -- 1=現在の本番採用モデル
    artifact_path       TEXT,
    features_json       TEXT,
    notes               TEXT
);

-- 8. prediction_results: 予測結果
CREATE TABLE IF NOT EXISTS prediction_results (
    prediction_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    model_id            TEXT REFERENCES model_registry(model_id),
    dam_id              TEXT NOT NULL REFERENCES dam_master(dam_id),
    base_year           INTEGER NOT NULL,          -- 予測基準年（最新実測/公表年）
    horizon_years       INTEGER NOT NULL,          -- 1 / 5 / 10 / 20 / 30
    target_year         INTEGER NOT NULL,          -- base_year + horizon_years
    scenario            TEXT NOT NULL,             -- baseline / high_inflow / low_inflow
    predicted_cumulative_m3 REAL,                  -- 予測累積堆砂量 (m3) ※予測不可ならNULL
    predicted_annual_m3     REAL,                  -- 予測年間堆砂増加量 (m3/yr)
    predicted_rate_pct      REAL,                  -- 予測堆砂率 (%)
    pi_low_m3           REAL,                      -- 90%予測区間 下限 (m3)
    pi_high_m3          REAL,                      -- 90%予測区間 上限 (m3)
    confidence_level    TEXT NOT NULL,             -- 高 / 中 / 低 / 予測不可
    status              TEXT NOT NULL,             -- OK / UNPREDICTABLE
    reason              TEXT,                      -- 予測不可理由・注記
    generated_at        TEXT NOT NULL,
    UNIQUE(model_id, dam_id, base_year, horizon_years, scenario)
);
CREATE INDEX IF NOT EXISTS idx_pred_dam_scenario ON prediction_results(dam_id, scenario, horizon_years);

-- 9. quality_logs: データ品質検査履歴
CREATE TABLE IF NOT EXISTS quality_logs (
    log_id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id              TEXT NOT NULL,
    checked_at          TEXT NOT NULL,
    table_name          TEXT NOT NULL,
    record_ref          TEXT,
    dam_id              TEXT,
    severity            TEXT NOT NULL,             -- INFO / WARN / ANOMALY / ERROR
    rule_code           TEXT NOT NULL,
    message             TEXT NOT NULL,
    raw_value           TEXT
);
CREATE INDEX IF NOT EXISTS idx_qlogs_run ON quality_logs(run_id);
CREATE INDEX IF NOT EXISTS idx_qlogs_dam ON quality_logs(dam_id);

-- 自律運用・再開チェックポイント用テーブル
CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id              TEXT PRIMARY KEY,
    started_at          TEXT NOT NULL,
    finished_at         TEXT,
    mode                TEXT NOT NULL,             -- check / full / parse / train / export
    status              TEXT NOT NULL,             -- RUNNING / COMPLETED / FAILED
    last_completed_step TEXT,
    summary_json        TEXT,
    error_message       TEXT
);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_connection(db_path: Path = DB_PATH) -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(str(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = get_connection(db_path)
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    return conn


def backup_db(db_path: Path = DB_PATH, backup_dir: Path = BACKUP_DIR, keep: int = MAX_BACKUPS) -> Optional[Path]:
    """Create a consistent SQLite backup using sqlite3 backup API and rotate old snapshots."""
    if not db_path.exists():
        return None
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = backup_dir / f"dam_ai_{ts}.db"
    tmp = backup_dir / f"dam_ai_{ts}.db.tmp"
    src_conn = sqlite3.connect(str(db_path))
    dst_conn = sqlite3.connect(str(tmp))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    tmp.replace(dest)

    # Rotate older backups
    backups = sorted(backup_dir.glob("dam_ai_*.db"))
    while len(backups) > keep:
        oldest = backups.pop(0)
        oldest.unlink(missing_ok=True)
    return dest


def restore_db(backup_file: Path, db_path: Path = DB_PATH) -> None:
    if not backup_file.exists():
        raise FileNotFoundError(f"Backup not found: {backup_file}")
    tmp = db_path.with_suffix(".db.restore.tmp")
    shutil.copy2(backup_file, tmp)
    tmp.replace(db_path)
