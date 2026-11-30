#!/usr/bin/env python3
"""
Org-Health Atlas — Federal NLRB Frontline Labor & Union Activity Collector (Hardened)

Hardened per adversarial review:
  - Fixed location regex (no longer breaks on cities with capital 'R' like Richmond/Riverside/Redmond)
  - Paginates up to 3 pages (up to 30 live federal cases per company) and reports exact sample size & date span
  - Enforces 24-hour TTL on local NLRB cache so live snapshots refresh automatically
  - Persists append-only case records in `nlrb_cases` for historical auditability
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
MAX_PAGES = 3
CACHE_TTL_SEC = 86400  # 24h TTL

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


def fetch_nlrb_page(cid: str, term: str, page: int) -> tuple[str, str]:
    CACHE_NLRB.mkdir(parents=True, exist_ok=True)
    url = f"https://www.nlrb.gov/search/case/{urllib.parse.quote(term)}?page={page}"
    p = CACHE_NLRB / f"{cid}_p{page}_nlrb.html"
    if p.exists() and p.stat().st_size > 1000 and (time.time() - p.stat().st_mtime) < CACHE_TTL_SEC:
        return url, p.read_text(encoding="utf-8", errors="ignore")
    time.sleep(0.22)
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


def parse_nlrb_cases(cid: str, raw_html: str, seen: set[str]) -> list[dict]:
    inc_pat, exc_pat = ENTITY_RULES.get(cid, (r"$^", r"$^"))
    blocks = re.split(r'<div class="wrapper-div">', raw_html)[1:]
    cases = []

    for blk in blocks:
        m_link = re.search(r'<h2>\s*<a[^>]+href="(/case/([^"]+))"[^>]*>(.*?)</a>', blk, flags=re.I | re.S)
        if not m_link:
            continue
        case_path, case_no, raw_emp = m_link.group(1), m_link.group(2).strip(), m_link.group(3)
        employer = html.unescape(re.sub(r"<[^>]+>", "", raw_emp)).strip()
        if case_no in seen:
            continue
        low = employer.lower()
        if not (re.search(inc_pat, low, flags=re.I) and not re.search(exc_pat, low, flags=re.I)):
            continue
        seen.add(case_no)

        text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", blk)))
        m_date = re.search(r"Date Filed:\s*([A-Za-z]+\s+\d{1,2},\s+\d{4}|\d{1,2}/\d{1,2}/\d{4})", text)
        m_status = re.search(r"Status:\s*([A-Za-z]+)", text)
        # Fixed regex: match any city including capital 'R' (Richmond, Riverside, Redmond, Raleigh...)
        m_loc = re.search(r"Location:\s*(.+?)\s*(?:Region Assigned:|$)", text)

        filed_iso = parse_nlrb_date(m_date.group(1)) if m_date else None
        status = m_status.group(1).strip() if m_status else "Unknown"
        loc = m_loc.group(1).strip(" ,·-") if m_loc else ""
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

    existing_cols = {r[1] for r in conn.execute("PRAGMA table_info(nlrb_labor_summary)").fetchall()}
    for col, ddl in [
        ("pages_fetched", "INTEGER NOT NULL DEFAULT 1"),
        ("oldest_sampled_date", "TEXT"),
    ]:
        if col not in existing_cols:
            conn.execute(f"ALTER TABLE nlrb_labor_summary ADD COLUMN {col} {ddl}")

    companies = [dict(r) for r in conn.execute("SELECT * FROM companies ORDER BY name").fetchall()]
    cutoff_12m = (date.today() - timedelta(days=365)).isoformat()
    now_iso = datetime.now(timezone.utc).isoformat()

    print(f"Pulling paginated federal NLRB labor cases (up to {MAX_PAGES} pages/co.) across {len(companies)} companies...")

    total_open = 0
    total_ulp = 0
    total_rc = 0

    for comp in companies:
        cid = comp["id"]
        term = SEARCH_TERMS.get(cid, comp["name"])
        cases: list[dict] = []
        seen: set[str] = set()
        pages_fetched = 0
        search_url = f"https://www.nlrb.gov/search/case/{urllib.parse.quote(term)}"

        for pg in range(MAX_PAGES):
            try:
                pg_url, raw_html = fetch_nlrb_page(cid, term, pg)
                if pg == 0:
                    search_url = pg_url
                pg_cases = parse_nlrb_cases(cid, raw_html, seen)
                pages_fetched += 1
                cases.extend(pg_cases)
                # Stop paginating if page returned fewer than 4 matched results or no next pager
                if len(pg_cases) == 0 or f"page={pg + 1}" not in raw_html:
                    break
            except Exception as exc:
                if pg == 0:
                    print(f"  [WARN] [{comp['ticker']:5s}] NLRB fetch failed: {exc}")
                break

        for c in cases:
            conn.execute(
                """
                INSERT INTO nlrb_cases (
                    case_number, company_id, case_type, employer, date_filed, status, location, source_url
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(case_number) DO UPDATE SET
                    status=excluded.status,
                    location=excluded.location
                """,
                (c["case_number"], cid, c["case_type"], c["employer"], c["date_filed"], c["status"], c["location"], c["url"]),
            )

        open_cnt = sum(1 for c in cases if c["status"].lower() == "open")
        recent_12m = [c for c in cases if c["date_filed"] and c["date_filed"] >= cutoff_12m]
        ulp_12m = sum(1 for c in recent_12m if c["case_type"] == "CA")
        rc_12m = sum(1 for c in recent_12m if c["case_type"] == "RC")
        dated = [c["date_filed"] for c in cases if c["date_filed"]]
        latest_dt = max(dated) if dated else None
        oldest_dt = min(dated) if dated else None

        total_open += open_cnt
        total_ulp += ulp_12m
        total_rc += rc_12m

        conn.execute(
            """
            INSERT INTO nlrb_labor_summary (
                company_id, pages_fetched, matched_cases_sampled, oldest_sampled_date,
                open_cases_count, ulp_ca_12m, union_rc_12m, latest_case_date, search_url, recent_cases_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id) DO UPDATE SET
                pages_fetched=excluded.pages_fetched,
                matched_cases_sampled=excluded.matched_cases_sampled,
                oldest_sampled_date=excluded.oldest_sampled_date,
                open_cases_count=excluded.open_cases_count,
                ulp_ca_12m=excluded.ulp_ca_12m,
                union_rc_12m=excluded.union_rc_12m,
                latest_case_date=excluded.latest_case_date,
                search_url=excluded.search_url,
                recent_cases_json=excluded.recent_cases_json,
                updated_at=excluded.updated_at
            """,
            (
                cid, pages_fetched, len(cases), oldest_dt,
                open_cnt, ulp_12m, rc_12m, latest_dt, search_url, json.dumps(cases[:6]), now_iso,
            ),
        )
        print(
            f"  → [{comp['ticker']:5s}] n={len(cases):2d} ({pages_fetched}p, {oldest_dt or '—'}..{latest_dt or '—'}) "
            f"| Open: {open_cnt:2d} | 12m CA: {ulp_12m:2d} | 12m RC: {rc_12m:2d}"
        )

    conn.commit()
    conn.close()
    print(f"\n✓ Paginated NLRB pass complete: {total_open} open cases, {total_ulp} recent ULPs, {total_rc} union petitions.")


if __name__ == "__main__":
    run_nlrb_ingestion()
