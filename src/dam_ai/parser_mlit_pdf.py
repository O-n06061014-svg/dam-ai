"""Parser for MLIT nationwide dam sedimentation PDFs (H24-R6+) and direct countermeasure PDF."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pdfplumber
import pymupdf

from .config import DATA_CLASS_TRANSCRIBED, MLIT_DIRECT_TAISHA_URL, RAW_MLIT_DIR
from .db import utc_now_iso
from .utils import make_source_id, nfkc, normalize_dam_name, parse_numeric, parse_wareki_year, to_m3


def _build_dam_lookup(conn: sqlite3.Connection) -> Tuple[Dict[str, List[sqlite3.Row]], Dict[str, str]]:
    """Build fast lookup index from normalized dam name -> candidate dam_master rows."""
    by_norm: Dict[str, List[sqlite3.Row]] = {}
    by_id: Dict[str, str] = {}
    rows = conn.execute(
        "SELECT dam_id, dam_name, dam_name_norm, river_system, river_name, prefecture, total_capacity_m3 "
        "FROM dam_master"
    ).fetchall()
    for r in rows:
        by_norm.setdefault(r["dam_name_norm"], []).append(r)
        by_id[r["dam_id"]] = r["dam_name"]
    return by_norm, by_id


def _match_dam_id(
    by_norm: Dict[str, List[sqlite3.Row]],
    dam_name_raw: str,
    river_system: Optional[str],
    river_name: Optional[str],
    total_cap_m3: Optional[float],
) -> Optional[str]:
    norm = normalize_dam_name(dam_name_raw)
    cands = by_norm.get(norm)
    # Handle redevelopment prefix e.g. 新桂沢 -> 桂沢 only if exact match absent?
    # NO! Keep 新桂沢 separate from 桂沢 so raised-dam capacity changes stay clean!
    if not cands:
        return None
    if len(cands) == 1:
        return cands[0]["dam_id"]

    # Disambiguate homonyms using river system / river name / total capacity
    rs = nfkc(river_system).replace("川", "")
    rn = nfkc(river_name).replace("川", "")
    best = None
    best_score = -1
    for c in cands:
        score = 0
        c_rs = nfkc(c["river_system"]).replace("川", "")
        c_rn = nfkc(c["river_name"]).replace("川", "")
        if rs and c_rs and (rs == c_rs or rs in c_rs or c_rs in rs):
            score += 4
        if rn and c_rn and (rn == c_rn or rn in c_rn or c_rn in rn):
            score += 3
        if total_cap_m3 and c["total_capacity_m3"]:
            ratio = min(total_cap_m3, c["total_capacity_m3"]) / max(total_cap_m3, c["total_capacity_m3"])
            if ratio > 0.85:
                score += 5
            elif ratio > 0.5:
                score += 2
        if score > best_score:
            best_score = score
            best = c
    return best["dam_id"] if (best is not None and best_score >= 2) else cands[0]["dam_id"]


def _ensure_dam_exists(
    conn: sqlite3.Connection,
    by_norm: Dict[str, List[sqlite3.Row]],
    dam_name_raw: str,
    river_system: Optional[str],
    river_name: Optional[str],
    manager_name: Optional[str],
    catchment_km2: Optional[float],
    total_cap_m3: Optional[float],
    design_sed_m3: Optional[float],
    source_id: str,
) -> str:
    matched = _match_dam_id(by_norm, dam_name_raw, river_system, river_name, total_cap_m3)
    now = utc_now_iso()

    if matched:
        # Enrich existing master record with catchment area / design sediment / manager name
        conn.execute(
            """
            UPDATE dam_master
               SET catchment_area_km2 = COALESCE(?, catchment_area_km2),
                   design_sediment_m3 = COALESCE(?, design_sediment_m3),
                   manager_name = COALESCE(?, manager_name),
                   total_capacity_m3 = COALESCE(total_capacity_m3, ?),
                   updated_at = ?
             WHERE dam_id = ?
            """,
            (catchment_km2, design_sed_m3, manager_name, total_cap_m3, now, matched),
        )
        return matched

    norm = normalize_dam_name(dam_name_raw)
    rs_clean = nfkc(river_system)
    key_hash = hashlib.sha1(f"{norm}|{rs_clean}".encode("utf-8")).hexdigest()[:8].upper()
    dam_id = f"MLIT_{key_hash}"
    dam_name = nfkc(dam_name_raw)
    if not dam_name.endswith("ダム"):
        dam_name = f"{dam_name}ダム"

    conn.execute(
        """
        INSERT INTO dam_master (
            dam_id, dam_name, dam_name_raw, dam_name_norm,
            river_system, river_name, manager_name,
            catchment_area_km2, total_capacity_m3, design_sediment_m3,
            source_id, data_class, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(dam_id) DO UPDATE SET
            catchment_area_km2 = COALESCE(excluded.catchment_area_km2, dam_master.catchment_area_km2),
            design_sediment_m3 = COALESCE(excluded.design_sediment_m3, dam_master.design_sediment_m3),
            manager_name = COALESCE(excluded.manager_name, dam_master.manager_name),
            updated_at = excluded.updated_at
        """,
        (
            dam_id,
            dam_name,
            dam_name_raw,
            norm,
            river_system,
            river_name,
            manager_name,
            catchment_km2,
            total_cap_m3,
            design_sed_m3,
            source_id,
            DATA_CLASS_TRANSCRIBED,
            now,
        ),
    )
    row = conn.execute(
        "SELECT dam_id, dam_name, dam_name_norm, river_system, river_name, prefecture, total_capacity_m3 "
        "FROM dam_master WHERE dam_id = ?",
        (dam_id,),
    ).fetchone()
    by_norm.setdefault(norm, []).append(row)
    return dam_id


def parse_mlit_sediment_pdf(
    conn: sqlite3.Connection,
    pdf_path: Path,
    source_id: str,
    publication_year: int,
) -> dict:
    """
    Parse one MLIT nationwide dam sedimentation PDF into sediment_data.
    Official MLIT note:
      - <= 2018 (H30): dams surveyed in that fiscal year -> survey_year = publication_year
      - >= 2019 (R01): full list carrying latest survey value as of that FY -> is_latest_carryover = 1
    """
    stats = {"pdf": pdf_path.name, "pub_year": publication_year, "rows_inserted": 0, "rows_skipped": 0, "matched_ksj": 0}
    by_norm, _ = _build_dam_lookup(conn)
    now = utc_now_iso()
    is_carryover = 1 if publication_year >= 2019 else 0
    survey_year = publication_year  # Note: for >=2019 this represents "as of FY"; carryover duplicates flagged in quality.py

    # Clear prior rows from this exact source_id so re-parsing is idempotent
    conn.execute("DELETE FROM sediment_data WHERE source_id = ?", (source_id,))

    batch_rows = []
    with pdfplumber.open(str(pdf_path)) as pdf:
        for page in pdf.pages:
            tables = page.extract_tables()
            for table in tables:
                if not table:
                    continue
                for row in table:
                    if not row or len(row) < 8:
                        continue
                    c0 = nfkc(row[0]).replace("\n", "")
                    if not c0 or "ダム名" in c0 or c0.startswith("※") or c0.startswith("計") or c0.startswith("合計"):
                        continue
                    # Skip unit sub-header rows
                    if "km2" in nfkc(row[4]).lower() or "m3" in nfkc(row[5]).lower():
                        continue

                    dam_name_raw = c0
                    river_system = nfkc(row[1]).replace("\n", "") or None
                    river_name = nfkc(row[2]).replace("\n", "") or None
                    manager_name = nfkc(row[3]).replace("\n", "") or None

                    catchment_km2 = parse_numeric(row[4])
                    total_cap_raw = parse_numeric(row[5])
                    design_sed_raw = parse_numeric(row[6])
                    sed_raw_text = nfkc(row[7]).replace("\n", "")
                    sed_raw = parse_numeric(sed_raw_text)

                    if sed_raw is None:
                        stats["rows_skipped"] += 1
                        continue

                    total_cap_m3, _ = to_m3(total_cap_raw, "千m3") if total_cap_raw is not None else (None, "千m3")
                    design_sed_m3, _ = to_m3(design_sed_raw, "千m3") if design_sed_raw is not None else (None, "千m3")
                    cum_sed_m3, _ = to_m3(sed_raw, "千m3")

                    sed_rate = None
                    if design_sed_m3 is not None and design_sed_m3 > 0 and cum_sed_m3 is not None:
                        sed_rate = round((cum_sed_m3 / design_sed_m3) * 100.0, 2)

                    dam_id = _ensure_dam_exists(
                        conn,
                        by_norm,
                        dam_name_raw,
                        river_system,
                        river_name,
                        manager_name,
                        catchment_km2,
                        total_cap_m3,
                        design_sed_m3,
                        source_id,
                    )
                    if dam_id.startswith("KSJ_"):
                        stats["matched_ksj"] += 1

                    method_note = (
                        "R1以降公表様式（当該年度末時点の最新測量値を掲載）"
                        if is_carryover
                        else "H30以前公表様式（当該年度測量結果）"
                    )
                    batch_rows.append(
                        (
                            dam_id,
                            survey_year,
                            publication_year,
                            is_carryover,
                            None,  # annual_sediment_m3 computed carefully in quality/features with caveats
                            cum_sed_m3,
                            sed_rate,
                            design_sed_m3,
                            total_cap_m3,
                            "千m3",
                            sed_raw_text,
                            method_note,
                            DATA_CLASS_TRANSCRIBED,
                            "OK",
                            None,
                            source_id,
                            now,
                        )
                    )

    conn.executemany(
        """
        INSERT OR IGNORE INTO sediment_data (
            dam_id, survey_year, publication_year, is_latest_carryover,
            annual_sediment_m3, cumulative_sediment_m3, sediment_rate_pct,
            design_sediment_m3, total_capacity_m3, original_unit, original_value_text,
            survey_method_note, data_class, quality_flag, quality_note, source_id, collected_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        batch_rows,
    )
    conn.commit()
    stats["rows_inserted"] = len(batch_rows)
    return stats


def parse_all_registered_mlit_pdfs(conn: sqlite3.Connection) -> List[dict]:
    """Parse every MLIT nationwide sedimentation PDF registered in source_registry."""
    rows = conn.execute(
        """
        SELECT source_id, source_name, local_path, publication_year
          FROM source_registry
         WHERE source_type = 'PDF'
           AND source_url LIKE '%/mizukokudo/river/content/%'
           AND local_path IS NOT NULL
         ORDER BY publication_year ASC
        """
    ).fetchall()
    results = []
    for r in rows:
        path = Path(r["local_path"])
        if not path.exists():
            continue
        pub_year = r["publication_year"] or parse_wareki_year(r["source_name"])
        if not pub_year:
            continue
        res = parse_mlit_sediment_pdf(conn, path, r["source_id"], pub_year)
        results.append(res)
    return results


def parse_mlit_countermeasures_pdf(
    conn: sqlite3.Connection,
    pdf_path: Path = RAW_MLIT_DIR / "taisha_joukyouR6-2.pdf",
    source_url: str = MLIT_DIRECT_TAISHA_URL,
) -> int:
    """Parse MLIT direct dam countermeasure status PDF into operation_data."""
    if not pdf_path.exists():
        return 0
    source_id = make_source_id(source_url)
    now = utc_now_iso()
    by_norm, _ = _build_dam_lookup(conn)

    # Ensure idempotent reload for this source
    conn.execute("DELETE FROM operation_data WHERE source_id = ?", (source_id,))

    doc = pymupdf.open(str(pdf_path))
    full_pages = [p.get_text("text") for p in doc]
    doc.close()

    count = 0
    # Extract sections listing dam names followed by manager parentheses: e.g. 川治ダム（関東地方整備局）
    sections = [
        (2, "1堆砂対策を実施中の53ダム", "2堆砂対策を検討中", "堆砂対策実施中", "計画堆砂量超過に対する対策実施"),
        (2, "2堆砂対策を検討中", "※", "対策検討中", "計画堆砂量超過に対する対策検討中"),
        (4, "1堆砂対策を実施中の20ダム", "1のうち、ダム再生", "洪水調節容量余裕超過・対策実施中", "洪水調節容量内堆砂への対策実施"),
        (4, "1のうち、緊急浚渫推進事業", "※", "緊急浚渫推進事業", "緊急浚渫推進事業による堆砂対策実施"),
    ]
    for page_idx, start_kw, end_kw, op_type, note in sections:
        if page_idx >= len(full_pages):
            continue
        txt = nfkc(full_pages[page_idx])
        s_i = txt.find(start_kw)
        if s_i < 0:
            continue
        sub = txt[s_i + len(start_kw):]
        e_i = sub.find(end_kw)
        if e_i > 0:
            sub = sub[:e_i]
        # Match dam names with manager parenthesis
        for m in re.finditer(r"([^\s、,。\n()]+ダム)(?:川)?\(([^)]+)\)", sub):
            dam_raw = m.group(1)
            mgr = m.group(2)
            # Filter out generic header phrases
            if any(bad in dam_raw for bad in ("超過している", "対象として", "所管", "管理")):
                continue
            dam_id = _match_dam_id(by_norm, dam_raw, None, mgr, None)
            if not dam_id:
                continue
            conn.execute(
                """
                INSERT INTO operation_data (
                    dam_id, year, operation_type, removed_volume_m3,
                    status_note, source_id, data_class, collected_at
                ) VALUES (?, ?, ?, NULL, ?, ?, ?, ?)
                """,
                (dam_id, 2025, op_type, f"{note}（{mgr}）", source_id, DATA_CLASS_TRANSCRIBED, now),
            )
            count += 1
    conn.commit()
    return count
