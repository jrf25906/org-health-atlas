#!/usr/bin/env python3
"""
Org-Health Atlas — Stage 3 Layer 2F: Quarterly DOL OFLC H-1B/LCA Wage & Hub-Shift Tracker

Streams official U.S. Department of Labor OFLC LCA Disclosure Excel files (FY2025 Q1 vs FY2026 Q1,
same-quarter YoY by DOL decision date) using Python stdlib only (zipfile + ElementTree.iterparse).

Strictly enforces:
  - Hard-fail schema check if any required DOL column header is missing
  - CASE_STATUS == 'Certified' (excludes 'Certified - Withdrawn', 'Withdrawn', 'Denied')
  - VISA_CLASS == 'H-1B'
  - Exact normalized corporate-entity allowlist (captures real subsidiaries like NIKE USA / NIKE Retail
    Services / NIKE IHM / Apple Payments Services / Netflix Global while excluding lookalikes like
    Audible Magic Corporation and third-party staffing/consulting firms)
  - Exact unrounded HQ-state share shift (primary listed worksite; non-US HQ cleanly null)
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import statistics
import sys
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ingest_warn import rebuild_atlas_json
from roster_config import resolve_roster

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "pipeline" / "schema.sql"
CACHE_DOL = ROOT / "data" / "cache_dol"
USER_AGENT = "OrgHealthAtlas/1.0 (research@orghealthatlas.local)"

PRIOR_QUARTER = "FY2025 Q1"
LATEST_QUARTER = "FY2026 Q1"
PRIOR_URL = "https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/LCA_Disclosure_Data_FY2025_Q1.xlsx"
LATEST_URL = "https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/LCA_Disclosure_Data_FY2026_Q1.xlsx"

EXCEL_EPOCH = date(1899, 12, 30)

# Exact normalized corporate-entity patterns (applied AFTER normalize_employer_name strips punctuation).
# Every pattern targets confirmed primary corporate & operating subsidiaries and rejects lookalikes.
DOL_EMPLOYER_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    "amzn": [
        re.compile(r"^AMAZON COM(?:\s+SERVICES|\s+INC|\s+DEDC|\s+KYDC|\s+NVDC|\s+IND|\s+AZDC|\s+SALES)?(?:\s+(?:LLC|INC|CORP))?$"),
        re.compile(r"^AMAZON WEB SERVICES(?:\s+(?:INC|LLC))?$"),
        re.compile(r"^AMAZON DATA SERVICES(?:\s+(?:INC|LLC))?$"),
        re.compile(r"^AMAZON DEVELOPMENT CENTER(?:\s+U\s+S)?(?:\s+(?:INC|LLC))?$"),
        re.compile(r"^AMAZON CORPORATE\s+(?:LLC|INC)$"),
        re.compile(r"^AMAZON RETAIL\s+(?:LLC|INC)$"),
        re.compile(r"^AMAZON ADVERTISING\s+(?:LLC|INC)$"),
        re.compile(r"^AMAZON PAYMENTS\s+(?:INC|LLC)$"),
        re.compile(r"^AMAZON STUDIOS\s+(?:LLC|INC)$"),
        re.compile(r"^AMAZON PHARMACY\s+(?:INC|LLC)$"),
        re.compile(r"^AMAZON DIGITAL SERVICES\s+(?:LLC|INC)$"),
        re.compile(r"^AMAZON MEDIA GROUP\s+(?:LLC|INC)$"),
        re.compile(r"^AMAZON FULFILLMENT SERVICES\s+(?:INC|LLC)$"),
        re.compile(r"^AMAZON ROBOTICS\s+(?:LLC|INC)$"),
        re.compile(r"^AMAZON FRESH\s+(?:LLC|INC)$"),
        re.compile(r"^AMAZON LOGISTICS\s+(?:INC|LLC)$"),
        re.compile(r"^ZOOX\s+(?:INC|LLC)$"),
        re.compile(r"^AUDIBLE\s+(?:INC|LLC)$"),
        re.compile(r"^TWITCH INTERACTIVE\s+(?:INC|LLC)$"),
        re.compile(r"^WHOLE FOODS MARKET(?:\s+SERVICES|\s+GROUP)?(?:\s+(?:INC|LLC))?$"),
        re.compile(r"^A9 COM\s+(?:INC|LLC)$"),
        re.compile(r"^RING\s+LLC$"),
        re.compile(r"^ONE MEDICAL\b"),
    ],
    "meta": [
        re.compile(r"^META PLATFORMS(?:\s+TECHNOLOGIES)?(?:\s+(?:INC|LLC))?$"),
        re.compile(r"^FACEBOOK\s+(?:INC|LLC)$"),
        re.compile(r"^INSTAGRAM\s+(?:LLC|INC)$"),
        re.compile(r"^WHATSAPP(?:\s+(?:INC|LLC))?$"),
    ],
    "msft": [
        re.compile(r"^MICROSOFT CORPORATION$"),
        re.compile(r"^MICROSOFT\s+(?:INC|CORP|LLC)$"),
        re.compile(r"^LINKEDIN CORPORATION$"),
        re.compile(r"^GITHUB\s+(?:INC|LLC)$"),
        re.compile(r"^NUANCE COMMUNICATIONS\s+(?:INC|LLC)$"),
        re.compile(r"^ACTIVISION BLIZZARD(?:\s+MEDIA)?\s+(?:INC|LLC)$"),
        re.compile(r"^BLIZZARD ENTERTAINMENT\s+(?:INC|LLC)$"),
    ],
    "aapl": [
        re.compile(r"^APPLE INC$"),
        re.compile(r"^APPLE COMPUTER\s+(?:INC|LLC)$"),
        re.compile(r"^APPLE PAYMENTS SERVICES\s+(?:LLC|INC)$"),
        re.compile(r"^BEATS ELECTRONICS\s+(?:LLC|INC)$"),
    ],
    "googl": [
        re.compile(r"^GOOGLE LLC$"),
        re.compile(r"^GOOGLE INC$"),
        re.compile(r"^ALPHABET INC$"),
        re.compile(r"^WAYMO LLC$"),
        re.compile(r"^YOUTUBE LLC$"),
        re.compile(r"^VERILY LIFE SCIENCES\s+(?:LLC|INC)$"),
        re.compile(r"^WING AVIATION\s+(?:LLC|INC)$"),
        re.compile(r"^FITBIT\s+(?:LLC|INC)$"),
    ],
    "nvda": [
        re.compile(r"^NVIDIA CORPORATION$"),
        re.compile(r"^NVIDIA\s+(?:INC|CORP|LLC)$"),
        re.compile(r"^MELLANOX TECHNOLOGIES\s+(?:INC|LLC)$"),
    ],
    "crm": [
        re.compile(r"^SALESFORCE(?:\s+COM)?\s+(?:INC|LLC|CORP)$"),
        re.compile(r"^TABLEAU SOFTWARE\s+(?:LLC|INC)$"),
        re.compile(r"^MULESOFT\s+(?:LLC|INC)$"),
        re.compile(r"^SLACK TECHNOLOGIES\s+(?:LLC|INC)$"),
    ],
    "adbe": [
        re.compile(r"^ADOBE INC$"),
        re.compile(r"^ADOBE SYSTEMS\s+(?:INC|INCORPORATED)$"),
    ],
    "nflx": [
        re.compile(r"^NETFLIX INC$"),
        re.compile(r"^NETFLIX STUDIOS\s+(?:LLC|INC)$"),
        re.compile(r"^NETFLIX SERVICES\s+(?:INC|LLC)$"),
        re.compile(r"^NETFLIX GLOBAL\s+(?:LLC|INC)$"),
    ],
    "nke": [
        re.compile(r"^NIKE INC$"),
        re.compile(r"^NIKE USA\s+(?:INC|LLC)$"),
        re.compile(r"^NIKE RETAIL SERVICES\s+(?:INC|LLC)$"),
        re.compile(r"^NIKE IHM\s+(?:INC|LLC)$"),
        re.compile(r"^CONVERSE INC$"),
    ],
    "sbux": [
        re.compile(r"^STARBUCKS CORPORATION$"),
        re.compile(r"^STARBUCKS COFFEE COMPANY$"),
    ],
    "lulu": [
        re.compile(r"^LULULEMON USA\s+(?:INC|LLC)$"),
        re.compile(r"^LULULEMON ATHLETICA(?:\s+USA)?(?:\s+(?:INC|LLC))?$"),
    ],
    "tgt": [
        re.compile(r"^TARGET CORPORATION$"),
        re.compile(r"^TARGET ENTERPRISE\s+(?:INC|LLC)$"),
        re.compile(r"^SHIPT INC$"),
    ],
    "wmt": [
        re.compile(r"^WAL[\s-]?MART ASSOCIATES\s+(?:INC|LLC)$"),
        re.compile(r"^WALMART INC$"),
        re.compile(r"^WAL[\s-]?MART STORES(?:\s+EAST|\s+TEXAS)?\s+(?:INC|LP|LLC)$"),
        re.compile(r"^WALMART APOLLO\s+(?:LLC|INC)$"),
        re.compile(r"^SAM S WEST\s+(?:INC|LLC)$"),
    ],
    "cost": [
        re.compile(r"^COSTCO WHOLESALE\s+(?:CORPORATION|CORP|INC)$"),
    ],
    "hd": [
        re.compile(r"^(?:THE\s+)?HOME DEPOT(?:\s+USA|\s+MANAGEMENT COMPANY|\s+PRODUCT AUTHORITY)?\s+(?:INC|LLC|CORP)$"),
        re.compile(r"^HD SUPPLY\s+(?:INC|LLC|FACILITIES MAINTENANCE LTD)$"),
    ],
    "gap": [
        re.compile(r"^(?:THE\s+)?GAP INC$"),
        re.compile(r"^OLD NAVY\s+(?:LLC|INC)$"),
        re.compile(r"^BANANA REPUBLIC\s+(?:LLC|INC)$"),
        re.compile(r"^ATHLETA\s+(?:INC|LLC)$"),
    ],
    "uaa": [
        re.compile(r"^UNDER ARMOUR\s+(?:INC|RETAIL\s+LLC)$"),
    ],
    "vfc": [
        re.compile(r"^VF CORPORATION$"),
        re.compile(r"^VF OUTDOOR\s+(?:LLC|INC)$"),
        re.compile(r"^VF SERVICES\s+(?:LLC|INC)$"),
        re.compile(r"^THE NORTH FACE\s+(?:APPAREL CORP|INC|LLC)$"),
        re.compile(r"^VANS INC$"),
        re.compile(r"^TIMBERLAND\s+(?:LLC|INC)$"),
    ],
    "gm": [
        re.compile(r"^GENERAL MOTORS(?:\s+LLC|\s+COMPANY|\s+HOLDINGS\s+LLC|\s+FINANCIAL\s+COMPANY\s+INC)?$"),
        re.compile(r"^GM FINANCIAL\s+(?:INC|LLC)$"),
        re.compile(r"^CRUISE LLC$"),
    ],
    "f": [
        re.compile(r"^FORD MOTOR COMPANY$"),
        re.compile(r"^FORD MOTOR CREDIT\s+(?:COMPANY\s+LLC|LLC|INC)$"),
        re.compile(r"^FORD SMART MOBILITY\s+(?:LLC|INC)$"),
        re.compile(r"^FORD NEXT\s+(?:LLC|INC)$"),
    ],
    "tsla": [
        re.compile(r"^TESLA INC$"),
        re.compile(r"^TESLA MOTORS\s+(?:INC|LLC)$"),
        re.compile(r"^TESLA ENERGY\s+(?:OPERATIONS\s+INC|LLC|INC)$"),
    ],
    "rivn": [
        re.compile(r"^RIVIAN AUTOMOTIVE\s+(?:LLC|INC)$"),
        re.compile(r"^RIVIAN LLC$"),
    ],
    "lcid": [
        re.compile(r"^LUCID USA\s+(?:INC|LLC)$"),
        re.compile(r"^LUCID GROUP(?:\s+USA)?\s+(?:INC|LLC)$"),
        re.compile(r"^ATIEVA\s+(?:INC|USA\s+INC)$"),
    ],
    "uber": [
        re.compile(r"^UBER TECHNOLOGIES\s+(?:INC|LLC)$"),
        re.compile(r"^UBER FREIGHT(?:\s+US)?\s+(?:LLC|INC)$"),
        re.compile(r"^POSTMATES\s+(?:LLC|INC)$"),
    ],
}

STAFFING_EXCLUDE_RE = re.compile(
    r"\b(?:STAFFING|RECRUITING|CONSULTING|OUTSOURCING|SOLUTIONS\s+LLC|TEMP\s+SERVICES|MAGIC)\b",
    flags=re.I,
)

WAGE_MULTIPLIERS = {
    "year": 1.0,
    "month": 12.0,
    "bi-weekly": 26.0,
    "week": 52.0,
    "hour": 2080.0,
}

US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA",
    "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
    "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT",
    "VA", "WA", "WV", "WI", "WY", "DC", "PR",
}
US_STATE_RE = re.compile(r"^[A-Z]{2}$")

REQUIRED_DOL_COLUMNS = {
    "CASE_STATUS",
    "DECISION_DATE",
    "VISA_CLASS",
    "FULL_TIME_POSITION",
    "TOTAL_WORKER_POSITIONS",
    "EMPLOYER_NAME",
    "WORKSITE_STATE",
    "WAGE_RATE_OF_PAY_FROM",
    "WAGE_UNIT_OF_PAY",
}


def normalize_employer_name(name: str) -> str:
    cleaned = re.sub(r"[,.;:'\"()\-]+", " ", (name or "").upper())
    return re.sub(r"\s+", " ", cleaned).strip()


def match_dol_employer(raw_name: str, allowed_ids: set[str]) -> str | None:
    norm = normalize_employer_name(raw_name)
    if not norm or STAFFING_EXCLUDE_RE.search(norm):
        return None
    for cid, patterns in DOL_EMPLOYER_PATTERNS.items():
        if cid not in allowed_ids:
            continue
        for pat in patterns:
            if pat.match(norm):
                return cid
    return None


def annualize_wage(raw_from: str, raw_unit: str) -> float | None:
    try:
        val = float(str(raw_from or "").replace(",", "").replace("$", "").strip())
    except ValueError:
        return None
    if val <= 0:
        return None
    unit = (raw_unit or "").strip().lower()
    mult = WAGE_MULTIPLIERS.get(unit)
    if mult is None:
        return None
    annual = val * mult
    if 30_000 <= annual <= 2_000_000:
        return annual
    return None


def excel_serial_to_iso(raw_val: str) -> str | None:
    if not raw_val:
        return None
    s = str(raw_val).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return s[:10]
    try:
        n = int(float(s))
        if 40000 <= n <= 55000:
            return (EXCEL_EPOCH + timedelta(days=n)).isoformat()
    except ValueError:
        return None
    return None


def extract_hq_state(hq_location: str) -> str:
    m = re.search(r",\s*([A-Z]{2})\b", (hq_location or "").upper())
    return m.group(1) if m else "US"


def download_dol_file(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 1_000_000:
        return dest
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    tmp = dest.with_suffix(".xlsx.tmp")
    with urllib.request.urlopen(req, timeout=180) as resp, tmp.open("wb") as out:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
    tmp.replace(dest)
    return dest


def parse_dol_xlsx(xlsx_path: Path, allowed_ids: set[str]) -> tuple[dict[str, dict], str]:
    """
    Stream-parse an official DOL OFLC LCA .xlsx file with zero third-party deps.
    Raises ValueError if any required DOL column header is missing.
    """
    with zipfile.ZipFile(xlsx_path) as zf:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            with zf.open("xl/sharedStrings.xml") as ss_fp:
                for _, el in ET.iterparse(ss_fp, events=("end",)):
                    if el.tag.endswith("}si"):
                        shared_strings.append("".join(el.itertext()))
                        el.clear()

        ns_v = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v"
        ns_is = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}is"
        optional_cols = {"TOTAL_WORKSITE_LOCATIONS"}
        wanted_cols = REQUIRED_DOL_COLUMNS | optional_cols

        col_to_name: dict[str, str] = {}
        stats: dict[str, dict] = {
            cid: {
                "certified_lcas": 0,
                "worker_positions": 0,
                "multi_worksite_lcas": 0,
                "wages": [],
                "states": Counter(),
                "entities": Counter(),
            }
            for cid in allowed_ids
        }
        min_dec: str | None = None
        max_dec: str | None = None
        row_idx = 0
        cur_row: dict[str, str] = {}
        wanted_letters: set[str] = set()

        with zf.open("xl/worksheets/sheet1.xml") as sheet_fp:
            for _, el in ET.iterparse(sheet_fp, events=("end",)):
                tag = el.tag.rsplit("}", 1)[-1]
                if tag == "c":
                    ref = el.attrib.get("r", "")
                    col = "".join(ch for ch in ref if ch.isalpha())
                    if row_idx > 0 and col not in wanted_letters:
                        continue
                    t = el.attrib.get("t")
                    if t == "inlineStr":
                        is_el = el.find(ns_is)
                        val = "".join(is_el.itertext()) if is_el is not None else ""
                    else:
                        v_el = el.find(ns_v)
                        val = v_el.text if v_el is not None else ""
                        if t == "s" and val.isdigit():
                            val = shared_strings[int(val)]
                    cur_row[col] = val
                elif tag == "row":
                    if row_idx == 0:
                        for col_letter, hdr in cur_row.items():
                            h_clean = hdr.strip().upper()
                            if h_clean in wanted_cols:
                                col_to_name[col_letter] = h_clean
                                wanted_letters.add(col_letter)
                        missing_cols = REQUIRED_DOL_COLUMNS - set(col_to_name.values())
                        if missing_cols:
                            raise ValueError(
                                f"DOL workbook {xlsx_path.name} missing required column(s): {sorted(missing_cols)}"
                            )
                    else:
                        rec = {col_to_name[k]: v for k, v in cur_row.items() if k in col_to_name}
                        dec_iso = excel_serial_to_iso(rec.get("DECISION_DATE", ""))
                        if dec_iso:
                            if min_dec is None or dec_iso < min_dec:
                                min_dec = dec_iso
                            if max_dec is None or dec_iso > max_dec:
                                max_dec = dec_iso

                        if (
                            rec.get("CASE_STATUS", "").strip().lower() == "certified"
                            and rec.get("VISA_CLASS", "").strip().upper() == "H-1B"
                        ):
                            emp_raw = rec.get("EMPLOYER_NAME", "").strip()
                            cid = match_dol_employer(emp_raw, allowed_ids)
                            if cid is not None:
                                st = stats[cid]
                                st["certified_lcas"] += 1
                                try:
                                    w_pos = max(1, int(float(rec.get("TOTAL_WORKER_POSITIONS") or 1)))
                                except ValueError:
                                    w_pos = 1
                                st["worker_positions"] += w_pos
                                try:
                                    if int(float(rec.get("TOTAL_WORKSITE_LOCATIONS") or 1)) > 1:
                                        st["multi_worksite_lcas"] += 1
                                except ValueError:
                                    pass
                                st["entities"][emp_raw] += 1
                                ws = rec.get("WORKSITE_STATE", "").strip().upper()
                                if US_STATE_RE.match(ws):
                                    st["states"][ws] += 1
                                if rec.get("FULL_TIME_POSITION", "Y").strip().upper() != "N":
                                    ann = annualize_wage(
                                        rec.get("WAGE_RATE_OF_PAY_FROM", ""),
                                        rec.get("WAGE_UNIT_OF_PAY", ""),
                                    )
                                    if ann is not None:
                                        st["wages"].append(ann)
                    cur_row = {}
                    row_idx += 1
                    el.clear()

    if row_idx == 0 or not col_to_name:
        raise ValueError(f"DOL workbook {xlsx_path.name} contains no header row")
    date_range = f"{min_dec}..{max_dec}" if min_dec and max_dec else "unknown"
    return stats, date_range


def _top_states(counter: Counter, total: int, limit: int = 5) -> list[dict]:
    if total <= 0:
        return []
    # Sort deterministically by (-count, state) so tied hubs stay stable
    ordered = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return [
        {"state": st, "count": cnt, "share_pct": round((cnt / total) * 100.0, 1)}
        for st, cnt in ordered
    ]


def run_dol_lca_ingestion(roster_arg: str | None = None, export: bool = True) -> None:
    ctx = resolve_roster(roster_arg)
    allowed_ids = {c["id"] for c in ctx.companies}
    hq_by_id = {c["id"]: extract_hq_state(c["hq_location"]) for c in ctx.companies}

    prior_path = download_dol_file(PRIOR_URL, CACHE_DOL / "LCA_Disclosure_Data_FY2025_Q1.xlsx")
    latest_path = download_dol_file(LATEST_URL, CACHE_DOL / "LCA_Disclosure_Data_FY2026_Q1.xlsx")

    print(f"Streaming DOL OFLC {PRIOR_QUARTER} ({prior_path.name})...")
    prior_stats, prior_range = parse_dol_xlsx(prior_path, allowed_ids)
    print(f"  → {PRIOR_QUARTER} decision dates: {prior_range}")

    print(f"Streaming DOL OFLC {LATEST_QUARTER} ({latest_path.name})...")
    latest_stats, latest_range = parse_dol_xlsx(latest_path, allowed_ids)
    print(f"  → {LATEST_QUARTER} decision dates: {latest_range}")

    conn = sqlite3.connect(ctx.db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    now_iso = datetime.now(timezone.utc).isoformat()

    stored = 0
    for comp in ctx.companies:
        cid = comp["id"]
        hq_st = hq_by_id[cid]
        p = prior_stats[cid]
        l = latest_stats[cid]

        p_lcas = int(p["certified_lcas"])
        l_lcas = int(l["certified_lcas"])
        p_pos = int(p["worker_positions"])
        l_pos = int(l["worker_positions"])

        lca_delta = round(((l_lcas - p_lcas) / p_lcas) * 100.0, 1) if p_lcas > 0 else None
        med_p = int(round(statistics.median(p["wages"]))) if p["wages"] else None
        med_l = int(round(statistics.median(l["wages"]))) if l["wages"] else None
        wage_delta = round(((med_l - med_p) / med_p) * 100.0, 1) if (med_p and med_l and med_p > 0) else None

        p_st_tot = sum(p["states"].values())
        l_st_tot = sum(l["states"].values())
        is_us_hq = hq_st in US_STATES
        raw_hq_p = (p["states"].get(hq_st, 0) / p_st_tot) * 100.0 if (is_us_hq and p_st_tot > 0) else None
        raw_hq_l = (l["states"].get(hq_st, 0) / l_st_tot) * 100.0 if (is_us_hq and l_st_tot > 0) else None
        hq_p = round(raw_hq_p, 1) if raw_hq_p is not None else None
        hq_l = round(raw_hq_l, 1) if raw_hq_l is not None else None
        # Compute shift from unrounded underlying shares to prevent 0.1 pp rounding drift
        hq_shift = round(raw_hq_l - raw_hq_p, 1) if (raw_hq_p is not None and raw_hq_l is not None) else None

        # Keep ALL matched legal entities (never truncate so every entity is auditable)
        entities = sorted(set(p["entities"].keys()) | set(l["entities"].keys()))

        conn.execute(
            """
            INSERT INTO dol_lca_metrics (
                company_id, prior_quarter, latest_quarter, prior_source_url, latest_source_url,
                prior_date_range, latest_date_range, prior_certified_lcas, latest_certified_lcas,
                prior_worker_positions, latest_worker_positions, lca_delta_pct,
                median_wage_prior_usd, median_wage_latest_usd, wage_delta_pct,
                hq_state, hq_share_prior_pct, hq_share_latest_pct, hq_share_shift_pp,
                top_states_prior_json, top_states_latest_json, matched_entities_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id) DO UPDATE SET
                prior_quarter=excluded.prior_quarter,
                latest_quarter=excluded.latest_quarter,
                prior_source_url=excluded.prior_source_url,
                latest_source_url=excluded.latest_source_url,
                prior_date_range=excluded.prior_date_range,
                latest_date_range=excluded.latest_date_range,
                prior_certified_lcas=excluded.prior_certified_lcas,
                latest_certified_lcas=excluded.latest_certified_lcas,
                prior_worker_positions=excluded.prior_worker_positions,
                latest_worker_positions=excluded.latest_worker_positions,
                lca_delta_pct=excluded.lca_delta_pct,
                median_wage_prior_usd=excluded.median_wage_prior_usd,
                median_wage_latest_usd=excluded.median_wage_latest_usd,
                wage_delta_pct=excluded.wage_delta_pct,
                hq_state=excluded.hq_state,
                hq_share_prior_pct=excluded.hq_share_prior_pct,
                hq_share_latest_pct=excluded.hq_share_latest_pct,
                hq_share_shift_pp=excluded.hq_share_shift_pp,
                top_states_prior_json=excluded.top_states_prior_json,
                top_states_latest_json=excluded.top_states_latest_json,
                matched_entities_json=excluded.matched_entities_json,
                updated_at=excluded.updated_at
            """,
            (
                cid,
                PRIOR_QUARTER,
                LATEST_QUARTER,
                PRIOR_URL,
                LATEST_URL,
                prior_range,
                latest_range,
                p_lcas,
                l_lcas,
                p_pos,
                l_pos,
                lca_delta,
                med_p,
                med_l,
                wage_delta,
                hq_st,
                hq_p,
                hq_l,
                hq_shift,
                json.dumps(_top_states(p["states"], p_st_tot)),
                json.dumps(_top_states(l["states"], l_st_tot)),
                json.dumps(entities),
                now_iso,
            ),
        )
        stored += 1
        d_str = f"{lca_delta:+.1f}%" if lca_delta is not None else "n/a"
        w_str = f"${med_l:,}" if med_l else "—"
        hq_str = f"{hq_st} {hq_p:.1f}%->{hq_l:.1f}% ({hq_shift:+.1f}pp)" if hq_shift is not None else f"{hq_st} —"
        print(f"  ✓ [{comp['ticker']:5s}] {p_lcas:5d} -> {l_lcas:5d} LCAs ({d_str:>7s}) | Med {w_str:>9s} | {hq_str} | Entities: {len(entities)}")

    conn.commit()
    if export:
        rebuild_atlas_json(
            conn,
            out_path=ctx.atlas_json_path,
            notes_path=ctx.notes_path,
            roster_meta={
                "slug": ctx.slug,
                "title": ctx.title,
                "subtitle": ctx.subtitle,
                "client_label": ctx.client_label,
                "is_flagship": ctx.is_flagship,
            },
            snapshots_dir=ctx.snapshots_dir,
        )
    conn.close()
    print(f"\n✓ Stored DOL OFLC H-1B/LCA metrics for {stored} companies ({PRIOR_QUARTER} vs {LATEST_QUARTER}).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Ingest official DOL OFLC quarterly H-1B LCA wage & hub-shift metrics.")
    parser.add_argument("--roster", default=None, help="Optional client roster JSON path")
    args = parser.parse_args()
    run_dol_lca_ingestion(roster_arg=args.roster)
