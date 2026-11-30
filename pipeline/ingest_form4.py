#!/usr/bin/env python3
"""
Org-Health Atlas — Layer 2C: SEC Form 4 Discretionary C-Suite Selling vs. 10b5-1 Filter

Parses official structured SEC Form 4 XML filings across the 25-company roster and uses
the SEC's post-2023 `<aff10b5One>` flag to deterministically separate:
  - Discretionary non-10b5-1 open-market officer sales ("feet voting")
  - Routine pre-scheduled automatic 10b5-1 plan sales (filtered by Skeptic)
  - Open-market insider purchases (high-conviction confidence signal)
"""

from __future__ import annotations

import json
import sqlite3
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "atlas.db"
SCHEMA_PATH = ROOT / "pipeline" / "schema.sql"
CACHE_FORM4 = ROOT / "data" / "cache_form4"
CACHE_PROXY = ROOT / "data" / "cache_proxy"

USER_AGENT = "OrgHealthAtlas/0.1 (research@orghealthatlas.local)"
REQUEST_DELAY_SEC = 0.14
MAX_FORM4_PER_COMPANY = 24
WINDOW_MONTHS = 12


def sec_get_cached(url: str, cache_dir: Path, filename: str) -> str:
    cache_dir.mkdir(parents=True, exist_ok=True)
    p = cache_dir / filename
    if p.exists() and p.stat().st_size > 100:
        return p.read_text(encoding="utf-8", errors="ignore")
    time.sleep(REQUEST_DELAY_SEC)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Encoding": "identity",
            "Accept": "*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read().decode("utf-8", errors="ignore")
    p.write_text(raw, encoding="utf-8")
    return raw


def xml_text(el: ET.Element | None, path: str) -> str:
    if el is None:
        return ""
    node = el.find(path)
    if node is None or node.text is None:
        return ""
    return node.text.strip()


def parse_form4_xml(raw_xml: str, doc_url: str, filing_date: str) -> list[dict]:
    try:
        root = ET.fromstring(raw_xml)
    except ET.ParseError:
        return []

    owner_name = xml_text(root, ".//reportingOwner/reportingOwnerId/rptOwnerName")
    is_officer = xml_text(root, ".//reportingOwner/reportingOwnerRelationship/isOfficer").lower() in ("1", "true")
    is_director = xml_text(root, ".//reportingOwner/reportingOwnerRelationship/isDirector").lower() in ("1", "true")
    officer_title = xml_text(root, ".//reportingOwner/reportingOwnerRelationship/officerTitle")
    if not officer_title and is_director:
        officer_title = "Board Director"

    # Official SEC 2023+ Rule 10b5-1 checkbox (<aff10b5One>1</aff10b5One>)
    aff_flag = xml_text(root, ".//aff10b5One").lower()
    footnotes_text = " ".join((fn.text or "") for fn in root.findall(".//footnotes/footnote")).lower()
    is_10b5_1 = aff_flag in ("1", "true") or ("10b5-1" in footnotes_text and "not intended to satisfy" not in footnotes_text)

    txns = []
    for tx in root.findall(".//nonDerivativeTable/nonDerivativeTransaction"):
        code = xml_text(tx, ".//transactionCoding/transactionCode").upper()
        if code not in ("S", "P"):
            continue
        tx_date = xml_text(tx, ".//transactionDate/value") or filing_date
        shares_s = xml_text(tx, ".//transactionAmounts/transactionShares/value")
        price_s = xml_text(tx, ".//transactionAmounts/transactionPricePerShare/value")
        try:
            shares = float(shares_s)
            price = float(price_s)
        except (ValueError, TypeError):
            continue
        usd = shares * price
        if usd < 25_000:
            continue
        txns.append(
            {
                "owner": owner_name or "Executive Insider",
                "title": officer_title or "Insider",
                "is_officer": is_officer,
                "code": code,
                "is_10b5_1": is_10b5_1,
                "date": tx_date[:10],
                "shares": int(round(shares)),
                "price": round(price, 2),
                "usd": round(usd, 2),
                "url": doc_url,
            }
        )
    return txns


def run_form4_ingestion() -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    companies = [dict(r) for r in conn.execute("SELECT * FROM companies ORDER BY name").fetchall()]
    cutoff_iso = (date.today() - timedelta(days=365)).isoformat()
    now_iso = datetime.now(timezone.utc).isoformat()

    print(f"Pulling SEC Form 4 XML filings (12m discretionary vs. 10b5-1 audit) across {len(companies)} companies...")

    total_disc_usd = 0.0
    total_sched_usd = 0.0
    total_inspected = 0

    for comp in companies:
        cid = comp["id"]
        cik = comp["cik"]
        cik_int = str(int(cik))
        sub_url = f"https://data.sec.gov/submissions/CIK{cik}.json"
        try:
            sub = json.loads(sec_get_cached(sub_url, CACHE_PROXY, f"sub_{cik}.json"))
        except Exception as exc:
            print(f"  [WARN] {comp['ticker']} submissions failed: {exc}")
            continue

        rec = sub["filings"]["recent"]
        form4_list = []
        for i, form in enumerate(rec.get("form", [])):
            if form == "4":
                fdate = rec["filingDate"][i]
                if fdate < cutoff_iso:
                    break
                raw_doc = rec["primaryDocument"][i]
                xml_doc = raw_doc.split("/")[-1]
                if not xml_doc.lower().endswith(".xml"):
                    continue
                form4_list.append((rec["accessionNumber"][i], fdate, xml_doc))
                if len(form4_list) >= MAX_FORM4_PER_COMPANY:
                    break

        disc_sales: list[dict] = []
        sched_sales: list[dict] = []
        buys: list[dict] = []

        for acc, fdate, xml_doc in form4_list:
            acc_nd = acc.replace("-", "")
            url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nd}/{xml_doc}"
            try:
                raw_xml = sec_get_cached(url, CACHE_FORM4, f"{acc_nd}.xml")
            except Exception:
                continue
            total_inspected += 1
            for tx in parse_form4_xml(raw_xml, url, fdate):
                if tx["code"] == "P":
                    buys.append(tx)
                elif tx["code"] == "S":
                    if tx["is_10b5_1"]:
                        sched_sales.append(tx)
                    else:
                        disc_sales.append(tx)

        disc_usd = sum(x["usd"] for x in disc_sales)
        sched_usd = sum(x["usd"] for x in sched_sales)
        buy_usd = sum(x["usd"] for x in buys)
        disc_sellers = len({x["owner"].upper() for x in disc_sales})

        # Aggregate same-owner same-day split fills so top discretionary list reads cleanly
        agg_disc: dict[tuple[str, str], dict] = {}
        for x in disc_sales:
            k = (x["owner"], x["date"])
            if k not in agg_disc:
                agg_disc[k] = dict(x)
            else:
                agg_disc[k]["shares"] += x["shares"]
                agg_disc[k]["usd"] = round(agg_disc[k]["usd"] + x["usd"], 2)
        top_disc = sorted(agg_disc.values(), key=lambda x: -x["usd"])[:5]

        total_disc_usd += disc_usd
        total_sched_usd += sched_usd

        conn.execute(
            """
            INSERT INTO form4_insider_summary (
                company_id, window_months, filings_inspected,
                discretionary_sale_count, discretionary_sale_usd, discretionary_sellers_count,
                scheduled_10b5_1_count, scheduled_10b5_1_usd,
                open_market_buy_count, open_market_buy_usd,
                top_discretionary_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id) DO UPDATE SET
                filings_inspected=excluded.filings_inspected,
                discretionary_sale_count=excluded.discretionary_sale_count,
                discretionary_sale_usd=excluded.discretionary_sale_usd,
                discretionary_sellers_count=excluded.discretionary_sellers_count,
                scheduled_10b5_1_count=excluded.scheduled_10b5_1_count,
                scheduled_10b5_1_usd=excluded.scheduled_10b5_1_usd,
                open_market_buy_count=excluded.open_market_buy_count,
                open_market_buy_usd=excluded.open_market_buy_usd,
                top_discretionary_json=excluded.top_discretionary_json,
                updated_at=excluded.updated_at
            """,
            (
                cid,
                WINDOW_MONTHS,
                len(form4_list),
                len(agg_disc),
                round(disc_usd, 2),
                disc_sellers,
                len(sched_sales),
                round(sched_usd, 2),
                len(buys),
                round(buy_usd, 2),
                json.dumps(top_disc),
                now_iso,
            ),
        )
        print(
            f"  → [{comp['ticker']:5s}] {len(form4_list):2d} Form 4s | Discretionary Sales: ${disc_usd/1e6:6.1f}M ({disc_sellers} insiders) "
            f"| 10b5-1 Filtered: ${sched_usd/1e6:6.1f}M | Buys: ${buy_usd/1e6:4.1f}M"
        )

    conn.commit()
    conn.close()
    print(
        f"\n✓ Inspected {total_inspected} live Form 4 XMLs: ${total_disc_usd/1e6:.1f}M discretionary sales vs. "
        f"${total_sched_usd/1e6:.1f}M scheduled 10b5-1 sales filtered."
    )


if __name__ == "__main__":
    run_form4_ingestion()
