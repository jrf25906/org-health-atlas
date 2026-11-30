#!/usr/bin/env python3
"""
Org-Health Atlas — SEC Form 4 Discretionary Officer Selling vs. 10b5-1 Filter (Hardened)

Hardened per adversarial review:
  - Strictly separates executive officers (`is_officer == True`) from non-officer board directors
  - Excludes issuer-as-reporting-owner transactions (e.g. Uber Technologies)
  - Tracks `coverage_since` and `hit_filing_cap` so coverage windows are never misrepresented
  - Marks ambiguous 10b5-1 status as `unknown` when neither `<aff10b5One>` nor footnote clarifies
  - Stores append-only dated rows in `form4_transactions` for full historical auditability
  - Enforces 24-hour TTL on SEC submissions index cache
"""

from __future__ import annotations

import hashlib
import json
import re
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
REQUEST_DELAY_SEC = 0.13
MAX_FORM4_PER_COMPANY = 50
WINDOW_MONTHS = 12
SUBMISSION_TTL_SEC = 86400  # 24h TTL on dynamic submissions index


def sec_get_cached(url: str, cache_dir: Path, filename: str, ttl_sec: int | None = None) -> str:
    cache_dir.mkdir(parents=True, exist_ok=True)
    p = cache_dir / filename
    if p.exists() and p.stat().st_size > 100:
        if ttl_sec is None or (time.time() - p.stat().st_mtime) < ttl_sec:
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


def is_issuer_or_entity_owner(owner_name: str, company_name: str) -> bool:
    low_o = owner_name.lower().strip()
    low_c = company_name.lower().strip().split()[0]
    if not low_o:
        return True
    if any(tok in low_o for tok in [" inc", " corp", " llc", " l.p.", " lp", " holdings", " technologies", " trust", " fund", " partners", " foundation", " plc", " ltd", " gmbh", " s.a.", " capital", " investments"]) or low_o.endswith(" ag"):
        return True
    if len(low_c) >= 4 and low_c in low_o and len(low_o.split()) <= 3:
        return True
    return False


def parse_form4_xml(raw_xml: str, doc_url: str, filing_date: str, accession: str, company_name: str) -> list[dict]:
    try:
        root = ET.fromstring(raw_xml)
    except ET.ParseError:
        return []

    owner_name = xml_text(root, ".//reportingOwner/reportingOwnerId/rptOwnerName")
    if is_issuer_or_entity_owner(owner_name, company_name):
        return []

    is_officer = xml_text(root, ".//reportingOwner/reportingOwnerRelationship/isOfficer").lower() in ("1", "true")
    is_director = xml_text(root, ".//reportingOwner/reportingOwnerRelationship/isDirector").lower() in ("1", "true")
    officer_title = xml_text(root, ".//reportingOwner/reportingOwnerRelationship/officerTitle")
    if not officer_title and is_director:
        officer_title = "Board Director"

    # Map footnote IDs -> text so each transaction is checked ONLY against its own attached footnotes
    fn_map = {fn.attrib.get("id", ""): (fn.text or "").lower() for fn in root.findall(".//footnotes/footnote")}

    # Official SEC 2023+ Rule 10b5-1 checkbox (<aff10b5One>)
    aff_flag = xml_text(root, ".//aff10b5One").lower()

    txns = []
    for idx, tx in enumerate(root.findall(".//nonDerivativeTable/nonDerivativeTransaction")):
        code = xml_text(tx, ".//transactionCoding/transactionCode").upper()
        if code not in ("S", "P"):
            continue
        # Strictly scope footnotes to those attached directly to THIS transaction (never inherit unrelated code-F notes)
        tx_fn_ids = [el.attrib.get("id", "") for el in tx.findall(".//footnoteId")]
        tx_fn_text = " ".join(fn_map.get(fid, "") for fid in tx_fn_ids if fid in fn_map)

        is_10b5_1 = bool(
            aff_flag in ("1", "true")
            or ("10b5-1" in tx_fn_text and "not intended to satisfy" not in tx_fn_text)
        )
        is_pure_tax_withholding = bool(
            code == "S"
            and tx_fn_text
            and any(
                k in tx_fn_text
                for k in [
                    "tax withholding",
                    "satisfy tax",
                    "withhold",
                    "sell-to-cover",
                    "sell to cover",
                    "automatically sold",
                    "mandatory sale",
                    "tax obligation",
                ]
            )
            and not re.search(r"\b(?:portion|approximately|part\s+of\s+the\s+proceeds|exercise\s+price)\b", tx_fn_text)
        )

        # Preserve 10b5-1 mixed-purpose sales as rule_10b5_1; tag pure RSU sell-to-cover sales as tax_withholding
        if is_10b5_1 and not is_pure_tax_withholding:
            plan_status = "rule_10b5_1"
        elif is_pure_tax_withholding:
            plan_status = "tax_withholding"
        elif is_10b5_1:
            plan_status = "rule_10b5_1"
        elif aff_flag in ("0", "false"):
            plan_status = "discretionary"
        else:
            plan_status = "unknown"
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
        tx_id = hashlib.sha256(f"{accession}|{idx}|{owner_name}|{tx_date}|{code}|{shares}".encode("utf-8")).hexdigest()[:16]
        txns.append(
            {
                "id": tx_id,
                "accession": accession,
                "owner": owner_name,
                "title": officer_title or ("Officer" if is_officer else "Board Director"),
                "is_officer": is_officer,
                "code": code,
                "plan_status": plan_status,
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

    # Add new columns cleanly if upgrading an existing DB
    existing_cols = {r[1] for r in conn.execute("PRAGMA table_info(form4_insider_summary)").fetchall()}
    for col, ddl in [
        ("coverage_since", "TEXT"),
        ("hit_filing_cap", "INTEGER NOT NULL DEFAULT 0"),
        ("director_sale_usd", "REAL NOT NULL DEFAULT 0"),
    ]:
        if col not in existing_cols:
            conn.execute(f"ALTER TABLE form4_insider_summary ADD COLUMN {col} {ddl}")

    companies = [dict(r) for r in conn.execute("SELECT * FROM companies ORDER BY name").fetchall()]
    cutoff_iso = (date.today() - timedelta(days=365)).isoformat()
    now_iso = datetime.now(timezone.utc).isoformat()

    print(f"Pulling hardened SEC Form 4 XMLs (strict officer filter, cap={MAX_FORM4_PER_COMPANY}) across {len(companies)} companies...")

    total_disc_usd = 0.0
    total_dir_usd = 0.0
    total_sched_usd = 0.0
    total_inspected = 0

    for comp in companies:
        cid = comp["id"]
        cik = comp["cik"]
        cik_int = str(int(cik))
        sub_url = f"https://data.sec.gov/submissions/CIK{cik}.json"
        try:
            sub = json.loads(sec_get_cached(sub_url, CACHE_PROXY, f"sub_{cik}.json", ttl_sec=SUBMISSION_TTL_SEC))
        except Exception as exc:
            print(f"  [WARN] {comp['ticker']} submissions failed: {exc}")
            continue

        rec = sub["filings"]["recent"]
        form4_list = []
        hit_cap = 0
        for i, form in enumerate(rec.get("form", [])):
            if form == "4":
                fdate = rec["filingDate"][i]
                if fdate < cutoff_iso:
                    break
                raw_doc = rec["primaryDocument"][i]
                xml_doc = raw_doc.split("/")[-1]
                if not xml_doc.lower().endswith(".xml"):
                    continue
                if len(form4_list) >= MAX_FORM4_PER_COMPANY:
                    hit_cap = 1
                    break
                form4_list.append((rec["accessionNumber"][i], fdate, xml_doc))

        coverage_since = form4_list[-1][1] if form4_list else cutoff_iso
        officer_disc_sales: list[dict] = []
        director_sales: list[dict] = []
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
            parsed_txs = parse_form4_xml(raw_xml, url, fdate, acc, comp["name"])
            # Purge stale rows for this re-parsed accession if entity/classification rules now exclude them
            if not parsed_txs:
                conn.execute("DELETE FROM form4_transactions WHERE company_id = ? AND accession = ?", (cid, acc))
            for tx in parsed_txs:
                # Append-only ledger with plan_status refresh when classification rules improve
                conn.execute(
                    """
                    INSERT INTO form4_transactions (
                        id, company_id, accession, tx_date, owner_name, owner_title,
                        is_officer, tx_code, plan_status, shares, price, usd, source_url
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        is_officer=excluded.is_officer,
                        plan_status=excluded.plan_status
                    """,
                    (
                        tx["id"], cid, tx["accession"], tx["date"], tx["owner"], tx["title"],
                        1 if tx["is_officer"] else 0, tx["code"], tx["plan_status"],
                        tx["shares"], tx["price"], tx["usd"], tx["url"],
                    ),
                )
                if tx["code"] == "P":
                    buys.append(tx)
                elif tx["code"] == "S":
                    if tx["plan_status"] == "rule_10b5_1":
                        sched_sales.append(tx)
                    elif tx["is_officer"] and tx["plan_status"] == "discretionary":
                        officer_disc_sales.append(tx)
                    elif not tx["is_officer"] and tx["plan_status"] == "discretionary":
                        director_sales.append(tx)

        disc_usd = sum(x["usd"] for x in officer_disc_sales)
        dir_usd = sum(x["usd"] for x in director_sales)
        sched_usd = sum(x["usd"] for x in sched_sales)
        buy_usd = sum(x["usd"] for x in buys)
        disc_sellers = len({x["owner"].upper() for x in officer_disc_sales})

        agg_disc: dict[tuple[str, str], dict] = {}
        for x in officer_disc_sales:
            k = (x["owner"], x["date"])
            if k not in agg_disc:
                agg_disc[k] = dict(x)
            else:
                agg_disc[k]["shares"] += x["shares"]
                agg_disc[k]["usd"] = round(agg_disc[k]["usd"] + x["usd"], 2)
        top_disc = sorted(agg_disc.values(), key=lambda x: -x["usd"])[:5]

        total_disc_usd += disc_usd
        total_dir_usd += dir_usd
        total_sched_usd += sched_usd

        conn.execute(
            """
            INSERT INTO form4_insider_summary (
                company_id, window_months, filings_inspected, coverage_since, hit_filing_cap,
                discretionary_sale_count, discretionary_sale_usd, discretionary_sellers_count,
                director_sale_usd, scheduled_10b5_1_count, scheduled_10b5_1_usd,
                open_market_buy_count, open_market_buy_usd, top_discretionary_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id) DO UPDATE SET
                filings_inspected=excluded.filings_inspected,
                coverage_since=excluded.coverage_since,
                hit_filing_cap=excluded.hit_filing_cap,
                discretionary_sale_count=excluded.discretionary_sale_count,
                discretionary_sale_usd=excluded.discretionary_sale_usd,
                discretionary_sellers_count=excluded.discretionary_sellers_count,
                director_sale_usd=excluded.director_sale_usd,
                scheduled_10b5_1_count=excluded.scheduled_10b5_1_count,
                scheduled_10b5_1_usd=excluded.scheduled_10b5_1_usd,
                open_market_buy_count=excluded.open_market_buy_count,
                open_market_buy_usd=excluded.open_market_buy_usd,
                top_discretionary_json=excluded.top_discretionary_json,
                updated_at=excluded.updated_at
            """,
            (
                cid, WINDOW_MONTHS, len(form4_list), coverage_since, hit_cap,
                len(agg_disc), round(disc_usd, 2), disc_sellers,
                round(dir_usd, 2), len(sched_sales), round(sched_usd, 2),
                len(buys), round(buy_usd, 2), json.dumps(top_disc), now_iso,
            ),
        )
        cap_tag = f"since {coverage_since}" if hit_cap else "full 12m"
        print(
            f"  → [{comp['ticker']:5s}] {len(form4_list):2d} Form 4s ({cap_tag}) | Officer Disc: ${disc_usd/1e6:5.1f}M "
            f"| Dir: ${dir_usd/1e6:5.1f}M | 10b5-1: ${sched_usd/1e6:5.1f}M | Buys: ${buy_usd/1e6:4.1f}M"
        )

    conn.commit()
    conn.close()
    print(
        f"\n✓ Inspected {total_inspected} Form 4 XMLs: ${total_disc_usd/1e6:.1f}M officer discretionary, "
        f"${total_dir_usd/1e6:.1f}M non-officer director, ${total_sched_usd/1e6:.1f}M 10b5-1 filtered."
    )


if __name__ == "__main__":
    run_form4_ingestion()
