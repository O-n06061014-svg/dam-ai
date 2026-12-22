"""Polite, hash-tracked, incremental collector for official public dam datasets."""

from __future__ import annotations

import hashlib
import re
import sqlite3
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from bs4 import BeautifulSoup

from .config import (
    KSJ_W01_URL,
    MAX_RETRIES,
    MLIT_DIRECT_TAISHA_URL,
    MLIT_SEDIMENT_INDEX_URL,
    RAW_KSJ_DIR,
    RAW_MLIT_DIR,
    REQUEST_DELAY_SEC,
    REQUEST_TIMEOUT_SEC,
    USER_AGENT,
)
from .db import utc_now_iso
from .utils import make_source_id, parse_wareki_year, sha256_file


@dataclass
class DiscoveredSource:
    source_name: str
    publisher: str
    url: str
    source_type: str
    publication_year: Optional[int]
    dest_path: Path


def _http_request(url: str, method: str = "GET", extra_headers: Optional[dict] = None):
    headers = {"User-Agent": USER_AGENT}
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, headers=headers, method=method)
    return urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SEC)


def _download_with_retry(
    url: str,
    dest_path: Path,
    existing_etag: Optional[str] = None,
    existing_last_mod: Optional[str] = None,
) -> Tuple[str, Optional[int], Optional[str], Optional[str], Optional[int], Optional[str]]:
    """
    Download URL politely with conditional GET headers and retries.
    Returns: (status, http_status, etag, last_modified, content_length, error_msg)
    status in: 'DOWNLOADED', 'UNCHANGED', 'FAILED', 'REMOVED'
    """
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    headers = {}
    if dest_path.exists():
        if existing_etag:
            headers["If-None-Match"] = existing_etag
        if existing_last_mod:
            headers["If-Modified-Since"] = existing_last_mod

    last_err = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            with _http_request(url, "GET", headers) as resp:
                code = resp.getcode()
                etag = resp.headers.get("ETag")
                last_mod = resp.headers.get("Last-Modified")
                clen_raw = resp.headers.get("Content-Length")
                clen = int(clen_raw) if clen_raw and clen_raw.isdigit() else None
                data = resp.read()
                tmp = dest_path.with_suffix(dest_path.suffix + ".tmp")
                tmp.write_bytes(data)
                tmp.replace(dest_path)
                return ("DOWNLOADED", code, etag, last_mod, len(data), None)
        except urllib.error.HTTPError as e:
            if e.code == 304:
                return ("UNCHANGED", 304, existing_etag, existing_last_mod, dest_path.stat().st_size, None)
            if e.code in (404, 410):
                return ("REMOVED", e.code, None, None, None, f"HTTP {e.code}")
            last_err = f"HTTP {e.code}: {e.reason}"
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
        if attempt < MAX_RETRIES:
            time.sleep(REQUEST_DELAY_SEC * (2 ** (attempt - 1)))
    return ("FAILED", None, None, None, None, last_err)


def upsert_source_registry(
    conn: sqlite3.Connection,
    disc: DiscoveredSource,
    status: str,
    http_status: Optional[int],
    etag: Optional[str],
    last_modified: Optional[str],
    content_length: Optional[int],
    error_message: Optional[str] = None,
) -> str:
    source_id = make_source_id(disc.url)
    now = utc_now_iso()
    local_rel = str(disc.dest_path) if disc.dest_path.exists() else None
    sha = sha256_file(disc.dest_path) if disc.dest_path.exists() else None

    row = conn.execute(
        "SELECT source_id, sha256, retry_count FROM source_registry WHERE source_id = ?",
        (source_id,),
    ).fetchone()

    if row is None:
        conn.execute(
            """
            INSERT INTO source_registry (
                source_id, source_name, publisher, source_url, source_type,
                publication_year, local_path, sha256, etag, last_modified,
                content_length, http_status, status, error_message, retry_count,
                first_collected_at, last_checked_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source_id,
                disc.source_name,
                disc.publisher,
                disc.url,
                disc.source_type,
                disc.publication_year,
                local_rel,
                sha,
                etag,
                last_modified,
                content_length,
                http_status,
                status,
                error_message,
                1 if status == "FAILED" else 0,
                now,
                now,
            ),
        )
    else:
        prev_sha = row["sha256"]
        retry_cnt = (row["retry_count"] + 1) if status == "FAILED" else 0
        final_status = status
        if status == "OK" and prev_sha and sha and prev_sha != sha:
            final_status = "UPDATED"
        conn.execute(
            """
            UPDATE source_registry
               SET source_name = ?,
                   publication_year = COALESCE(?, publication_year),
                   local_path = COALESCE(?, local_path),
                   sha256 = COALESCE(?, sha256),
                   etag = COALESCE(?, etag),
                   last_modified = COALESCE(?, last_modified),
                   content_length = COALESCE(?, content_length),
                   http_status = ?,
                   status = ?,
                   error_message = ?,
                   retry_count = ?,
                   last_checked_at = ?
             WHERE source_id = ?
            """,
            (
                disc.source_name,
                disc.publication_year,
                local_rel,
                sha,
                etag,
                last_modified,
                content_length,
                http_status,
                final_status,
                error_message,
                retry_cnt,
                now,
                source_id,
            ),
        )
    conn.commit()
    return source_id


def discover_mlit_sediment_pdfs(index_url: str = MLIT_SEDIMENT_INDEX_URL) -> List[DiscoveredSource]:
    """Scrape the official MLIT dam sedimentation index page for PDF links."""
    sources: List[DiscoveredSource] = []
    with _http_request(index_url, "GET") as resp:
        html = resp.read().decode("utf-8", errors="replace")
    soup = BeautifulSoup(html, "lxml")
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href.lower().endswith(".pdf"):
            continue
        if "/mizukokudo/river/content/" not in href:
            continue
        label = a.get_text(" ", strip=True)
        if "堆砂" not in label:
            continue
        url = href if href.startswith("http") else f"https://www.mlit.go.jp{href}"
        pub_year = parse_wareki_year(label)
        fname = url.split("/")[-1]
        sources.append(
            DiscoveredSource(
                source_name=label,
                publisher="国土交通省 水管理・国土保全局",
                url=url,
                source_type="PDF",
                publication_year=pub_year,
                dest_path=RAW_MLIT_DIR / fname,
            )
        )
    return sources


def collect_all_sources(
    conn: sqlite3.Connection,
    skip_existing_local: bool = True,
    check_remote_index: bool = True,
) -> dict:
    """
    Collect KSJ master zip, MLIT nationwide sedimentation PDFs, and MLIT countermeasure PDF.
    Respects existing local files and tracks SHA256 hashes for differential updates.
    """
    summary = {"discovered": 0, "downloaded": 0, "unchanged": 0, "failed": 0, "removed": 0, "new_or_updated": []}

    targets: List[DiscoveredSource] = [
        DiscoveredSource(
            source_name="国土数値情報 ダムデータ (W01-14)",
            publisher="国土交通省 国土数値情報",
            url=KSJ_W01_URL,
            source_type="GML_ZIP",
            publication_year=2015,
            dest_path=RAW_KSJ_DIR / "W01-14_GML.zip",
        ),
        DiscoveredSource(
            source_name="国土交通省所管ダムの堆砂状況について (R6-2)",
            publisher="国土交通省 水管理・国土保全局",
            url=MLIT_DIRECT_TAISHA_URL,
            source_type="PDF",
            publication_year=2024,
            dest_path=RAW_MLIT_DIR / "taisha_joukyouR6-2.pdf",
        ),
    ]

    if check_remote_index:
        try:
            mlit_pdfs = discover_mlit_sediment_pdfs()
            targets.extend(mlit_pdfs)
        except Exception as e:
            summary["failed"] += 1
            summary["index_error"] = f"{type(e).__name__}: {e}"
            # Fall back to any cached manifest.json if offline
            manifest_path = RAW_MLIT_DIR / "manifest.json"
            if manifest_path.exists():
                import json

                for item in json.loads(manifest_path.read_text(encoding="utf-8")):
                    targets.append(
                        DiscoveredSource(
                            source_name=item["label"],
                            publisher="国土交通省 水管理・国土保全局",
                            url=item["url"],
                            source_type="PDF",
                            publication_year=parse_wareki_year(item["label"]),
                            dest_path=RAW_MLIT_DIR / item["file"],
                        )
                    )
    else:
        manifest_path = RAW_MLIT_DIR / "manifest.json"
        if manifest_path.exists():
            import json

            for item in json.loads(manifest_path.read_text(encoding="utf-8")):
                targets.append(
                    DiscoveredSource(
                        source_name=item["label"],
                        publisher="国土交通省 水管理・国土保全局",
                        url=item["url"],
                        source_type="PDF",
                        publication_year=parse_wareki_year(item["label"]),
                        dest_path=RAW_MLIT_DIR / item["file"],
                    )
                )

    summary["discovered"] = len(targets)

    # Deduplicate by URL
    seen = set()
    uniq_targets = []
    for t in targets:
        if t.url not in seen:
            seen.add(t.url)
            uniq_targets.append(t)

    for disc in uniq_targets:
        source_id = make_source_id(disc.url)
        existing = conn.execute(
            "SELECT sha256, etag, last_modified FROM source_registry WHERE source_id = ?",
            (source_id,),
        ).fetchone()

        if skip_existing_local and disc.dest_path.exists() and disc.dest_path.stat().st_size > 0:
            # Register already-downloaded raw file without hammering remote server
            prev_sha = existing["sha256"] if existing else None
            cur_sha = sha256_file(disc.dest_path)
            st = "OK" if (prev_sha is None or prev_sha == cur_sha) else "UPDATED"
            upsert_source_registry(
                conn,
                disc,
                status=st,
                http_status=200,
                etag=existing["etag"] if existing else None,
                last_modified=existing["last_modified"] if existing else None,
                content_length=disc.dest_path.stat().st_size,
            )
            summary["unchanged"] += 1
            if prev_sha is None or prev_sha != cur_sha:
                summary["new_or_updated"].append(disc.url)
            continue

        dl_status, http_code, etag, last_mod, clen, err = _download_with_retry(
            disc.url,
            disc.dest_path,
            existing_etag=existing["etag"] if existing else None,
            existing_last_mod=existing["last_modified"] if existing else None,
        )
        if dl_status == "DOWNLOADED":
            upsert_source_registry(conn, disc, "OK", http_code, etag, last_mod, clen)
            summary["downloaded"] += 1
            summary["new_or_updated"].append(disc.url)
            time.sleep(REQUEST_DELAY_SEC)
        elif dl_status == "UNCHANGED":
            upsert_source_registry(conn, disc, "OK", http_code, etag, last_mod, clen)
            summary["unchanged"] += 1
        elif dl_status == "REMOVED":
            upsert_source_registry(conn, disc, "REMOVED", http_code, None, None, None, err)
            summary["removed"] += 1
        else:
            upsert_source_registry(conn, disc, "FAILED", http_code, None, None, None, err)
            summary["failed"] += 1

    return summary
