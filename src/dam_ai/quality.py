"""Data quality inspection engine and audit logging (never silently overwrites anomalies)."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from typing import Dict, List

from .db import utc_now_iso


def run_quality_checks(conn: sqlite3.Connection, run_id: str) -> Dict[str, int]:
    """
    Validate sediment_data & dam_master records:
      - Never modifies raw cumulative_sediment_m3 values.
      - Flags anomalies / warnings in quality_flag and quality_note.
      - Computes apparent annual_sediment_m3 delta between distinct publication years
        ONLY when values are valid and no design capacity change occurred, while marking
        decreases as WARN (possible dredging/flushing/survey datum change).
      - Logs every finding in quality_logs for full audit traceability.
    """
    now = utc_now_iso()
    counts = defaultdict(int)
    logs: List[tuple] = []

    # Reset flags for this full inspection run
    conn.execute("UPDATE sediment_data SET quality_flag = 'OK', quality_note = NULL, annual_sediment_m3 = NULL")
    conn.execute("DELETE FROM quality_logs WHERE run_id = ?", (run_id,))

    rows = conn.execute(
        """
        SELECT record_id, dam_id, survey_year, publication_year, is_latest_carryover,
               cumulative_sediment_m3, design_sediment_m3, total_capacity_m3, sediment_rate_pct
          FROM sediment_data
         ORDER BY dam_id ASC, publication_year ASC, record_id ASC
        """
    ).fetchall()

    by_dam: Dict[str, List[sqlite3.Row]] = defaultdict(list)
    for r in rows:
        by_dam[r["dam_id"]].append(r)

    updates: List[tuple] = []

    for dam_id, recs in by_dam.items():
        prev = None
        for r in recs:
            rec_id = r["record_id"]
            cum = r["cumulative_sediment_m3"]
            des = r["design_sediment_m3"]
            tot = r["total_capacity_m3"]
            yr = r["publication_year"]

            flags = []
            notes = []
            severity = "INFO"

            # 1. Negative cumulative sediment
            if cum is not None and cum < 0:
                flags.append("ANOMALY")
                notes.append("累積堆砂量が負値")
                logs.append((run_id, now, "sediment_data", str(rec_id), dam_id, "ANOMALY", "NEGATIVE_CUMULATIVE", f"FY{yr} 累積堆砂量が負値 ({cum:,.0f} m3)", str(cum)))
                counts["NEGATIVE_CUMULATIVE"] += 1
                severity = "ANOMALY"

            # 2. Cumulative exceeds total reservoir capacity
            if cum is not None and tot is not None and tot > 0 and cum > tot * 1.05:
                flags.append("ANOMALY")
                ratio = cum / tot
                notes.append(f"総貯水容量超過({ratio:.2f}倍: 測量基準・単位・旧施設確認要)")
                logs.append((run_id, now, "sediment_data", str(rec_id), dam_id, "ANOMALY", "EXCEEDS_TOTAL_CAPACITY", f"FY{yr} 累積堆砂量が総貯水容量の{ratio:.2f}倍", f"{cum}/{tot}"))
                counts["EXCEEDS_TOTAL_CAPACITY"] += 1
                severity = "ANOMALY"

            # 3. Missing/zero design sediment capacity
            if des is None or des <= 0:
                flags.append("WARN")
                notes.append("計画堆砂容量が未設定または0のため堆砂率算出不可")
                counts["NO_DESIGN_CAPACITY"] += 1

            # 4. Very high sediment rate (>= 100% — valid phenomenon in Japan, informational alert!)
            elif cum is not None and cum >= des:
                counts["OVER_DESIGN_CAPACITY"] += 1

            # 5. Cross-year consistency checks
            annual_delta = None
            if prev is not None:
                dy = yr - prev["publication_year"]
                prev_cum = prev["cumulative_sediment_m3"]
                prev_des = prev["design_sediment_m3"]
                prev_tot = prev["total_capacity_m3"]

                # Capacity/design capacity change (e.g., dam raising / redevelopment / datum revision)
                cap_changed = False
                if des and prev_des and abs(des - prev_des) / max(des, prev_des) > 0.10:
                    cap_changed = True
                if tot and prev_tot and abs(tot - prev_tot) / max(tot, prev_tot) > 0.10:
                    cap_changed = True
                if cap_changed:
                    flags.append("WARN")
                    notes.append("総貯水容量または計画堆砂容量が前年比10%超変化（再開発・基準変更の可能性）")
                    logs.append((run_id, now, "sediment_data", str(rec_id), dam_id, "WARN", "CAPACITY_CHANGED", f"FY{prev['publication_year']}→FY{yr} 容量変更検知", f"tot:{prev_tot}->{tot}, des:{prev_des}->{des}"))
                    counts["CAPACITY_CHANGED"] += 1

                if dy > 0 and cum is not None and prev_cum is not None:
                    diff = cum - prev_cum
                    # Exact carryover check (common in R1+ PDFs when survey wasn't conducted that FY)
                    if r["is_latest_carryover"] == 1 and abs(diff) < 1e-6:
                        flags.append("CARRYOVER")
                        notes.append("前年公表値と同一（最新測量値の再掲可能性）")
                        counts["CARRYOVER_UNCHANGED"] += 1
                    elif not cap_changed:
                        rate = diff / dy
                        annual_delta = round(rate, 2)
                        ref_cap = max(des or 0, tot or 0, 100_000.0)
                        if diff < -0.05 * max(prev_cum, 10_000.0) and abs(diff) > 10_000.0:
                            flags.append("WARN")
                            notes.append(f"前年比大幅減少({diff/1000:,.0f}千m3: 排砂・浚渫・掘削または測量基準変更の可能性)")
                            logs.append((run_id, now, "sediment_data", str(rec_id), dam_id, "WARN", "LARGE_DROP", f"FY{prev['publication_year']}→FY{yr} 堆砂量減少 ({diff:,.0f} m3)", str(diff)))
                            counts["LARGE_DROP"] += 1
                        elif rate > 0.5 * ref_cap and abs(diff) > 500_000.0:
                            flags.append("ANOMALY")
                            notes.append(f"異常急増(+{rate/1000:,.0f}千m3/年: 大規模出水または単位・転記異常の可能性)")
                            logs.append((run_id, now, "sediment_data", str(rec_id), dam_id, "ANOMALY", "LARGE_SPIKE", f"FY{prev['publication_year']}→FY{yr} 堆砂量急増 (+{rate:,.0f} m3/yr)", str(rate)))
                            counts["LARGE_SPIKE"] += 1

            # Determine final single flag priority
            if "ANOMALY" in flags:
                final_flag = "ANOMALY"
            elif "WARN" in flags:
                final_flag = "WARN"
            elif "CARRYOVER" in flags:
                final_flag = "CARRYOVER"
            else:
                final_flag = "OK"

            counts[f"FLAG_{final_flag}"] += 1
            note_str = " / ".join(notes) if notes else None
            updates.append((annual_delta, final_flag, note_str, rec_id))
            prev = r

    conn.executemany(
        """
        UPDATE sediment_data
           SET annual_sediment_m3 = ?,
               quality_flag = ?,
               quality_note = ?
         WHERE record_id = ?
        """,
        updates,
    )
    if logs:
        conn.executemany(
            """
            INSERT INTO quality_logs (
                run_id, checked_at, table_name, record_ref, dam_id,
                severity, rule_code, message, raw_value
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            logs,
        )

    # Check dam_master completeness summary
    missing_geo = conn.execute(
        "SELECT COUNT(*) FROM dam_master WHERE latitude IS NULL OR longitude IS NULL"
    ).fetchone()[0]
    counts["MASTER_MISSING_GEO"] = missing_geo
    counts["TOTAL_SEDIMENT_ROWS"] = len(rows)
    counts["TOTAL_DAMS_WITH_SEDIMENT"] = len(by_dam)

    conn.commit()
    return dict(counts)
