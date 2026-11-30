#!/usr/bin/env python3
"""
Org-Health Atlas — Phase B (Layer 2): Live State WARN Act Layoff Collector

Ingests official primary government WARN Act layoff filings from 6 major states:
  - California EDD (2023–26 annual PDFs via native PDFKit + live warn_report1.xlsx)
  - Washington ESD (SearchWARN.aspx)
  - Texas TWC (warn-act-listings-2024/2025/2026-twc.xlsx)
  - New York DOL (2023–Mar 2025 HTML archive + matched notice PDFs; post-Apr 2025 is Tableau-only)
  - Maryland DOL (2023–26 HTML tables)
  - Oregon HECC (paginated ccwd.hecc.oregon.gov/Layoff/WARN)

Applies a strict Entity-Matching Skeptic Guard to eliminate false-positive employer
matches, writes verified `layoff_warn` events straight into the universal `signal_events`
table (zero schema rewrites), and recomputes `web/public/data/atlas.json`.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import sqlite3
import statistics
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from ingest_sec import (
    LOOKBACK_MONTHS,
    build_monthly_series,
    compute_company_metrics,
    generate_executive_read,
)

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "atlas.db"
SCHEMA_PATH = ROOT / "pipeline" / "schema.sql"
CACHE_DIR = ROOT / "data" / "cache_warn"
EXPORT_PATH = ROOT / "web" / "public" / "data" / "atlas.json"

USER_AGENT = "OrgHealthAtlas/0.1 (research@orghealthatlas.local)"

# Strict corporate entity matchers (include regex, exclude regex) to prevent false positives
ENTITY_RULES: dict[str, tuple[str, str]] = {
    "amzn": (
        r"^amazon(?:\b|\.)|\bamazon(?:\.com|\s+web\s+services|\s+logistics|\s+fresh|\s+retail|\s+pharmacy|\s+fulfillment|\s+studios|\s+kuiper|\s+inc|\s+services|\s*[-–]|,|\s*$)|\bwhole\s+foods\s+market\b|\bzappos\b|\bzoox\b|\btwitch\s+interactive\b",
        r"amazonia|amazonas|accelore|delivery\s+service\s+partner|\bdsp\b|contractor|staffing",
    ),
    "meta": (
        r"\bmeta\s+platforms\b|\bfacebook\b|\binstagram\b|\bwhatsapp\b|\boculus\b",
        r"metlife|metamorph|metal|metabolic|metastatic",
    ),
    "msft": (
        r"\bmicrosoft\b|\blinkedin\b|\bgithub\b|\bactivision\s+blizzard\b|\bnuance\s+communications\b",
        r"microstrategy|microchip",
    ),
    "aapl": (
        r"\bapple,?\s+inc\b|\bapple\s+retail\b|\bapple\s+computer\b|^apple\s*$|\bbeats\s+electronics\b",
        r"applebee|applegate|appleton|pineapple|snapple|applewood|red\s+apple|big\s+apple|green\s+apple",
    ),
    "nke": (
        r"\bnike\b|\bconverse,?\s+inc\b",
        r"nikkei|turnpike",
    ),
    "sbux": (
        r"\bstarbucks\b",
        r"starbuck\s+auto",
    ),
    "lulu": (
        r"\blululemon\b",
        r"$^",
    ),
    "tgt": (
        r"\btarget\s+corp(?:oration)?\b|\btarget\s+stores?\b|\btarget\s+enterprise\b|\bshipt\b|^target\s*(?:#|\d|\()",
        r"targeted|target\s+hospitality|target\s+logistics|target\s+CW|target\s+specialty|target\s+media|target\s+market",
    ),
    "gm": (
        r"\bgeneral\s+motors\b|\bgm\s+financial\b|\bgm\s+llc\b|\bcruise,?\s+llc\b|\bgm\s+cruise\b",
        r"general\s+mills|general\s+medical",
    ),
    "f": (
        r"\bford\s+motor\b|\bford\s+credit\b|\bford\s+direct\b|\bford\s+design\s+studio\b",
        r"fordham|stanford|hartford|oxford|bedford|milford|stafford|bradford|crawford|ashford|sanford|clifford|stratford|weatherford|ford\s+dealership|auto\s+group",
    ),
    "tsla": (
        r"\btesla\b",
        r"nikola\s+tesla\s+school|\btrigo\b|\bcontractor\b|\bstaffing\b",
    ),
    "rivn": (
        r"\brivian\b",
        r"$^",
    ),
    "googl": (
        r"\bgoogle\b|\balphabet\s+inc\b|\bwaymo\b|\byoutube\b|\bverily\b|\bdeepmind\b|\bfitbit\b|\bwing\s+aviation\b",
        r"$^",
    ),
    "nvda": (
        r"\bnvidia\b",
        r"$^",
    ),
    "crm": (
        r"\bsalesforce\b|\bslack\s+technologies\b|\btableau\s+software\b|\bmulesoft\b",
        r"$^",
    ),
    "adbe": (
        r"\badobe\s+(?:inc|systems|corp|,|\s*$)",
        r"adobe\s+creek|adobe\s+ranch|adobe\s+hospital|adobe\s+animal",
    ),
    "nflx": (
        r"\bnetflix\b",
        r"$^",
    ),
    "wmt": (
        r"\bwalmart\b|\bwal-mart\b|\bsam'?s\s+club\b|\bsam'?s\s+west\b",
        r"$^",
    ),
    "cost": (
        r"\bcostco\b",
        r"$^",
    ),
    "hd": (
        r"\bhome\s+depot\b",
        r"$^",
    ),
    "gap": (
        r"\bgap,?\s+inc\b|\bthe\s+gap\b|\bold\s+navy\b|\bbanana\s+republic\b|\bathleta\b",
        r"digital\s+gap|bridge\s+the\s+gap",
    ),
    "uaa": (
        r"\bunder\s+armour\b",
        r"$^",
    ),
    "vfc": (
        r"\bvf\s+corp(?:oration)?\b|\bvf\s+outdoor\b|\bthe\s+north\s+face\b|\bvans,?\s+(?:inc|hq)\b|\btimberland\b|\bdickies\b",
        r"$^",
    ),
    "lcid": (
        r"\blucid\s+(?:motors|group|usa)\b",
        r"lucid\s+software|lucid\s+health|lucid\s+diagnostics",
    ),
    "uber": (
        r"\buber\s+(?:technologies|freight|eats|inc|,|\s*$)",
        r"guber|huber|tauber|sauber|zuber|gruber",
    ),
}


def download_warn(url: str, filename: str, force: bool = False, ttl_sec: int = 86400) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / filename
    if not force and path.exists() and path.stat().st_size > 200 and (time.time() - path.stat().st_mtime) < ttl_sec:
        return path
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=25) as resp:
        path.write_bytes(resp.read())
    return path


def excel_date_to_iso(val: str) -> str | None:
    s = val.strip()
    if not s:
        return None
    # Excel serial date number
    if re.match(r"^\d{5}(?:\.\d+)?$", s):
        days = int(float(s))
        if 40000 <= days <= 52000:
            return (date(1899, 12, 30) + timedelta(days=days)).isoformat()
    # MM/DD/YYYY or M/D/YYYY
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})", s)
    if m:
        mo, dy, yr = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if yr < 100:
            yr += 2000
        try:
            return date(yr, mo, dy).isoformat()
        except ValueError:
            return None
    # YYYY-MM-DD
    m2 = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    if m2:
        return m2.group(1)
    return None


def read_xlsx_sheet(path: Path, sheet_xml: str) -> list[list[str]]:
    with zipfile.ZipFile(path) as z:
        ss: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            for si in root.findall(f"{ns}si"):
                ss.append("".join(t.text or "" for t in si.iter(f"{ns}t")))
        root = ET.fromstring(z.read(sheet_xml))
        ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
        rows: list[list[str]] = []
        for row in root.iter(f"{ns}row"):
            cells: dict[int, str] = {}
            max_col = -1
            for c in row.findall(f"{ns}c"):
                ref = c.attrib.get("r", "")
                col_letters = re.match(r"([A-Z]+)", ref)
                if col_letters:
                    idx = 0
                    for ch in col_letters.group(1):
                        idx = idx * 26 + (ord(ch) - ord("A") + 1)
                    idx -= 1
                else:
                    idx = max_col + 1
                max_col = max(max_col, idx)
                t = c.attrib.get("t")
                v = c.find(f"{ns}v")
                val = v.text if v is not None and v.text is not None else ""
                if t == "s" and val.isdigit():
                    val = ss[int(val)]
                elif t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(f"{ns}t"))
                cells[idx] = val.strip()
            if max_col >= 0:
                row_list = [cells.get(i, "") for i in range(max_col + 1)]
                if any(row_list):
                    rows.append(row_list)
        return rows


GLOBAL_CONTRACTOR_EXCLUDE = re.compile(
    r"\b(?:abm\s+general\s+services|abm\s+industry|sodexo|aramark|compass\s+group|bon\s+appetit|"
    r"guckenheimer|securitas|allied\s+universal|command\s+security|iss\s+facility|cbre|jones\s+lang|cushman\s*&\s*wakefield|"
    r"trigo|accelore|randstad|adecco|manpower|kelly\s+services|delivery\s+service\s+partner|staffing)\b"
    r"|\b(?:inc\.?|llc|corp\.?|services?|lp|llp)\s+at\s+",
    flags=re.I,
)


def match_company(employer: str) -> str | None:
    low = employer.lower().strip()
    if not low or GLOBAL_CONTRACTOR_EXCLUDE.search(low):
        return None
    for cid, (inc_pat, exc_pat) in ENTITY_RULES.items():
        if re.search(inc_pat, low, flags=re.I) and not re.search(exc_pat, low, flags=re.I):
            return cid
    return None


SWIFT_PDF_SCRIPT = r"""
import Foundation
import PDFKit
let url = URL(fileURLWithPath: CommandLine.arguments[1])
guard let doc = PDFDocument(url: url) else { exit(1) }
for i in 0..<doc.pageCount {
    if let s = doc.page(at: i)?.string {
        print(s)
    }
}
"""


def extract_pdf_text(pdf_path: Path) -> str:
    """Extract text from a PDF using native macOS PDFKit via Swift (zero pip deps), cached alongside as .txt."""
    txt_path = pdf_path.with_suffix(".txt")
    if txt_path.exists() and txt_path.stat().st_mtime >= pdf_path.stat().st_mtime and txt_path.stat().st_size > 20:
        return txt_path.read_text(encoding="utf-8", errors="ignore")
    out = subprocess.check_output(["swift", "-e", SWIFT_PDF_SCRIPT, str(pdf_path)], text=True, timeout=60)
    txt_path.write_text(out, encoding="utf-8")
    return out


CA_COUNTIES_PATTERN = "|".join(
    sorted(
        [
            "Alameda", "Alpine", "Amador", "Butte", "Calaveras", "Colusa", "Contra Costa",
            "Del Norte", "El Dorado", "Fresno", "Glenn", "Humboldt", "Imperial", "Inyo",
            "Kern", "Kings", "Lake", "Lassen", "Los Angeles", "Madera", "Marin", "Mariposa",
            "Mendocino", "Merced", "Modoc", "Mono", "Monterey", "Napa", "Nevada", "Orange",
            "Placer", "Plumas", "Riverside", "Sacramento", "San Benito", "San Bernardino",
            "San Diego", "San Francisco", "San Joaquin", "San Luis Obispo", "San Mateo",
            "Santa Barbara", "Santa Clara", "Santa Cruz", "Shasta", "Sierra", "Siskiyou",
            "Solano", "Sonoma", "Stanislaus", "Sutter", "Tehama", "Trinity", "Tulare",
            "Tuolumne", "Ventura", "Yolo", "Yuba",
        ],
        key=len,
        reverse=True,
    )
)


def parse_ca_warn_pdf(url: str, filename: str) -> list[dict]:
    """Parse an annual CA EDD historical WARN PDF (7/1–6/30 fiscal year) via native PDFKit."""
    try:
        path = download_warn(url, filename, ttl_sec=86400 * 7)
        text = extract_pdf_text(path)
    except Exception as exc:
        print(f"[WARN] CA PDF {filename} fetch/parse failed: {exc}")
        return []

    notices: list[dict] = []
    line_re = re.compile(
        rf"^(\d{{2}}/\d{{2}}/\d{{4}})\s+(\d{{2}}/\d{{2}}/\d{{4}})\s+(\d{{2}}/\d{{2}}/\d{{4}})\s+"
        rf"(.+?)\s+((?:{CA_COUNTIES_PATTERN})\s+County|Multiple\s+Counties|Out\s+of\s+State)\s+"
        rf"(\d[\d,]*)\s+(Layoff|Closure|Relocation)(.*)$"
    )
    for raw_ln in text.splitlines():
        ln = re.sub(r"\s+", " ", raw_ln).strip()
        m = line_re.match(ln)
        if not m:
            continue
        notice_raw, rec_raw, eff_raw, emp_name, county, count_raw, ltype_head, tail = m.groups()
        employer = html.unescape(emp_name).strip()
        cid = match_company(employer)
        if not cid:
            continue
        notice_dt = excel_date_to_iso(notice_raw) or excel_date_to_iso(rec_raw)
        eff_dt = excel_date_to_iso(eff_raw) or notice_dt
        if not notice_dt:
            continue
        emp_num = int(count_raw.replace(",", ""))
        tail_clean = tail.strip()
        # Separate Permanent/Temporary/Unknown subtype from street address if present
        m_sub = re.match(r"^(Permanent|Temporary|Not known at this time|Unknown)\s*(.*)$", tail_clean, flags=re.I)
        if m_sub:
            ltype = f"{ltype_head} {m_sub.group(1)}"
            address = m_sub.group(2).strip()
        else:
            ltype = ltype_head
            address = tail_clean
        notices.append(
            {
                "company_id": cid,
                "state": "CA",
                "agency": "California EDD",
                "employer": employer,
                "notice_date": notice_dt,
                "effective_date": eff_dt,
                "employees": emp_num,
                "layoff_type": ltype,
                "location": f"{county}, CA",
                "address": address,
                "source_url": url,
            }
        )
    return notices


def parse_ca_warn() -> list[dict]:
    url = "https://edd.ca.gov/siteassets/files/jobs_and_training/warn/warn_report1.xlsx"
    path = download_warn(url, "ca_warn.xlsx")
    rows = read_xlsx_sheet(path, "xl/worksheets/sheet3.xml")
    notices = []
    # Find header row
    header_idx = 0
    for i, r in enumerate(rows[:10]):
        joined = " ".join(r).lower()
        if "company" in joined and "employees" in joined:
            header_idx = i
            break
    for r in rows[header_idx + 1 :]:
        if len(r) < 7:
            continue
        county, notice_raw, processed_raw, eff_raw, employer, ltype, emp_raw = r[:7]
        address = r[7] if len(r) > 7 else ""
        cid = match_company(employer)
        if not cid:
            continue
        notice_dt = excel_date_to_iso(notice_raw) or excel_date_to_iso(processed_raw)
        eff_dt = excel_date_to_iso(eff_raw) or notice_dt
        if not notice_dt:
            continue
        emp_num = int(float(emp_raw)) if re.match(r"^\d+(?:\.\d+)?$", emp_raw.replace(",", "")) else 0
        notices.append(
            {
                "company_id": cid,
                "state": "CA",
                "agency": "California EDD",
                "employer": employer,
                "notice_date": notice_dt,
                "effective_date": eff_dt,
                "employees": emp_num,
                "layoff_type": ltype or "Layoff / Closure",
                "location": f"{county}, CA",
                "address": address,
                "source_url": url,
            }
        )

    # Backfill full 36-month CA history via official CA EDD annual fiscal-year PDFs (Jul 2023 – Jun 2026)
    pdf_sources = [
        ("https://edd.ca.gov/siteassets/files/jobs_and_training/warn/warn-report-for-7-1-25-to-6-30-26.pdf", "ca_2025_26.pdf"),
        ("https://edd.ca.gov/siteassets/files/jobs_and_training/warn/warn-report-for-7-1-2024-to-06-30-2025.pdf", "ca_2024_25.pdf"),
        ("https://edd.ca.gov/siteassets/files/jobs_and_training/warn/warn-report-for-7-1-2023-to-06-30-2024.pdf", "ca_2023_24.pdf"),
    ]
    for pdf_url, fname in pdf_sources:
        notices.extend(parse_ca_warn_pdf(pdf_url, fname))
    return notices


def parse_tx_warn() -> list[dict]:
    notices = []
    for yr in (2024, 2025, 2026):
        url = f"https://www.twc.texas.gov/sites/default/files/oei/docs/warn-act-listings-{yr}-twc.xlsx"
        try:
            path = download_warn(url, f"tx_{yr}.xlsx")
            rows = read_xlsx_sheet(path, "xl/worksheets/sheet1.xml")
        except Exception as exc:
            print(f"[WARN] TX {yr} WARN fetch failed: {exc}")
            continue
        if not rows:
            continue
        header = [h.lower().replace(" ", "_") for h in rows[0]]
        for r in rows[1:]:
            if len(r) < 5:
                continue
            row_map = {header[i]: r[i] for i in range(min(len(header), len(r)))}
            employer = row_map.get("job_site_name", "")
            cid = match_company(employer)
            if not cid:
                continue
            notice_dt = excel_date_to_iso(row_map.get("notice_date", "")) or excel_date_to_iso(
                row_map.get("wfdd_received_date", "")
            )
            eff_dt = excel_date_to_iso(row_map.get("layoff_date", "")) or notice_dt
            if not notice_dt:
                continue
            emp_raw = row_map.get("total_layoff_number", "0").replace(",", "")
            emp_num = int(float(emp_raw)) if re.match(r"^\d+(?:\.\d+)?$", emp_raw) else 0
            city = row_map.get("city_name", "") or row_map.get("county_name", "")
            notices.append(
                {
                    "company_id": cid,
                    "state": "TX",
                    "agency": "Texas TWC",
                    "employer": employer,
                    "notice_date": notice_dt,
                    "effective_date": eff_dt,
                    "employees": emp_num,
                    "layoff_type": "WARN Layoff Notice",
                    "location": f"{city}, TX" if city else "Texas",
                    "address": row_map.get("county_name", ""),
                    "source_url": url,
                }
            )
    return notices


def parse_or_warn() -> list[dict]:
    """Paginate Oregon HECC WARN listings across all pages covering the 36-month window."""
    base_url = "https://ccwd.hecc.oregon.gov/Layoff/WARN"
    cutoff_iso = (date.today() - timedelta(days=365 * 3 + 45)).isoformat()
    notices: list[dict] = []
    for pg in range(1, 11):
        url = base_url if pg == 1 else f"{base_url}?page={pg}"
        try:
            path = download_warn(url, f"or_warn_p{pg}.html", ttl_sec=86400 if pg <= 2 else 86400 * 7)
            raw = path.read_text(encoding="utf-8", errors="ignore")
        except Exception as exc:
            print(f"[WARN] OR WARN page {pg} fetch failed: {exc}")
            break
        page_dates: list[str] = []
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", raw, flags=re.I | re.S):
            cells = [
                html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c))).strip()
                for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.I | re.S)
            ]
            if len(cells) < 6:
                continue
            track_no, notice_raw, ltype, count_raw, employer, city = cells[:6]
            notice_dt = excel_date_to_iso(notice_raw.split(" ")[0])
            if not notice_dt:
                continue
            page_dates.append(notice_dt)
            cid = match_company(employer)
            if not cid:
                continue
            emp_num = int(count_raw.replace(",", "")) if count_raw.replace(",", "").isdigit() else 0
            loc_str = city if (city and re.search(r",\s*[A-Z]{2}$", city)) else (f"{city}, OR" if city else "Oregon")
            notices.append(
                {
                    "company_id": cid,
                    "state": "OR",
                    "agency": "Oregon HECC",
                    "employer": employer,
                    "notice_date": notice_dt,
                    "effective_date": notice_dt,
                    "employees": emp_num,
                    "layoff_type": ltype or "WARN Layoff",
                    "location": loc_str,
                    "address": f"Track #{track_no}",
                    "source_url": url,
                }
            )
        if not page_dates or max(page_dates) < cutoff_iso:
            break
    return notices


def parse_wa_warn() -> list[dict]:
    """Query Washington State ESD official WARN database for our roster & key subsidiaries."""
    url = "https://fortress.wa.gov/esd/file/warn/Public/SearchWARN.aspx"
    search_terms = [
        "Amazon", "Whole Foods", "Microsoft", "LinkedIn", "Starbucks", "Costco",
        "Meta", "Google", "Apple", "NVIDIA", "Salesforce", "Adobe", "Netflix",
        "Nike", "Lululemon", "Target", "Walmart", "Home Depot", "Gap",
        "Under Armour", "VF", "General Motors", "Ford", "Tesla", "Rivian", "Lucid", "Uber",
    ]
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    fields: dict[str, str] | None = None
    notices: list[dict] = []

    def ensure_fields() -> dict[str, str]:
        nonlocal fields
        if fields is None:
            raw = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=20).read().decode("utf-8", errors="ignore")
            fields = dict(re.findall(r'<input[^>]+name="([^"]+)"[^>]+value="([^"]*)"', raw))
        return fields

    for term in search_terms:
        slug = re.sub(r"[^a-z0-9]+", "_", term.lower()).strip("_")
        cpath = CACHE_DIR / f"wa_{slug}.html"
        if cpath.exists() and cpath.stat().st_size > 200 and (time.time() - cpath.stat().st_mtime) < 86400:
            res_html = cpath.read_text(encoding="utf-8", errors="ignore")
        else:
            try:
                f = ensure_fields()
                post_data = {
                    "__EVENTTARGET": "",
                    "__EVENTARGUMENT": "",
                    "__VIEWSTATE": f.get("__VIEWSTATE", ""),
                    "__VIEWSTATEGENERATOR": f.get("__VIEWSTATEGENERATOR", ""),
                    "__EVENTVALIDATION": f.get("__EVENTVALIDATION", ""),
                    "ucPSW$txtSearch": term,
                    "ucPSW$btnSearchCompany": "Search Company",
                }
                req = urllib.request.Request(url, data=urllib.parse.urlencode(post_data).encode(), headers={"User-Agent": USER_AGENT})
                res_html = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", errors="ignore")
                cpath.write_text(res_html, encoding="utf-8")
                time.sleep(0.15)
            except Exception as exc:
                print(f"[WARN] WA WARN query '{term}' failed: {exc}")
                continue

        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", res_html, flags=re.I | re.S):
            cells = [
                html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c))).strip()
                for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.I | re.S)
            ]
            if len(cells) < 7 or not cells[3].replace(",", "").isdigit():
                continue
            employer, loc, start_raw, emp_raw, closure_type, perm_type, received_raw = cells[:7]
            cid = match_company(employer)
            if not cid:
                continue
            notice_dt = excel_date_to_iso(received_raw) or excel_date_to_iso(start_raw)
            eff_dt = excel_date_to_iso(start_raw) or notice_dt
            if not notice_dt:
                continue
            notices.append(
                {
                    "company_id": cid,
                    "state": "WA",
                    "agency": "Washington ESD",
                    "employer": employer,
                    "notice_date": notice_dt,
                    "effective_date": eff_dt,
                    "employees": int(emp_raw.replace(",", "")),
                    "layoff_type": f"{closure_type} {perm_type}".strip() or "WARN Layoff",
                    "location": f"{loc}, WA" if loc else "Washington",
                    "address": loc,
                    "source_url": url,
                }
            )
    return notices


def parse_md_warn() -> list[dict]:
    """Parse Maryland DOL official WARN HTML tables (2023–2026)."""
    pages = [
        ("https://labor.maryland.gov/employment/warn.shtml", "md_2026.html", 86400),
        ("https://labor.maryland.gov/employment/warn2025.shtml", "md_2025.html", 86400 * 7),
        ("https://labor.maryland.gov/employment/warn2024.shtml", "md_2024.html", 86400 * 7),
        ("https://labor.maryland.gov/employment/warn2023.shtml", "md_2023.html", 86400 * 7),
    ]
    notices: list[dict] = []
    for url, fname, ttl in pages:
        try:
            path = download_warn(url, fname, ttl_sec=ttl)
            raw = path.read_text(encoding="utf-8", errors="ignore")
        except Exception as exc:
            print(f"[WARN] MD WARN {fname} fetch failed: {exc}")
            continue
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", raw, flags=re.I | re.S):
            cells = [
                html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c))).strip()
                for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.I | re.S)
            ]
            if len(cells) < 7:
                continue
            notice_raw, _naics, employer, location, local_area, emp_raw, eff_raw = cells[:7]
            ltype = cells[7] if len(cells) > 7 else "WARN Layoff"
            cid = match_company(employer)
            if not cid:
                continue
            notice_dt = excel_date_to_iso(notice_raw.split(" ")[0])
            m_eff = re.search(r"\d{1,2}/\d{1,2}/\d{2,4}", eff_raw)
            eff_dt = excel_date_to_iso(m_eff.group(0)) if m_eff else notice_dt
            if not notice_dt:
                continue
            m_emp = re.search(r"(\d[\d,]*)", emp_raw)
            emp_num = int(m_emp.group(1).replace(",", "")) if m_emp else 0
            area_clean = local_area if local_area and local_area.lower() != "statewide" else location[:40]
            notices.append(
                {
                    "company_id": cid,
                    "state": "MD",
                    "agency": "Maryland DOL",
                    "employer": employer,
                    "notice_date": notice_dt,
                    "effective_date": eff_dt,
                    "employees": emp_num,
                    "layoff_type": ltype or "WARN Layoff",
                    "location": f"{area_clean}, MD" if area_clean else "Maryland",
                    "address": location,
                    "source_url": url,
                }
            )
    return notices


def parse_ny_warn() -> list[dict]:
    """Parse New York DOL WARN legacy archive (2023–Mar 2025) and fetch detail PDFs ONLY for matched roster companies."""
    pages = [
        ("https://dol.ny.gov/warn-notices", "ny_current.html", 86400),
        ("https://dol.ny.gov/2024-warn-notices", "ny_2024.html", 86400 * 7),
        ("https://dol.ny.gov/2023-warn-notices", "ny_2023.html", 86400 * 7),
    ]
    notices: list[dict] = []
    for url, fname, ttl in pages:
        try:
            path = download_warn(url, fname, ttl_sec=ttl)
            raw = path.read_text(encoding="utf-8", errors="ignore")
        except Exception as exc:
            print(f"[WARN] NY WARN {fname} fetch failed: {exc}")
            continue
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", raw, flags=re.I | re.S):
            cells = [
                html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c))).strip()
                for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.I | re.S)
            ]
            if len(cells) < 4:
                continue
            employer, region, date_posted, notice_dated = cells[:4]
            cid = match_company(employer)
            if not cid:
                continue
            # Extract first date from notice_dated or date_posted
            m_nd = re.search(r"\d{1,2}/\d{1,2}/\d{2,4}", notice_dated) or re.search(r"\d{1,2}/\d{1,2}/\d{2,4}", date_posted)
            notice_dt = excel_date_to_iso(m_nd.group(0)) if m_nd else None
            if not notice_dt:
                continue

            hrefs = re.findall(r'href="([^"]+)"', tr)
            detail_url = url
            emp_num = 0
            eff_dt = notice_dt
            ltype = "WARN Layoff"
            if hrefs:
                href = hrefs[0].strip()
                detail_url = href if href.startswith("http") else f"https://dol.ny.gov{href}"
                pdf_key = hashlib.sha256(detail_url.encode("utf-8")).hexdigest()[:12]
                try:
                    pdf_path = download_warn(detail_url, f"ny_{pdf_key}.pdf", ttl_sec=86400 * 30)
                    head_bytes = pdf_path.read_bytes()[:5]
                    if head_bytes == b"%PDF-":
                        pdf_txt = extract_pdf_text(pdf_path)
                    else:
                        pdf_txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", pdf_path.read_text(encoding="utf-8", errors="ignore")))
                    m_tot = re.search(r"Total\s+Number\s+of\s+Affected\s+(?:Workers|Employees)\s*:\s*([\d,]+)", pdf_txt, flags=re.I)
                    if m_tot:
                        emp_num = int(m_tot.group(1).replace(",", ""))
                    else:
                        site_nums = [int(x.replace(",", "")) for x in re.findall(r"Number\s+of\s+Affected\s+Employees\s+at\s+Site\s*:\s*([\d,]+)", pdf_txt, flags=re.I)]
                        if site_nums:
                            emp_num = sum(site_nums)
                    m_reason = re.search(r"Reason\s+For\s+Layoff\s*:\s*([^\n]+)", pdf_txt, flags=re.I)
                    if m_reason:
                        ltype = f"WARN ({m_reason.group(1).strip()[:40]})"
                    m_start = re.search(
                        r"Layoff\s+Start\s+Date\s*:[\s\S]{0,160}?\b((?:January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}/\d{1,2}/\d{2,4})",
                        pdf_txt,
                        flags=re.I,
                    )
                    if m_start:
                        raw_eff = re.sub(r"\s+", " ", m_start.group(1)).replace(".", "").strip()
                        parsed_eff = excel_date_to_iso(raw_eff)
                        if not parsed_eff:
                            for fmt in ("%B %d, %Y", "%B %d %Y", "%b %d, %Y", "%b %d %Y"):
                                try:
                                    parsed_eff = datetime.strptime(raw_eff, fmt).date().isoformat()
                                    break
                                except ValueError:
                                    pass
                        if parsed_eff:
                            eff_dt = parsed_eff
                except Exception as exc:
                    print(f"[WARN] NY detail PDF fetch failed for {employer}: {exc}")

            notices.append(
                {
                    "company_id": cid,
                    "state": "NY",
                    "agency": "New York DOL",
                    "employer": employer,
                    "notice_date": notice_dt,
                    "effective_date": eff_dt,
                    "employees": emp_num,
                    "layoff_type": ltype,
                    "location": f"{region}, NY" if region else "New York",
                    "address": region,
                    "source_url": detail_url,
                }
            )
    return notices


def dedupe_raw_notices(raw_notices: list[dict]) -> list[dict]:
    """Deduplicate identical notices across overlapping annual PDFs/XLSX or subsidiary queries while preserving distinct site addresses."""
    seen: set[tuple] = set()
    clean: list[dict] = []
    for n in raw_notices:
        key = (
            n["company_id"],
            n["state"],
            n["notice_date"],
            re.sub(r"[^a-z0-9]", "", n["employer"].lower())[:28],
            n["employees"],
            re.sub(r"[^a-z0-9]", "", n["location"].lower())[:20],
            re.sub(r"[^a-z0-9]", "", (n.get("address") or "").lower()),
        )
        if key in seen:
            continue
        seen.add(key)
        clean.append(n)
    return clean


def aggregate_notices(raw_notices: list[dict]) -> list[dict]:
    """
    Aggregate same-company, same-state, same-month multi-site WARN filings into clean
    monthly operational events so 12 store/facility notices on the same day read cleanly
    while preserving exact worker totals and site counts.
    """
    grouped: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for n in raw_notices:
        ym = n["notice_date"][:7]
        grouped[(n["company_id"], n["state"], ym)].append(n)

    events = []
    for (cid, state, ym), items in grouped.items():
        items.sort(key=lambda x: x["notice_date"])
        total_workers = sum(x["employees"] for x in items)
        sites = sorted({x["location"] for x in items})
        employers = sorted({x["employer"] for x in items})
        latest_date = items[-1]["notice_date"]
        eff_dates = sorted({x["effective_date"] for x in items if x["effective_date"]})
        agency = items[0]["agency"]
        source_url = items[0]["source_url"]

        if total_workers >= 500:
            severity = 88
        elif total_workers >= 150:
            severity = 74
        elif total_workers >= 50:
            severity = 62
        else:
            severity = 42

        status = "verified_turbulence" if total_workers >= 50 or len(items) >= 2 else "verified_transition"
        site_label = f"{len(items)} sites ({', '.join(sites[:3])}{'…' if len(sites) > 3 else ''})" if len(items) > 1 else sites[0]

        eid_raw = f"{cid}|warn_notice|{state}|{ym}"
        eid = hashlib.sha256(eid_raw.encode("utf-8")).hexdigest()[:16]

        events.append(
            {
                "id": eid,
                "company_id": cid,
                "source_type": "warn_notice",
                "signal_category": "layoff_warn",
                "occurred_at": latest_date,
                "filed_at": latest_date,
                "external_id": f"WARN-{state}-{ym}",
                "item_codes": f"WARN · {state}",
                "title": f"{state} WARN Layoff Filing — {total_workers:,} Affected Workers",
                "summary": f"{agency} recorded {len(items)} WARN notice{'s' if len(items) != 1 else ''} covering {total_workers:,} affected workers across {site_label}.",
                "raw_excerpt": f"Official {agency} filing entity: \"{'; '.join(employers[:3])}\" · Effective: {eff_dates[0] if eff_dates else latest_date} · Affected employees: {total_workers:,} · Type: {items[0]['layoff_type']}.",
                "primary_source_url": source_url,
                "severity": severity,
                "confidence": "high",
                "skeptic_status": status,
                "skeptic_note": f"Entity-verified against official {agency} WARN dataset (strict corporate allowlist; {len(items)} site filing{'s' if len(items) != 1 else ''}, {total_workers:,} workers).",
                "metadata": {
                    "state": state,
                    "agency": agency,
                    "workers": total_workers,
                    "notice_count": len(items),
                    "sites": sites[:6],
                    "employers": employers[:4],
                },
            }
        )
    return events


def run_warn_ingestion() -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    print("Pulling live official State WARN datasets (CA 2023-26, WA ESD, TX 2024-26, NY 2023-Mar 2025, MD 2023-26, OR 2023-26)...")
    ca_notices = parse_ca_warn()
    wa_notices = parse_wa_warn()
    tx_notices = parse_tx_warn()
    ny_notices = parse_ny_warn()
    md_notices = parse_md_warn()
    or_notices = parse_or_warn()
    all_raw = dedupe_raw_notices(ca_notices + wa_notices + tx_notices + ny_notices + md_notices + or_notices)
    print(
        f"  Matched raw employer notices (deduped={len(all_raw)}): "
        f"CA={len(ca_notices)}, WA={len(wa_notices)}, TX={len(tx_notices)}, "
        f"NY={len(ny_notices)}, MD={len(md_notices)}, OR={len(or_notices)}"
    )

    events = aggregate_notices(all_raw)
    conn.execute("DELETE FROM signal_events WHERE source_type = 'warn_notice'")
    for ev in events:
        conn.execute(
            """
            INSERT INTO signal_events (
                id, company_id, source_type, signal_category,
                occurred_at, filed_at, external_id, item_codes,
                title, summary, raw_excerpt, primary_source_url,
                severity, confidence, skeptic_status, skeptic_note, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ev["id"],
                ev["company_id"],
                ev["source_type"],
                ev["signal_category"],
                ev["occurred_at"],
                ev["filed_at"],
                ev["external_id"],
                ev["item_codes"],
                ev["title"],
                ev["summary"],
                ev["raw_excerpt"],
                ev["primary_source_url"],
                ev["severity"],
                ev["confidence"],
                ev["skeptic_status"],
                ev["skeptic_note"],
                json.dumps(ev["metadata"]),
            ),
        )
        print(f"  → [{ev['company_id'].upper():4s}] {ev['occurred_at']} | {ev['title']} ({ev['metadata']['agency']})")

    conn.commit()
    rebuild_atlas_json(conn)
    conn.close()
    total_workers = sum(e["metadata"]["workers"] for e in events)
    print(f"\n✓ Stored {len(events)} aggregated WARN SignalEvents covering {total_workers:,} workers across CA/WA/TX/NY/MD/OR.")


def rebuild_atlas_json(
    conn: sqlite3.Connection,
    out_path: Path | None = None,
    notes_path: Path | None = None,
    roster_meta: dict | None = None,
    snapshots_dir: Path | None = None,
) -> dict:
    """Rebuild atlas.json cleanly from SQLite (combining all primary-source layers + Stage 2/3 intelligence)."""
    target_export = out_path or EXPORT_PATH
    target_notes = notes_path or (ROOT / "data" / "editorial_notes.json")
    target_snapshots = snapshots_dir or (ROOT / "data" / "snapshots")
    comp_rows = [dict(r) for r in conn.execute("SELECT * FROM companies ORDER BY sector, name").fetchall()]
    all_events = [dict(r) for r in conn.execute("SELECT * FROM signal_events ORDER BY occurred_at DESC, severity DESC").fetchall()]
    hc_rows = {r["company_id"]: dict(r) for r in conn.execute("SELECT * FROM human_capital_diffs").fetchall()}

    # Latest ATS snapshot per company (if any)
    ats_rows: dict[str, dict] = {}
    for r in conn.execute(
        """
        SELECT a.* FROM ats_snapshots a
        INNER JOIN (
            SELECT company_id, MAX(id) AS max_id FROM ats_snapshots GROUP BY company_id
        ) latest ON a.id = latest.max_id
        """
    ).fetchall():
        d = dict(r)
        d["sample_titles"] = json.loads(d.pop("sample_titles_json") or "[]")
        ats_rows[d["company_id"]] = d

    # Proxy governance audit per company (if any)
    proxy_rows: dict[str, dict] = {}
    for r in conn.execute("SELECT * FROM proxy_governance").fetchall():
        proxy_rows[r["company_id"]] = dict(r)

    # Latest leadership roster snapshot per company (if any)
    lead_rows: dict[str, dict] = {}
    for r in conn.execute(
        """
        SELECT l.* FROM leadership_snapshots l
        INNER JOIN (
            SELECT company_id, MAX(id) AS max_id FROM leadership_snapshots GROUP BY company_id
        ) latest ON l.id = latest.max_id
        """
    ).fetchall():
        d = dict(r)
        d["roster"] = json.loads(d.pop("roster_json") or "[]")
        d["added"] = json.loads(d.pop("added_json") or "[]")
        d["removed"] = json.loads(d.pop("removed_json") or "[]")
        lead_rows[d["company_id"]] = d

    # SEC Form 4 Insider Selling vs 10b5-1 summary per company
    form4_rows: dict[str, dict] = {}
    for r in conn.execute("SELECT * FROM form4_insider_summary").fetchall():
        d = dict(r)
        d["top_discretionary"] = json.loads(d.pop("top_discretionary_json") or "[]")
        form4_rows[d["company_id"]] = d

    # Federal NLRB Frontline Labor summary per company
    nlrb_rows: dict[str, dict] = {}
    for r in conn.execute("SELECT * FROM nlrb_labor_summary").fetchall():
        d = dict(r)
        d["recent_cases"] = json.loads(d.pop("recent_cases_json") or "[]")
        nlrb_rows[d["company_id"]] = d

    # Stage 2: Rival Bull vs. Bear analyst debates per company (if table exists)
    debate_rows: dict[str, dict] = {}
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "company_debates" in tables:
        for r in conn.execute("SELECT * FROM company_debates").fetchall():
            d = dict(r)
            d["bull_points"] = json.loads(d.pop("bull_points_json") or "[]")
            d["bear_points"] = json.loads(d.pop("bear_points_json") or "[]")
            debate_rows[d["company_id"]] = d

    # Stage 2: James's EX Taxonomy & Executive Notes (sync target notes_path -> SQLite)
    notes_rows: dict[str, dict] = {}
    if "editorial_notes" in tables:
        if target_notes.exists():
            from sync_editorial_notes import sync_editorial_notes
            sync_editorial_notes(conn, notes_path=target_notes)
            conn.commit()
        for r in conn.execute("SELECT * FROM editorial_notes").fetchall():
            notes_rows[r["company_id"]] = dict(r)

    # Stage 3A: Weekly corporate /leadership page snapshots (latest per company + total snapshot count)
    lead_page_rows: dict[str, dict] = {}
    if "leadership_page_snapshots" in tables:
        snap_counts = {
            r["company_id"]: int(r["cnt"])
            for r in conn.execute(
                "SELECT company_id, COUNT(*) AS cnt FROM leadership_page_snapshots GROUP BY company_id"
            ).fetchall()
        }
        for r in conn.execute(
            """
            SELECT lp.* FROM leadership_page_snapshots lp
            INNER JOIN (
                SELECT company_id, MAX(snapshot_date) AS max_d FROM leadership_page_snapshots GROUP BY company_id
            ) latest ON lp.company_id = latest.company_id AND lp.snapshot_date = latest.max_d
            """
        ).fetchall():
            d = dict(r)
            d["executives"] = json.loads(d.pop("executives_json") or "[]")
            d["added"] = json.loads(d.pop("added_json") or "[]")
            d["removed"] = json.loads(d.pop("removed_json") or "[]")
            d["title_changed"] = json.loads(d.pop("title_changed_json") or "[]")
            d["snapshot_count"] = snap_counts.get(d["company_id"], 1)
            d["baseline_locked"] = d["prior_snapshot_date"] is None and d["status"] == "live"
            lead_page_rows[d["company_id"]] = d

    # Stage 3B: Quarterly DOL OFLC H-1B/LCA wage & hub-shift metrics
    dol_lca_rows: dict[str, dict] = {}
    if "dol_lca_metrics" in tables:
        for r in conn.execute("SELECT * FROM dol_lca_metrics").fetchall():
            d = dict(r)
            d["top_states_prior"] = json.loads(d.pop("top_states_prior_json") or "[]")
            d["top_states_latest"] = json.loads(d.pop("top_states_latest_json") or "[]")
            d["matched_entities"] = json.loads(d.pop("matched_entities_json") or "[]")
            dol_lca_rows[d["company_id"]] = d

    # Stage 3C: Latest Weekly Editorial Dispatch (if generated)
    latest_dispatch: dict | None = None
    if "editorial_dispatches" in tables:
        row_d = conn.execute(
            "SELECT * FROM editorial_dispatches ORDER BY dispatch_date DESC, generated_at DESC LIMIT 1"
        ).fetchone()
        if row_d:
            dd = dict(row_d)
            dd["x_thread"] = json.loads(dd.pop("x_thread_json") or "[]")
            dd["sources"] = json.loads(dd.pop("sources_json") or "[]")
            latest_dispatch = dd

    # Stage 3D: Latest Weekly Snapshot Diff Alert (if snapshots_dir contains diff_*.json)
    latest_diff: dict | None = None
    if target_snapshots.exists():
        diff_files = sorted(target_snapshots.glob("diff_*.json"))
        if diff_files:
            try:
                latest_diff = json.loads(diff_files[-1].read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                latest_diff = None

    events_by_comp: dict[str, list[dict]] = defaultdict(list)
    for ev in all_events:
        ev["metadata"] = json.loads(ev.pop("metadata_json") or "{}")
        events_by_comp[ev["company_id"]].append(ev)

    enriched_companies = []
    sector_buckets: dict[str, list[dict]] = defaultdict(list)

    for comp in comp_rows:
        evs_raw = events_by_comp[comp["id"]]
        monthly = build_monthly_series(evs_raw, LOOKBACK_MONTHS)
        window_start = f"{monthly[0]['month']}-01" if monthly else "2023-12-01"

        # Enforce ONE strict 36-month window across charts, WARN totals, and Turbulence scoring
        # (Keep baseline 10-K/Proxy anchors regardless of report date)
        evs = [
            e
            for e in evs_raw
            if e["skeptic_status"] == "baseline_filing" or e["occurred_at"] >= window_start
        ]

        for pt in monthly:
            warn_in_mo = [
                e for e in evs if e["occurred_at"][:7] == pt["month"] and e["signal_category"] == "layoff_warn"
            ]
            pt["warn_notices"] = len(warn_in_mo)

        hc_row = hc_rows.get(comp["id"])
        hc_delta = hc_row["headcount_delta_pct"] if hc_row else None
        latest_hc = hc_row["latest_headcount"] if hc_row else None
        metrics = compute_company_metrics(
            evs,
            monthly,
            headcount_delta_pct=hc_delta,
            latest_headcount=latest_hc,
        )
        warn_evs = [e for e in evs if e["signal_category"] == "layoff_warn"]
        metrics["warn_events_36m"] = len(warn_evs)
        metrics["warn_workers_36m"] = sum(int(e["metadata"].get("workers", 0)) for e in warn_evs)

        exec_read = generate_executive_read(comp, metrics, evs)
        if metrics["warn_workers_36m"] > 0:
            warn_states = sorted({e["metadata"].get("state", "") for e in warn_evs if e["metadata"].get("state")})
            state_str = ", ".join(warn_states) if warn_states else "tracked states"
            exec_read += (
                f" Official state WARN filings in this 36m window record {metrics['warn_workers_36m']:,} affected workers "
                f"across {metrics['warn_events_36m']} notice cluster{'s' if metrics['warn_events_36m'] != 1 else ''} ({state_str})."
            )

        # Cross-check removed officers against verified 8-K departure excerpts so we NEVER mislabel
        # an 8-K departure (e.g. Amy Weaver) as a "silent exit that never triggered an 8-K".
        lead_obj = lead_rows.get(comp["id"])
        if lead_obj and lead_obj.get("removed"):
            dep_blob = " ".join(
                f"{e.get('title', '')} {e.get('raw_excerpt') or ''}"
                for e in evs
                if e["signal_category"] == "exec_departure"
            ).lower()
            for officer in lead_obj["removed"]:
                parts = [p.strip(".,").lower() for p in officer["name"].split() if len(p.strip(".,")) >= 3]
                last_name = parts[-1] if parts else ""
                officer["also_in_8k"] = bool(last_name and re.search(rf"\b{re.escape(last_name)}\b", dep_blob))

        hc_diff = None
        if comp["id"] in hc_rows:
            h = hc_rows[comp["id"]]
            word_delta = int(round(((h["latest_word_count"] - h["prior_word_count"]) / max(1, h["prior_word_count"])) * 100))
            hc_diff = {
                "company_id": h["company_id"],
                "prior_fy": h["prior_fy"],
                "latest_fy": h["latest_fy"],
                "prior_filed_at": h["prior_filed_at"],
                "latest_filed_at": h["latest_filed_at"],
                "prior_url": h["prior_url"],
                "latest_url": h["latest_url"],
                "prior_word_count": h["prior_word_count"],
                "latest_word_count": h["latest_word_count"],
                "word_delta_pct": word_delta,
                "prior_headcount": h["prior_headcount"],
                "latest_headcount": h["latest_headcount"],
                "headcount_delta_pct": h["headcount_delta_pct"],
                "rhetoric_shift_score": h["rhetoric_shift_score"],
                "headline": h["headline"],
                "themes": json.loads(h["themes_json"]),
                "added_clauses": json.loads(h["added_clauses_json"]),
                "dropped_clauses": json.loads(h["dropped_clauses_json"]),
            }

        entry = {
            **comp,
            "metrics": metrics,
            "executive_read": exec_read,
            "monthly_waveform": monthly,
            "events": evs,
            "human_capital_diff": hc_diff,
            "ats_pulse": ats_rows.get(comp["id"]),
            "proxy_governance": proxy_rows.get(comp["id"]),
            "leadership_roster": lead_obj,
            "leadership_page_snapshot": lead_page_rows.get(comp["id"]),
            "dol_lca": dol_lca_rows.get(comp["id"]),
            "form4_insider": form4_rows.get(comp["id"]),
            "nlrb_labor": nlrb_rows.get(comp["id"]),
        }
        # Always compute deterministic cross-signal contradictions fresh (never silently swallow errors)
        from detect_contradictions import detect_company_contradictions
        entry["contradictions"] = detect_company_contradictions(entry)

        debate_obj = debate_rows.get(comp["id"])
        if debate_obj:
            from generate_debates import build_fact_dossier
            _, cur_hash = build_fact_dossier(entry, entry["contradictions"])
            debate_obj = {**debate_obj, "is_stale": debate_obj.get("input_hash") != cur_hash}
        entry["analyst_debate"] = debate_obj
        entry["editorial_note"] = notes_rows.get(comp["id"])

        enriched_companies.append(entry)
        sector_buckets[comp["sector"]].append(entry)

    # Keep SQLite company_contradictions table synchronized with the exported snapshot
    if "company_contradictions" in tables:
        now_c_iso = datetime.now(timezone.utc).isoformat()
        conn.execute("DELETE FROM company_contradictions")
        for c in enriched_companies:
            for item in c.get("contradictions") or []:
                conn.execute(
                    """
                    INSERT INTO company_contradictions (
                        id, company_id, code, title, severity,
                        claim_side, reality_side, evidence_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item["id"],
                        c["id"],
                        item["code"],
                        item["title"],
                        item["severity"],
                        item["claim_side"],
                        item["reality_side"],
                        json.dumps(item.get("evidence") or {}),
                        now_c_iso,
                    ),
                )
        conn.commit()

    enriched_companies.sort(key=lambda c: (-c["metrics"]["turbulence_index"], c["name"]))

    sectors = []
    for sname, slist in sector_buckets.items():
        avg_turb = round(sum(c["metrics"]["turbulence_index"] for c in slist) / max(1, len(slist)))
        tot_restruct = sum(c["metrics"]["restructuring_36m"] for c in slist)
        tot_depart = sum(c["metrics"]["departures_36m"] for c in slist)
        tot_noise = sum(c["metrics"]["downgraded_noise_36m"] for c in slist)
        tot_warn_workers = sum(c["metrics"]["warn_workers_36m"] for c in slist)
        most_turbulent = max(slist, key=lambda c: c["metrics"]["turbulence_index"])
        calmest = min(slist, key=lambda c: c["metrics"]["turbulence_index"])
        sectors.append(
            {
                "name": sname,
                "company_count": len(slist),
                "avg_turbulence": avg_turb,
                "total_restructurings_36m": tot_restruct,
                "total_departures_36m": tot_depart,
                "total_noise_filtered_36m": tot_noise,
                "total_warn_workers_36m": tot_warn_workers,
                "highest_turbulence_company": {
                    "id": most_turbulent["id"],
                    "name": most_turbulent["name"],
                    "score": most_turbulent["metrics"]["turbulence_index"],
                },
                "calmest_company": {
                    "id": calmest["id"],
                    "name": calmest["name"],
                    "score": calmest["metrics"]["turbulence_index"],
                },
            }
        )
    sectors.sort(key=lambda s: -s["avg_turbulence"])

    # Compute strict in-window totals so summary numbers always match the exported company cards
    in_win_events = [e for c in enriched_companies for e in c["events"]]
    sec_8k_count = len({e["external_id"] for e in in_win_events if e["source_type"] == "sec_8k"})
    verified_total = sum(1 for e in in_win_events if e["skeptic_status"] in ("verified_turbulence", "verified_transition"))
    restructuring_total = sum(
        1 for e in in_win_events if e["signal_category"] == "restructuring_exit" and e["skeptic_status"] == "verified_turbulence"
    )
    departure_total = sum(
        1 for e in in_win_events if e["signal_category"] == "exec_departure" and e["skeptic_status"] in ("verified_turbulence", "verified_transition")
    )
    noise_total = sum(1 for e in in_win_events if e["skeptic_status"] == "downgraded_routine")
    warn_events_total = sum(1 for e in in_win_events if e["signal_category"] == "layoff_warn")
    warn_workers_total = sum(int(e["metadata"].get("workers", 0)) for e in in_win_events if e["signal_category"] == "layoff_warn")

    valid_diffs = [c["human_capital_diff"] for c in enriched_companies if c.get("human_capital_diff")]
    total_dei_prior = sum(next(t["prior"] for t in d["themes"] if t["key"] == "dei_belonging") for d in valid_diffs)
    total_dei_latest = sum(next(t["latest"] for t in d["themes"] if t["key"] == "dei_belonging") for d in valid_diffs)
    total_ai_prior = sum(next(t["prior"] for t in d["themes"] if t["key"] == "ai_automation") for d in valid_diffs)
    total_ai_latest = sum(next(t["latest"] for t in d["themes"] if t["key"] == "ai_automation") for d in valid_diffs)

    live_ats_count = sum(1 for c in enriched_companies if c.get("ats_pulse") and c["ats_pulse"]["status"] == "live")
    total_open_roles = sum(
        c["ats_pulse"]["total_open_roles"] for c in enriched_companies if c.get("ats_pulse") and c["ats_pulse"]["status"] == "live"
    )
    proxy_ratios = [
        c["proxy_governance"]["ceo_pay_ratio_latest"]
        for c in enriched_companies
        if c.get("proxy_governance") and c["proxy_governance"].get("ceo_pay_ratio_latest")
    ]
    median_pay_ratio = round(statistics.median(proxy_ratios), 1) if proxy_ratios else None
    bonus_mods_removed = sum(
        1
        for c in enriched_companies
        if c.get("proxy_governance") and c["proxy_governance"].get("bonus_modifier_shift") == "removed"
    )
    high_dissent_count = sum(
        1
        for c in enriched_companies
        if c.get("proxy_governance")
        and c["proxy_governance"].get("say_on_pay_dissent_pct") is not None
        and c["proxy_governance"]["say_on_pay_dissent_pct"] >= 15.0
    )
    leadership_rosters_tracked = sum(1 for c in enriched_companies if c.get("leadership_roster"))
    silent_exits_detected = sum(
        sum(1 for o in c["leadership_roster"]["removed"] if not o.get("also_in_8k"))
        for c in enriched_companies
        if c.get("leadership_roster")
    )
    form4_disc_usd_total = round(
        sum(c["form4_insider"]["discretionary_sale_usd"] for c in enriched_companies if c.get("form4_insider")),
        2,
    )
    form4_sched_usd_total = round(
        sum(c["form4_insider"]["scheduled_10b5_1_usd"] for c in enriched_companies if c.get("form4_insider")),
        2,
    )
    nlrb_open_total = sum(c["nlrb_labor"]["open_cases_count"] for c in enriched_companies if c.get("nlrb_labor"))
    nlrb_rc_total = sum(c["nlrb_labor"]["union_rc_12m"] for c in enriched_companies if c.get("nlrb_labor"))
    contradictions_total = sum(len(c.get("contradictions") or []) for c in enriched_companies)
    high_contradictions_total = sum(
        sum(1 for x in (c.get("contradictions") or []) if x.get("severity") == "high")
        for c in enriched_companies
    )
    debates_total = sum(1 for c in enriched_companies if c.get("analyst_debate"))
    editorial_notes_total = sum(1 for c in enriched_companies if c.get("editorial_note"))
    taxonomy_counts: dict[str, int] = {
        "Healthy Reset": 0,
        "Managed Transition": 0,
        "Acute Strain": 0,
        "Structural Rot": 0,
    }
    for c in enriched_companies:
        eff_tax = (c.get("editorial_note") or {}).get("taxonomy") or (c.get("analyst_debate") or {}).get("suggested_taxonomy")
        if eff_tax in taxonomy_counts:
            taxonomy_counts[eff_tax] += 1

    leadership_pages_live = sum(
        1 for c in enriched_companies if (c.get("leadership_page_snapshot") or {}).get("status") == "live"
    )
    leadership_page_changes = sum(
        len((c.get("leadership_page_snapshot") or {}).get("added") or [])
        + len((c.get("leadership_page_snapshot") or {}).get("removed") or [])
        for c in enriched_companies
    )
    dol_lca_tracked = sum(1 for c in enriched_companies if c.get("dol_lca"))
    dol_lca_certified_latest = sum(
        int((c.get("dol_lca") or {}).get("latest_certified_lcas") or 0) for c in enriched_companies
    )

    # Embed 90/180-Day Prediction & Retro-Calibration Ledger (forward-locked + strictly separated historical replay)
    calibration_ledger = None
    try:
        from grade_calibration import build_calibration_bundle

        _cal_slug = (roster_meta or {}).get("slug") or "flagship"
        calibration_ledger = build_calibration_bundle(conn, roster_slug=_cal_slug)
    except Exception:
        calibration_ledger = None

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "window_months": LOOKBACK_MONTHS,
        "roster": roster_meta
        or {
            "slug": "flagship",
            "title": "The Org-Health Atlas",
            "subtitle": "The Corporate Turbulence Seismograph · 25 Bellwether Companies",
            "client_label": "Public Flagship Edition",
            "is_flagship": True,
        },
        "summary": {
            "companies_tracked": len(enriched_companies),
            "sectors_seeded": len(sectors),
            "filings_inspected": sec_8k_count,
            "verified_signals": verified_total,
            "restructuring_filings": restructuring_total,
            "exec_departures": departure_total,
            "noise_filtered_by_skeptic": noise_total,
            "ten_k_diffs_analyzed": len(valid_diffs),
            "dei_mentions_prior": total_dei_prior,
            "dei_mentions_latest": total_dei_latest,
            "ai_mentions_prior": total_ai_prior,
            "ai_mentions_latest": total_ai_latest,
            "warn_events_matched": warn_events_total,
            "warn_workers_affected": warn_workers_total,
            "ats_live_feeds": live_ats_count,
            "ats_total_open_roles": total_open_roles,
            "proxy_ratios_tracked": len(proxy_ratios),
            "median_ceo_pay_ratio": median_pay_ratio,
            "bonus_modifiers_removed": bonus_mods_removed,
            "high_say_on_pay_dissent": high_dissent_count,
            "leadership_rosters_tracked": leadership_rosters_tracked,
            "silent_exec_exits_detected": silent_exits_detected,
            "leadership_pages_live": leadership_pages_live,
            "leadership_page_changes": leadership_page_changes,
            "dol_lca_tracked": dol_lca_tracked,
            "dol_lca_certified_latest": dol_lca_certified_latest,
            "form4_discretionary_sale_usd": form4_disc_usd_total,
            "form4_10b5_1_filtered_usd": form4_sched_usd_total,
            "nlrb_open_cases_sampled": nlrb_open_total,
            "nlrb_union_petitions_12m": nlrb_rc_total,
            "contradictions_detected": contradictions_total,
            "high_contradictions_detected": high_contradictions_total,
            "debates_generated": debates_total,
            "editorial_notes_saved": editorial_notes_total,
            "taxonomy_counts": taxonomy_counts,
        },
        "weekly_dispatch": latest_dispatch,
        "weekly_diff": latest_diff,
        "calibration_ledger": calibration_ledger,
        "sectors": sectors,
        "companies": enriched_companies,
    }
    # Atomic PID-scoped write + os.replace so concurrent exporters never collide or expose partial JSON
    target_export.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_export.parent / f".atlas.{os.getpid()}.json.tmp"
    tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp_path, target_export)
    return payload


if __name__ == "__main__":
    if "--export-only" in sys.argv:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        conn.executescript((ROOT / "pipeline" / "schema.sql").read_text(encoding="utf-8"))
        rebuild_atlas_json(conn)
        conn.close()
        print(f"✓ Exported {EXPORT_PATH} cleanly from SQLite.")
    else:
        run_warn_ingestion()
