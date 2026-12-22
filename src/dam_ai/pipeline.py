"""Resumable autonomous pipeline orchestrator for DAM-AI."""

from __future__ import annotations

import argparse
import json
import sys
import traceback
import uuid
from pathlib import Path
from typing import Optional

from .collector import collect_all_sources
from .config import DB_PATH, ensure_dirs
from .db import backup_db, init_db, restore_db, utc_now_iso
from .exporter import export_dashboard_and_report
from .modeling import generate_forecasts, train_and_evaluate_all
from .parser_ksj import parse_and_load_ksj_w01
from .parser_mlit_pdf import parse_all_registered_mlit_pdfs, parse_mlit_countermeasures_pdf
from .quality import run_quality_checks
from .weather import fetch_dam_precipitation_batch


def _record_run(
    conn,
    run_id: str,
    mode: str,
    status: str,
    last_step: Optional[str] = None,
    summary: Optional[dict] = None,
    error_msg: Optional[str] = None,
) -> None:
    now = utc_now_iso()
    existing = conn.execute("SELECT run_id FROM pipeline_runs WHERE run_id = ?", (run_id,)).fetchone()
    if existing is None:
        conn.execute(
            """
            INSERT INTO pipeline_runs (
                run_id, started_at, mode, status, last_completed_step, summary_json, error_message
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (run_id, now, mode, status, last_step, json.dumps(summary or {}, ensure_ascii=False), error_msg),
        )
    else:
        finished = now if status in ("COMPLETED", "FAILED") else None
        conn.execute(
            """
            UPDATE pipeline_runs
               SET status = ?,
                   finished_at = COALESCE(?, finished_at),
                   last_completed_step = COALESCE(?, last_completed_step),
                   summary_json = ?,
                   error_message = ?
             WHERE run_id = ?
            """,
            (status, finished, last_step, json.dumps(summary or {}, ensure_ascii=False), error_msg, run_id),
        )
    conn.commit()


def run_pipeline(
    mode: str = "full",
    skip_existing_local: bool = True,
    check_remote_index: bool = True,
    fetch_weather: bool = False,
    weather_max_dams: int = 120,
    resume_run_id: Optional[str] = None,
) -> dict:
    ensure_dirs()
    run_id = resume_run_id or f"run_{utc_now_iso().replace(':', '').replace('-', '')}_{uuid.uuid4().hex[:6]}"
    conn = init_db()
    summary: dict = {"run_id": run_id, "mode": mode}

    # Check backup before mutating pipeline
    backup_path = backup_db(DB_PATH) if DB_PATH.exists() and DB_PATH.stat().st_size > 0 else None
    if backup_path:
        summary["backup_before"] = str(backup_path)

    _record_run(conn, run_id, mode, "RUNNING", None, summary)

    try:
        if mode in ("check", "collect", "full"):
            c_sum = collect_all_sources(
                conn,
                skip_existing_local=skip_existing_local if mode != "check" else False,
                check_remote_index=check_remote_index,
            )
            summary["collect"] = c_sum
            _record_run(conn, run_id, mode, "RUNNING", "collect", summary)
            if mode == "check":
                _record_run(conn, run_id, mode, "COMPLETED", "check", summary)
                return summary

        if mode in ("parse", "full"):
            n_ksj = parse_and_load_ksj_w01(conn)
            pdf_stats = parse_all_registered_mlit_pdfs(conn)
            n_ops = parse_mlit_countermeasures_pdf(conn)
            q_sum = run_quality_checks(conn, run_id)
            summary["parse"] = {"ksj_dams": n_ksj, "pdfs": pdf_stats, "operation_rows": n_ops}
            summary["quality"] = q_sum
            _record_run(conn, run_id, mode, "RUNNING", "parse_and_quality", summary)

        if mode == "weather" or (mode == "full" and fetch_weather):
            w_sum = fetch_dam_precipitation_batch(conn, max_dams=weather_max_dams)
            summary["weather"] = w_sum
            _record_run(conn, run_id, mode, "RUNNING", "weather", summary)

        if mode in ("train", "full"):
            t_sum = train_and_evaluate_all(conn)
            f_sum = generate_forecasts(conn, model_id=t_sum.get("adopted_model_id"))
            summary["train"] = t_sum
            summary["forecast"] = f_sum
            _record_run(conn, run_id, mode, "RUNNING", "train_and_forecast", summary)

        if mode in ("export", "full"):
            e_sum = export_dashboard_and_report(conn, summary)
            summary["export"] = e_sum
            _record_run(conn, run_id, mode, "RUNNING", "export", summary)

        # Post-run clean backup
        after_backup = backup_db(DB_PATH)
        if after_backup:
            summary["backup_after"] = str(after_backup)

        _record_run(conn, run_id, mode, "COMPLETED", "done", summary)
        return summary

    except Exception as e:
        tb = traceback.format_exc()
        summary["error"] = f"{type(e).__name__}: {e}"
        _record_run(conn, run_id, mode, "FAILED", None, summary, error_msg=tb[-1500:])
        # Restore backup only if DB appears corrupted; keep valid previous snapshot safe
        try:
            conn.execute("SELECT COUNT(*) FROM dam_master").fetchone()
        except Exception:
            if backup_path and Path(backup_path).exists():
                conn.close()
                restore_db(Path(backup_path), DB_PATH)
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description="DAM-AI autonomous pipeline")
    parser.add_argument(
        "--mode",
        choices=["check", "collect", "parse", "weather", "train", "export", "full"],
        default="full",
    )
    parser.add_argument("--no-remote-index", action="store_true")
    parser.add_argument("--force-redownload", action="store_true")
    parser.add_argument("--fetch-weather", action="store_true")
    parser.add_argument("--weather-max-dams", type=int, default=120)
    args = parser.parse_args()

    res = run_pipeline(
        mode=args.mode,
        skip_existing_local=not args.force_redownload,
        check_remote_index=not args.no_remote_index,
        fetch_weather=args.fetch_weather,
        weather_max_dams=args.weather_max_dams,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    sys.exit(0)


if __name__ == "__main__":
    main()
