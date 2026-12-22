"""Polite Open-Meteo ERA5 historical precipitation collector (tagged as estimated reanalysis)."""

from __future__ import annotations

import json
import sqlite3
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from typing import Dict

from .config import (
    DATA_CLASS_ESTIMATED,
    OPEN_METEO_ARCHIVE_URL,
    USER_AGENT,
    WEATHER_MAX_DAMS_PER_RUN,
)
from .db import utc_now_iso
from .utils import make_source_id


def _ensure_open_meteo_source(conn: sqlite3.Connection) -> str:
    source_id = make_source_id(OPEN_METEO_ARCHIVE_URL)
    now = utc_now_iso()
    conn.execute(
        """
        INSERT OR IGNORE INTO source_registry (
            source_id, source_name, publisher, source_url, source_type,
            publication_year, status, first_collected_at, last_checked_at
        ) VALUES (?, ?, ?, ?, ?, ?, 'OK', ?, ?)
        """,
        (
            source_id,
            "Open-Meteo Historical Weather API (ERA5 Reanalysis)",
            "Open-Meteo / Copernicus ERA5 (非商用無料枠)",
            OPEN_METEO_ARCHIVE_URL,
            "API",
            2025,
            now,
            now,
        ),
    )
    conn.commit()
    return source_id


def fetch_dam_precipitation_batch(
    conn: sqlite3.Connection,
    start_year: int = 2012,
    end_year: int = 2024,
    max_dams: int = WEATHER_MAX_DAMS_PER_RUN,
    sleep_sec: float = 0.35,
) -> Dict[str, int]:
    """
    Fetch historical daily precipitation from Open-Meteo ERA5 archive for prioritized dams
    (those with the most sedimentation records and valid lat/lon that are not yet cached).
    Explicitly stores values as data_class='推定値' (reanalysis grid estimate).
    """
    source_id = _ensure_open_meteo_source(conn)
    now = utc_now_iso()

    candidates = conn.execute(
        """
        SELECT dm.dam_id, dm.dam_name, dm.latitude, dm.longitude,
               COUNT(sd.record_id) AS n_obs,
               MAX(sd.sediment_rate_pct) AS max_rate
          FROM dam_master dm
          JOIN sediment_data sd ON sd.dam_id = dm.dam_id
         WHERE dm.latitude IS NOT NULL AND dm.longitude IS NOT NULL
           AND dm.dam_id NOT IN (
               SELECT DISTINCT dam_id FROM rainfall_data WHERE source_id = ?
           )
         GROUP BY dm.dam_id
         ORDER BY n_obs DESC, COALESCE(max_rate, 0) DESC
         LIMIT ?
        """,
        (source_id, max_dams),
    ).fetchall()

    stats = {"candidates": len(candidates), "fetched_dams": 0, "failed_dams": 0, "rows_inserted": 0}
    if not candidates:
        return stats

    # Group into small batches using Open-Meteo comma-separated multi-location queries (up to 10 dams/request)
    batch_size = 10
    for i in range(0, len(candidates), batch_size):
        chunk = candidates[i : i + batch_size]
        lats = ",".join(f"{r['latitude']:.4f}" for r in chunk)
        lons = ",".join(f"{r['longitude']:.4f}" for r in chunk)
        params = urllib.parse.urlencode(
            {
                "latitude": lats,
                "longitude": lons,
                "start_date": f"{start_year}-01-01",
                "end_date": f"{end_year}-12-31",
                "daily": "precipitation_sum",
                "timezone": "Asia/Tokyo",
            }
        )
        url = f"{OPEN_METEO_ARCHIVE_URL}?{params}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=30) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception:
            stats["failed_dams"] += len(chunk)
            time.sleep(2.0)
            continue

        items = payload if isinstance(payload, list) else [payload]
        insert_rows = []
        for dam_row, item in zip(chunk, items):
            daily = item.get("daily", {})
            times = daily.get("time", [])
            precips = daily.get("precipitation_sum", [])
            if not times or not precips:
                stats["failed_dams"] += 1
                continue

            by_year: Dict[int, list[float]] = defaultdict(list)
            for t, p in zip(times, precips):
                if p is None:
                    continue
                yr = int(t[:4])
                by_year[yr].append(float(p))

            for yr, vals in by_year.items():
                if len(vals) < 300:
                    continue
                insert_rows.append(
                    (
                        dam_row["dam_id"],
                        yr,
                        round(sum(vals), 1),
                        round(max(vals), 1),
                        sum(1 for v in vals if v >= 50.0),
                        sum(1 for v in vals if v >= 100.0),
                        source_id,
                        DATA_CLASS_ESTIMATED,
                        now,
                    )
                )
            stats["fetched_dams"] += 1

        if insert_rows:
            conn.executemany(
                """
                INSERT OR IGNORE INTO rainfall_data (
                    dam_id, year, annual_precip_mm, max_daily_precip_mm,
                    heavy_rain_days_50, heavy_rain_days_100,
                    source_id, data_class, collected_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                insert_rows,
            )
            conn.commit()
            stats["rows_inserted"] += len(insert_rows)

        time.sleep(sleep_sec)

    return stats
