"""Central configuration, paths, constants, and official source registry."""

from __future__ import annotations

from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
RAW_MLIT_DIR = RAW_DIR / "mlit_sediment"
RAW_KSJ_DIR = RAW_DIR / "ksj_w01"
PROCESSED_DIR = DATA_DIR / "processed"
BACKUP_DIR = DATA_DIR / "backups"
MODELS_DIR = ROOT_DIR / "models"
REPORTS_DIR = ROOT_DIR / "reports"
DASHBOARD_DIR = ROOT_DIR / "docs" / "dashboard"

DB_PATH = PROCESSED_DIR / "dam_ai.db"

USER_AGENT = "DAM-AI/0.1 (non-commercial research; respectful low-frequency collector)"
REQUEST_TIMEOUT_SEC = 30
REQUEST_DELAY_SEC = 0.8
MAX_RETRIES = 3

# Official public data sources
KSJ_W01_URL = "https://nlftp.mlit.go.jp/ksj/gml/data/W01/W01-14/W01-14_GML.zip"
KSJ_W01_PAGE = "https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-W01.html"

MLIT_SEDIMENT_INDEX_URL = (
    "https://www.mlit.go.jp/mizukokudo/river/mizukokudo04_tk_000002.html"
)
MLIT_DIRECT_TAISHA_URL = (
    "https://www.mlit.go.jp/river/dam/taisa/taisha_joukyouR6-2.pdf"
)

OPEN_METEO_ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"

# Value provenance classification (per specification section 5)
DATA_CLASS_MEASURED = "実測値"
DATA_CLASS_TRANSCRIBED = "公表資料からの転記値"
DATA_CLASS_ESTIMATED = "推定値"
DATA_CLASS_INTERPOLATED = "補間値"
DATA_CLASS_UNKNOWN = "不明値"

# Prediction horizons (years)
PREDICTION_HORIZONS = [1, 5, 10, 20, 30]

# Future climate/inflow scenarios
SCENARIOS = {
    "baseline": {
        "label": "過去傾向継続シナリオ",
        "inflow_multiplier": 1.00,
        "precip_multiplier": 1.00,
        "assumption": "各ダムの過去の堆砂進行速度・降水量傾向が継続すると仮定",
    },
    "high_inflow": {
        "label": "降雨・流入量増加シナリオ",
        "inflow_multiplier": 1.25,
        "precip_multiplier": 1.15,
        "assumption": "気候変動等により極端降水・流入量が過去比+15〜25%増加し、堆砂速度が上振れすると仮定（感度分析）",
    },
    "low_inflow": {
        "label": "降雨・流入量減少シナリオ",
        "inflow_multiplier": 0.85,
        "precip_multiplier": 0.90,
        "assumption": "降水・流入量の低下または排砂・浚渫等の堆砂対策効果により堆砂速度が過去比-10〜15%低下すると仮定（感度分析）",
    },
}

# Minimum observations required to issue quantitative ML/trend forecasts
MIN_SURVEYS_FOR_FORECAST = 2
MIN_SURVEYS_FOR_TREND = 3
MIN_SURVEYS_FOR_HIGH_CONF = 5

# Maximum number of DB backup snapshots to keep in-repo
MAX_BACKUPS = 5

# Polite limit for automatic Open-Meteo backfill per run (to stay well inside free tier)
WEATHER_MAX_DAMS_PER_RUN = 120


def ensure_dirs() -> None:
    for p in (
        RAW_MLIT_DIR,
        RAW_KSJ_DIR,
        PROCESSED_DIR,
        BACKUP_DIR,
        MODELS_DIR,
        REPORTS_DIR,
        DASHBOARD_DIR,
    ):
        p.mkdir(parents=True, exist_ok=True)
