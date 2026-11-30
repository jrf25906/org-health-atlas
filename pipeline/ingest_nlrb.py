#!/usr/bin/env python3
"""
Org-Health Atlas — Layer 2D: Federal NLRB Frontline Labor & Union Activity Collector

Queries live public National Labor Relations Board (nlrb.gov) case search feeds across
our 25 companies, applies strict corporate entity allowlist matching to filter unrelated
employers, and records recent Open Cases, Unfair Labor Practice (CA) charges, and
Union Representation Election (RC) petitions with direct primary `nlrb.gov/case/...` links.
"""

from __future__ import annotations

import html
import json
import re
import sqlite3
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from ingest_warn import ENTITY_RULES

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "atlas.db"
SCHEMA_PATH = ROOT / "pipeline" / "schema.sql"
CACHE_NLRB = ROOT / "data" / "cache_nlrb"

USER_AGENT = "OrgHealthAtlas/0.1 (research@orghealthatlas.local)"

SEARCH_TERMS: dict[str, str] = {
    "amzn": "Amazon",
    "meta": "Meta Platforms",
    "msft": "Microsoft",
    "aapl": "Apple Inc",
    "googl": "Google",
    "nvda": "NVIDIA",
    "crm": "Salesforce",
    "adbe": "Adobe",
    "nflx": "Netflix",
    "nke": "Nike",
    "sbux": "Starbucks",
    "lulu": "Lululemon",
    "tgt": "Target Corporation",
    "wmt": "Walmart",
    "cost": "Costco",
    "hd": "Home Depot",
    "gap": "Gap Inc",
    "uaa": "Under Armour",
    "vfc": "VF Corporation",
    "gm": "General Motors",
    "f": "Ford Motor",
    "tsla": "Tesla",
    "rivn": "Rivian",
    "lcid": "Lucid",
    "uber": "Uber Technologies",
}


def fetch_nlrb_page(cid: str, term: str) -> tuple[str, str]:
    CACHE_NLRB.mkdir(parents=True, exist_ok=True)
    url = f"https://www.nlrb.gov/search/case/{urllib.parse.quote(term)}?items_per_page=50"
    p = CACHE_NLRB / f"{cid}_nlrb.html"
    if p.exists() and p.stat().st_size > 1000:
        return url, p.read_text(encoding="utf-8", errors="ignore")
    time.sleep(0.25)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=18) as resp:
        raw = resp.read().decode("utf-8", errors="ignore")
    p.write_text(raw, encoding="utf-8")
    return url, raw


def parse_nlrb_date(raw: str) -> str | None:
    s = raw.strip()
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse_nlrb_cases(cid: str, raw_html: str) -> list[dict]:
    inc_pat, exc_pat = ENTITY_RULES.get(cid, (r"$^", r"$^"))
    # Split on case result blocks
    blocks = re.split(r'<div class="wrapper-div">', raw_html)[1:]
    cases = []
    seen = set()

    for blk in blocks:
        m_link = re.search(r'<h2>\s*<a[^>]+href="(/case/([^"]+))"[^>]*>(.*?)</a>', blk, flags=re.I | re.S)
        if not m_link:
            continue
        case_path, case_no, raw_emp = m_link.group(1), m_link.group(2).strip(), m_link.group(3)
        employer = html.unescape(re.sub(r"<[^>]+>", "", raw_emp)).strip()
        if case_no in seen:
            continue
        # Strict corporate entity check
        low = employer.lower()
        if not (re.search(inc_pat, low, flags=re.I) and not re.search(exc_pat, low, flags=re.I)):
            continue
        seen.add(case_no)

        text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", blk)))
        m_date = re.search(r"Date Filed:\s*([A-Za-z]+\s+\d{1,2},\s+\d{4}|\d{1,2}/\d{1,2}/\d{4})", text)
        m_status = re.search(r"Status:\s*([A-Za-z]+)", text)
        m_loc = re.search(r"Location:\s*([^R]+?)(?:Region Assigned:|$)", text)

        filed_iso = parse_nlrb_date(m_date.group(1)) if m_date else None
        status = m_status.group(1).strip() if m_status else "Unknown"
        loc = m_loc.group(1).strip(" ,") if m_loc else ""
        # Case type from NLRB case number pattern: e.g. "29-CA-399997" -> "CA" (ULP) or "RC" (Union Election)
        parts = case_no.split("-")
        ctype = parts[1].upper() if len(parts) >= 2 else "OTHER"

        cases.append(
            {
                "case_number": case_no,
                "case_type": ctype,
                "employer": employer,
                "date_filed": filed_iso,
                "status": status,
                "location": loc[:60],
                "url": f"https://www.nlrb.gov{case_path}",
            }
        )
    return cases


def run_nlrb_ingestion() -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    companies = [dict(r) for r in conn.execute("SELECT * FROM companies ORDER BY name").fetchall()]
    cutoff_12m = (date.today() - timedelta(days=365)).isoformat()
    now_iso = datetime.now(timezone.utc).isoformat()

    print(f"Pulling live federal NLRB labor cases (ULPs & Union Petitions) across {len(companies)} companies...")

    total_open = 0
    total_ulp = 0
    total_rc = 0

    for comp in companies:
        cid = comp["id"]
        term = SEARCH_TERMS.get(cid, comp["name"])
        try:
            search_url, raw_html = fetch_nlrb_page(cid, term)
            cases = parse_nlrb_cases(cid, raw_html)
        except Exception as exc:
            print(f"  [WARN] [{comp['ticker']:5s}] NLRB fetch failed: {exc}")
            continue

        open_cnt = sum(1 for c in cases if c["status"].lower() == "open")
        recent_12m = [c for c in cases if c["date_filed"] and c["date_filed"] >= cutoff_12m]
        ulp_12m = sum(1 for c in recent_12m if c["case_type"] == "CA")
        rc_12m = sum(1 for c in recent_12m if c["case_type"] == "RC")
        latest_dt = max((c["date_filed"] for c in cases if c["date_filed"]), default=None)

        total_open += open_cnt
        total_ulp += ulp_12m
        total_rc += rc_12m

        conn.execute(
            """
            INSERT INTO nlrb_labor_summary (
                company_id, matched_cases_sampled, open_cases_count,
                ulp_ca_12m, union_rc_12m, latest_case_date, search_url, recent_cases_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id) DO UPDATE SET
                matched_cases_sampled=excluded.matched_cases_sampled,
                open_cases_count=excluded.open_cases_count,
                ulp_ca_12m=excluded.ulp_ca_12m,
                union_rc_12m=excluded.union_rc_12m,
                latest_case_date=excluded.latest_case_date,
                search_url=excluded.search_url,
                recent_cases_json=excluded.recent_cases_json,
                updated_at=excluded.updated_at
            """,
            (
                cid,
                len(cases),
                open_cnt,
                ulp_12m,
                rc_12m,
                latest_dt,
                search_url,
                json.dumps(cases[:6]),
                now_iso,
            ),
        )
        print(
            f"  → [{comp['ticker']:5s}] Sampled: {len(cases):2d} | Open: {open_cnt:2d} | 12m ULPs (CA): {ulp_12m:2d} "
            f"| 12m Union Petitions (RC): {rc_12m:2d} | Latest: {latest_dt or '—'}"
        )

    conn.commit()
    conn.close()
    print(f"\n✓ NLRB Frontline Labor pass complete: {total_open} open cases, {total_ulp} recent ULPs, {total_rc} union petitions (in top-50 sample/company).")


if __name__ == "__main__":
    run_nlrb_ingestion()
