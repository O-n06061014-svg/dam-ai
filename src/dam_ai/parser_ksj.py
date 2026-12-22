"""Parser for MLIT KSJ National Dam Master Dataset (W01-14 GML/XML)."""

from __future__ import annotations

import sqlite3
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Dict

from .config import DATA_CLASS_TRANSCRIBED, KSJ_W01_URL, RAW_KSJ_DIR
from .db import utc_now_iso
from .utils import extract_prefecture, make_source_id, normalize_dam_name, parse_numeric, to_m3

# Official KSJ code lists verified from https://nlftp.mlit.go.jp/ksj/gml/codelist/
DAM_TYPE_CODES: Dict[str, str] = {
    "1": "アーチダム",
    "2": "バットレスダム",
    "3": "アースダム",
    "4": "アスファルトフェイシングダム",
    "5": "アスファルトコアダム",
    "6": "フローティングゲートダム（可動堰）",
    "7": "重力式コンクリートダム",
    "8": "重力式アーチダム",
    "9": "重力式コンクリートダム・フィルダム複合ダム",
    "10": "中空重力式コンクリートダム",
    "11": "マルティプルアーチダム",
    "12": "ロックフィルダム",
    "13": "台形CSGダム",
}

DAM_PURPOSE_CODES: Dict[str, str] = {
    "1": "洪水調節・農地防災",
    "2": "不特定用水・河川維持用水",
    "3": "灌漑用水",
    "4": "上水道用水",
    "5": "工業用水道用水",
    "6": "発電",
    "7": "消流雪用水",
    "8": "レクリエーション",
}

DAM_INSTITUTION_CODES: Dict[str, str] = {
    "1": "国土交通省",
    "2": "沖縄開発庁",
    "3": "農林水産省",
    "4": "都道府県",
    "5": "市区町村",
    "6": "水資源機構",
    "7": "その他の公共企業体",
    "8": "土地改良区",
    "9": "利水組合・用水組合",
    "10": "電力会社・電源開発",
    "11": "その他の企業",
    "12": "個人",
    "13": "その他",
}

NS = {
    "ksj": "http://nlftp.mlit.go.jp/ksj/schemas/ksj-app",
    "gml": "http://www.opengis.net/gml/3.2",
    "xlink": "http://www.w3.org/1999/xlink",
}


def parse_and_load_ksj_w01(
    conn: sqlite3.Connection,
    zip_path: Path = RAW_KSJ_DIR / "W01-14_GML.zip",
    source_url: str = KSJ_W01_URL,
) -> int:
    """Parse W01-14-g_Dam.xml and upsert national dam master records into dam_master."""
    if not zip_path.exists():
        raise FileNotFoundError(f"KSJ zip not found: {zip_path}")

    source_id = make_source_id(source_url)
    now = utc_now_iso()

    with zipfile.ZipFile(zip_path) as zf:
        xml_bytes = zf.read("W01-14-g_Dam.xml")

    root = ET.fromstring(xml_bytes)

    # Index GML Point coordinates by id
    points: Dict[str, tuple[float, float]] = {}
    for pt in root.findall("gml:Point", NS):
        pid = pt.get(f"{{{NS['gml']}}}id")
        pos_el = pt.find("gml:pos", NS)
        if pid and pos_el is not None and pos_el.text:
            parts = pos_el.text.strip().split()
            if len(parts) >= 2:
                try:
                    points[pid] = (float(parts[0]), float(parts[1]))
                except ValueError:
                    pass

    count = 0
    for dam in root.findall("ksj:Dam", NS):
        def _txt(tag: str) -> str | None:
            el = dam.find(f"ksj:{tag}", NS)
            return el.text.strip() if (el is not None and el.text) else None

        name_raw = _txt("damName")
        dam_code = _txt("damCode")
        if not name_raw:
            continue

        dam_id = f"KSJ_{dam_code}" if dam_code else f"KSJ_NM_{normalize_dam_name(name_raw)}"
        dam_name = name_raw if name_raw.endswith("ダム") else f"{name_raw}ダム"
        dam_name_norm = normalize_dam_name(name_raw)

        # Position lookup
        lat = lon = None
        pos_ref = dam.find("ksj:position", NS)
        if pos_ref is not None:
            href = pos_ref.get(f"{{{NS['xlink']}}}href", "").lstrip("#")
            if href in points:
                lat, lon = points[href]

        address = _txt("address")
        pref = extract_prefecture(address)

        type_code = _txt("type")
        dam_type = DAM_TYPE_CODES.get(type_code or "", type_code)

        purposes = [
            DAM_PURPOSE_CODES.get(el.text.strip(), el.text.strip())
            for el in dam.findall("ksj:purpose", NS)
            if el.text
        ]
        purpose_str = " / ".join(purposes) if purposes else None

        inst_code = _txt("institutionInCharge")
        manager_cat = DAM_INSTITUTION_CODES.get(inst_code or "", inst_code)

        # W01 totalPondage is documented in thousand m3 (千m3)
        total_pond_raw = parse_numeric(_txt("totalPondage"))
        total_cap_m3, _ = to_m3(total_pond_raw, "千m3") if total_pond_raw is not None else (None, "千m3")

        comp_year_raw = parse_numeric(_txt("yearOfCompletion"))
        comp_year = int(comp_year_raw) if comp_year_raw and 1800 <= comp_year_raw <= 2035 else None

        height_m = parse_numeric(_txt("damScaleBankHeight"))
        crest_m = parse_numeric(_txt("damScaleBankSpan"))

        conn.execute(
            """
            INSERT INTO dam_master (
                dam_id, ksj_dam_code, dam_name, dam_name_raw, dam_name_norm,
                prefecture, municipality, river_system, river_name,
                dam_type, purpose, manager_category, manager_name,
                dam_height_m, crest_length_m, total_capacity_m3,
                completion_year, latitude, longitude,
                source_id, data_class, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(dam_id) DO UPDATE SET
                ksj_dam_code = excluded.ksj_dam_code,
                prefecture = COALESCE(dam_master.prefecture, excluded.prefecture),
                river_system = COALESCE(dam_master.river_system, excluded.river_system),
                river_name = COALESCE(dam_master.river_name, excluded.river_name),
                dam_type = COALESCE(dam_master.dam_type, excluded.dam_type),
                purpose = COALESCE(dam_master.purpose, excluded.purpose),
                manager_category = COALESCE(dam_master.manager_category, excluded.manager_category),
                dam_height_m = COALESCE(dam_master.dam_height_m, excluded.dam_height_m),
                crest_length_m = COALESCE(dam_master.crest_length_m, excluded.crest_length_m),
                total_capacity_m3 = COALESCE(dam_master.total_capacity_m3, excluded.total_capacity_m3),
                completion_year = COALESCE(dam_master.completion_year, excluded.completion_year),
                latitude = COALESCE(dam_master.latitude, excluded.latitude),
                longitude = COALESCE(dam_master.longitude, excluded.longitude),
                updated_at = excluded.updated_at
            """,
            (
                dam_id,
                dam_code,
                dam_name,
                name_raw,
                dam_name_norm,
                pref,
                address,
                _txt("waterSystemName"),
                _txt("riverName"),
                dam_type,
                purpose_str,
                manager_cat,
                None,
                height_m,
                crest_m,
                total_cap_m3,
                comp_year,
                lat,
                lon,
                source_id,
                DATA_CLASS_TRANSCRIBED,
                now,
            ),
        )
        count += 1

    conn.commit()
    return count
