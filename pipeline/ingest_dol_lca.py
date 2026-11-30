#!/usr/bin/env python3
"""
Org-Health Atlas — Stage 3 Layer 2F: Quarterly DOL OFLC H-1B/LCA Wage & Hub-Shift Tracker

Streams official U.S. Department of Labor OFLC LCA Disclosure Excel files (FY2025 Q1 vs FY2026 Q1,
apples-to-apples same-quarter YoY to remove Q2/Q3 lottery seasonality) using Python stdlib only
(zipfile + xml.etree.ElementTree.iterparse).

Strictly filters:
  - CASE_STATUS == 'Certified' (excludes 'Certified - Withdrawn', 'Withdrawn', 'Denied')
  - VISA_CLASS == 'H-1B'
  - Exact normalized employer-entity allowlist per company (excludes third-party staffing/consulting firms)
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
from collections import Counter, defaultdict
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

# Exact normalized employer-name matching rules per company (uppercase, punctuation stripped).
# Designed to capture primary U.S. corporate & major operating subsidiaries while rejecting
# unrelated lookalikes (e.g., Applebee's, Apple Bank, Target Logistics, Gap Solutions, Ford Clinic).
DOL_EMPLOYER_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    "amzn": [
        re.compile(r"^AMAZON(?:\.COM)?\b"),
        re.compile(r"^AMAZON WEB SERVICES\b"),
        re.compile(r"^AMAZON DATA SERVICES\b"),
        re.compile(r"^AMAZON DEVELOPMENT CENTER\b"),
        re.compile(r"^AMAZON CORPORATE\b"),
        re.compile(r"^AMAZON RETAIL\b"),
        re.compile(r"^AMAZON STUDIO"),
        re.compile(r"^ZOOX\b"),
        re.compile(r"^AUDIBLE\b"),
        re.compile(r"^TWITCH INTERACTIVE\b"),
        re.compile(r"^WHOLE FOODS MARKET\b"),
        re.compile(r"^A9\.COM\b"),
    ],
    "meta": [
        re.compile(r"^META PLATFORMS\b"),
        re.compile(r"^FACEBOOK\b"),
        re.compile(r"^INSTAGRAM\b"),
        re.compile(r"^WHATSAPP\b"),
    ],
    "msft": [
        re.compile(r"^MICROSOFT CORPORATION$"),
        re.compile(r"^MICROSOFT\s+(?:INC|CORP|LLC)\b"),
        re.compile(r"^LINKEDIN CORPORATION$"),
        re.compile(r"^GITHUB\b"),
        re.compile(r"^NUANCE COMMUNICATIONS\b"),
        re.compile(r"^ACTIVISION BLIZZARD\b"),
        re.compile(r"^BLIZZARD ENTERTAINMENT\b"),
    ],
    "aapl": [
        re.compile(r"^APPLE INC$"),
        re.compile(r"^APPLE COMPUTER\b"),
        re.compile(r"^BEATS ELECTRONICS\b"),
    ],
    "googl": [
        re.compile(r"^GOOGLE LLC$"),
        re.compile(r"^GOOGLE INC$"),
        re.compile(r"^ALPHABET INC$"),
        re.compile(r"^WAYMO LLC$"),
        re.compile(r"^YOUTUBE LLC$"),
        re.compile(r"^VERILY LIFE SCIENCES\b"),
        re.compile(r"^WING AVIATION\b"),
        re.compile(r"^FITBIT\b"),
    ],
    "nvda": [
        re.compile(r"^NVIDIA CORPORATION$"),
        re.compile(r"^NVIDIA\s+(?:INC|CORP|LLC)\b"),
        re.compile(r"^MELLANOX TECHNOLOGIES\b"),
    ],
    "crm": [
        re.compile(r"^SALESFORCE(?:\.COM)?\s+(?:INC|LLC|CORP)?$"),
        re.compile(r"^TABLEAU SOFTWARE\b"),
        re.compile(r"^MULESOFT\b"),
        re.compile(r"^SLACK TECHNOLOGIES\b"),
    ],
    "adbe": [
        re.compile(r"^ADOBE INC$"),
        re.compile(r"^ADOBE SYSTEMS\b"),
    ],
    "nflx": [
        re.compile(r"^NETFLIX INC$"),
        re.compile(r"^NETFLIX STUDIOS\b"),
        re.compile(r"^NETFLIX SERVICES\b"),
    ],
    "nke": [
        re.compile(r"^NIKE INC$"),
        re.compile(r"^CONVERSE INC$"),
    ],
    "sbux": [
        re.compile(r"^STARBUCKS CORPORATION$"),
        re.compile(r"^STARBUCKS COFFEE COMPANY$"),
    ],
    "lulu": [
        re.compile(r"^LULULEMON USA\b"),
        re.compile(r"^LULULEMON ATHLETICA\b"),
    ],
    "tgt": [
        re.compile(r"^TARGET CORPORATION$"),
        re.compile(r"^TARGET ENTERPRISE\b"),
        re.compile(r"^SHIPT INC$"),
    ],
    "wmt": [
        re.compile(r"^WAL[- ]?MART ASSOCIATES\b"),
        re.compile(r"^WALMART INC$"),
        re.compile(r"^WAL[- ]?MART STORES\b"),
        re.compile(r"^WALMART APOLLO\b"),
        re.compile(r"^SAM'?S WEST\b"),
    ],
    "cost": [
        re.compile(r"^COSTCO WHOLESALE\b"),
    ],
    "hd": [
        re.compile(r"^HOME DEPOT\b"),
        re.compile(r"^THE HOME DEPOT\b"),
        re.compile(r"^HD SUPPLY\b"),
    ],
    "gap": [
        re.compile(r"^THE GAP INC$"),
        re.compile(r"^GAP INC$"),
        re.compile(r"^OLD NAVY LLC$"),
        re.compile(r"^BANANA REPUBLIC LLC$"),
        re.compile(r"^ATHLETA\b"),
    ],
    "uaa": [
        re.compile(r"^UNDER ARMOUR\b"),
    ],
    "vfc": [
        re.compile(r"^VF CORPORATION$"),
        re.compile(r"^VF OUTDOOR\b"),
        re.compile(r"^VF SERVICES\b"),
        re.compile(r"^THE NORTH FACE\b"),
        re.compile(r"^VANS INC$"),
        re.compile(r"^TIMBERLAND\b"),
    ],
    "gm": [
        re.compile(r"^GENERAL MOTORS\b"),
        re.compile(r"^GM FINANCIAL\b"),
        re.compile(r"^CRUISE LLC$"),
    ],
    "f": [
        re.compile(r"^FORD MOTOR COMPANY$"),
        re.compile(r"^FORD MOTOR CREDIT\b"),
        re.compile(r"^FORD SMART MOBILITY\b"),
        re.compile(r"^FORD NEXT\b"),
    ],
    "tsla": [
        re.compile(r"^TESLA INC$"),
        re.compile(r"^TESLA MOTORS\b"),
        re.compile(r"^TESLA ENERGY\b"),
    ],
    "rivn": [
        re.compile(r"^RIVIAN AUTOMOTIVE\b"),
        re.compile(r"^RIVIAN LLC$"),
    ],
    "lcid": [
        re.compile(r"^LUCID USA\b"),
        re.compile(r"^LUCID GROUP\b"),
        re.compile(r"^ATIEVA\b"),
    ],
    "uber": [
        re.compile(r"^UBER TECHNOLOGIES\b"),
        re.compile(r"^UBER FREIGHT\b"),
        re.compile(r"^POSTMATES\b"),
    ],
}

# Explicit exclude guard against staffing agencies / unrelated names containing substrings
STAFFING_EXCLUDE_RE = re.compile(
    r"\b(?:STAFFING|RECRUITING|CONSULTING|OUTSOURCING|SOLUTIONS\s+LLC|TEMP\s+SERVICES)\b",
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


def normalize_employer_name(name: str) -> str:
    cleaned = re.sub(r"[,.;:'\"()]+", " ", (name or "").upper())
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
    # Sanity bounds for certified full-time H-1B wages ($30k – $2M)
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
    Returns (per_company_stats, 'YYYY-MM-DD..YYYY-MM-DD' decision date range).
    """
    with zipfile.ZipFile(xlsx_path) as zf:
        # 1. Load shared strings table
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            with zf.open("xl/sharedStrings.xml") as ss_fp:
                for _, el in ET.iterparse(ss_fp, events=("end",)):
                    if el.tag.endswith("}si"):
                        shared_strings.append("".join(el.itertext()))
                        el.clear()

        ns_v = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v"
        ns_is = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}is"
        wanted_cols = {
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
        col_to_name: dict[str, str] = {}
        stats: dict[str, dict] = {
            cid: {
                "certified_lcas": 0,
                "worker_positions": 0,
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

    date_range = f"{min_dec}..{max_dec}" if min_dec and max_dec else "unknown"
    return stats, date_range


def _top_states(counter: Counter, total: int, limit: int = 4) -> list[dict]:
    if total <= 0:
        return []
    return [
        {"state": st, "count": cnt, "share_pct": round((cnt / total) * 100.0, 1)}
        for st, cnt in counter.most_common(limit)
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
        hq_p = round((p["states"].get(hq_st, 0) / p_st_tot) * 100.0, 1) if (is_us_hq and p_st_tot > 0) else None
        hq_l = round((l["states"].get(hq_st, 0) / l_st_tot) * 100.0, 1) if (is_us_hq and l_st_tot > 0) else None
        hq_shift = round(hq_l - hq_p, 1) if (hq_p is not None and hq_l is not None) else None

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
                json.dumps(entities[:12]),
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
