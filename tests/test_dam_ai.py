"""Automated unit, data quality, and temporal leakage tests for DAM-AI."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from dam_ai.config import DB_PATH
from dam_ai.db import backup_db, init_db
from dam_ai.features import load_clean_panel
from dam_ai.modeling import _temporal_split
from dam_ai.utils import extract_prefecture, normalize_dam_name, parse_numeric, parse_wareki_year, to_m3


def test_utils_unit_conversion():
    v, u = to_m3(12.5, "千m3")
    assert v == 12500.0 and u == "千m3"
    v2, u2 = to_m3(3.0, "万m³")
    assert v2 == 30000.0 and u2 == "万m3"
    v3, u3 = to_m3(1.2, "百万m3")
    assert v3 == 1_200_000.0 and u3 == "百万m3"
    v4, u4 = to_m3(500.0, "m3")
    assert v4 == 500.0 and u4 == "m3"


def test_utils_wareki_and_name_normalization():
    assert parse_wareki_year("全国のダムの堆砂状況（令和６年度）") == 2024
    assert parse_wareki_year("令和元年度") == 2019
    assert parse_wareki_year("平成30年度") == 2018
    assert parse_wareki_year("昭和55年") == 1980
    assert parse_wareki_year("2023年度") == 2023

    assert normalize_dam_name("大雪ダム") == "大雪"
    assert normalize_dam_name("大雪") == "大雪"
    assert normalize_dam_name("鹿ノ子") == "鹿の子"
    assert extract_prefecture("青森県青森市大字駒込") == "青森県"
    assert extract_prefecture("北海道上川郡") == "北海道"


def test_utils_parse_numeric():
    assert parse_numeric("12,345") == 12345.0
    assert parse_numeric("－") is None
    assert parse_numeric("-") is None
    assert parse_numeric("1,234※1") == 1234.0
    assert parse_numeric("３．５") == 3.5


def test_db_schema_has_all_9_tables(tmp_path: Path):
    db_file = tmp_path / "test.db"
    conn = init_db(db_file)
    tables = {
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    required = {
        "dam_master",
        "sediment_data",
        "rainfall_data",
        "inflow_data",
        "operation_data",
        "source_registry",
        "model_registry",
        "prediction_results",
        "quality_logs",
    }
    assert required.issubset(tables)
    conn.close()

    # Backup test
    bk = backup_db(db_file, tmp_path / "backups", keep=2)
    assert bk is not None and bk.exists()


@pytest.mark.skipif(not DB_PATH.exists(), reason="Production DB not built yet")
def test_real_db_integrity_and_no_leakage():
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    n_master = conn.execute("SELECT COUNT(*) FROM dam_master").fetchone()[0]
    n_sed = conn.execute("SELECT COUNT(*) FROM sediment_data").fetchone()[0]
    n_src = conn.execute("SELECT COUNT(*) FROM source_registry").fetchone()[0]
    assert n_master >= 2000, f"Expected >=2000 master dams, got {n_master}"
    assert n_sed >= 5000, f"Expected >=5000 sediment rows, got {n_sed}"
    assert n_src >= 10, f"Expected >=10 registered sources, got {n_src}"

    # Ensure every sediment row has traceable source URL and original unit
    orphans = conn.execute(
        "SELECT COUNT(*) FROM sediment_data WHERE source_id IS NULL OR original_unit IS NULL"
    ).fetchone()[0]
    assert orphans == 0

    # Verify zero temporal leakage in panel split
    panel = load_clean_panel(conn)
    assert not panel.empty
    assert (panel["prev_year"] < panel["year"]).all()
    assert ((panel["prev2_year"].isna()) | (panel["prev2_year"] < panel["prev_year"])).all()

    train_df, val_df, cutoff = _temporal_split(panel)
    assert train_df["year"].max() < cutoff
    assert val_df["year"].min() >= cutoff
    conn.close()
