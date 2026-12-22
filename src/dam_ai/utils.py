"""Shared text, unit, and Japanese era (wareki) normalization utilities."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import Path
from typing import Optional, Tuple

# Japanese prefectures list for address extraction
PREFECTURES = [
    "北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県",
    "茨城県", "栃木県", "群馬県", "埼玉県", "千葉県", "東京都", "神奈川県",
    "新潟県", "富山県", "石川県", "福井県", "山梨県", "長野県", "岐阜県",
    "静岡県", "愛知県", "三重県", "滋賀県", "京都府", "大阪府", "兵庫県",
    "奈良県", "和歌山県", "鳥取県", "島根県", "岡山県", "広島県", "山口県",
    "徳島県", "香川県", "愛媛県", "高知県", "福岡県", "佐賀県", "長崎県",
    "熊本県", "大分県", "宮崎県", "鹿児島県", "沖縄県",
]


def nfkc(text: Optional[str]) -> str:
    if text is None:
        return ""
    return unicodedata.normalize("NFKC", str(text)).strip()


def normalize_dam_name(name: Optional[str]) -> str:
    """Normalize Japanese dam name for cross-source entity matching."""
    s = nfkc(name)
    s = re.sub(r"[\s\u3000]+", "", s)
    # Remove punctuation parens while preserving distinguishing tokens like 高部/低部/再/第一/第二
    s = s.replace("(", "").replace(")", "")
    # Common trailing label
    if s.endswith("ダム") and len(s) > 2:
        s = s[:-2]
    # Standardize kanji variants occasionally seen in PDFs
    s = s.replace("澤", "沢").replace("ヶ", "ケ").replace("ノ", "の").replace("嶋", "島").replace("奧", "奥")
    return s


def extract_prefecture(address: Optional[str]) -> Optional[str]:
    s = nfkc(address)
    if not s:
        return None
    for pref in PREFECTURES:
        if s.startswith(pref) or pref in s:
            return pref
    # Handle short forms without 県/府/都
    short_map = {p[:-1]: p for p in PREFECTURES if p != "北海道"}
    for short, full in short_map.items():
        if s == short or s.startswith(short):
            return full
    return None


def parse_wareki_year(text: Optional[str]) -> Optional[int]:
    """Convert Japanese era or Western fiscal year text to 4-digit Gregorian year."""
    s = nfkc(text)
    if not s:
        return None

    # Western year e.g. 2024 or 2024年度
    m = re.search(r"(18\d{2}|19\d{2}|20\d{2})", s)
    if m:
        return int(m.group(1))

    # Wareki: 令和 / R, 平成 / H, 昭和 / S, 大正 / T
    m = re.search(r"(令和|R|平成|H|昭和|S|大正|T)\s*(元|\d+)\s*(年度|年)?", s, re.IGNORECASE)
    if m:
        era = m.group(1).upper()
        y_str = m.group(2)
        y = 1 if y_str == "元" else int(y_str)
        if era in ("令和", "R"):
            return 2018 + y
        if era in ("平成", "H"):
            return 1988 + y
        if era in ("昭和", "S"):
            return 1925 + y
        if era in ("大正", "T"):
            return 1911 + y
    return None


def parse_numeric(text: Optional[str]) -> Optional[float]:
    """Parse numeric string tolerating commas, spaces, fullwidth digits, and dash placeholders."""
    if text is None:
        return None
    s = nfkc(text)
    if not s or s in ("-", "－", "―", "—", "−", "N/A", "na", "不明", "…", "※", "*"):
        return None
    # Strip footnotes like ※1 or *
    s = re.sub(r"[※*†‡].*$", "", s).strip()
    s = s.replace(",", "").replace(" ", "").replace("\u3000", "").replace("%", "")
    # Replace minus variants
    s = s.replace("−", "-").replace("‐", "-").replace("－", "-")
    m = re.match(r"^-?\d+(?:\.\d+)?$", s)
    if not m:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def to_m3(value: Optional[float], unit: str) -> Tuple[Optional[float], str]:
    """Convert volume to cubic meters (m3). Returns (value_m3, normalized_unit_label)."""
    if value is None:
        return None, unit
    u = nfkc(unit).lower().replace(" ", "")
    if u in ("m3", "m³", "㎥", "立方メートル", "立米"):
        return value, "m3"
    if u in ("千m3", "千m³", "千㎥", "1000m3", "km3e3", "10^3m3"):
        return value * 1_000.0, "千m3"
    if u in ("万m3", "万m³", "万㎥", "10000m3"):
        return value * 10_000.0, "万m3"
    if u in ("百万m3", "百万m³", "百万㎥", "mcm", "10^6m3"):
        return value * 1_000_000.0, "百万m3"
    raise ValueError(f"Unknown volume unit: {unit!r}")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def make_source_id(url: str) -> str:
    return "src_" + sha256_text(url)[:12]
