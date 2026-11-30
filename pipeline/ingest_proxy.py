#!/usr/bin/env python3
"""
Org-Health Atlas — Proxy "Skin in the Game" Audit (DEF 14A + 8-K Item 5.07)

Extracts three high-signal corporate governance & workforce-alignment truths from primary SEC filings:
  1. CEO-to-Median-Worker Pay Ratio + Median Employee Annual Pay YoY (DEF 14A Item 402(u))
  2. Executive Bonus Culture/DEI/ESG Modifier Shift (did the Board quietly remove or retain it?)
  3. Say-on-Pay Shareholder Dissent % (exact annual meeting vote tally from Form 8-K Item 5.07)
"""

from __future__ import annotations

import html
import json
import re
import sqlite3
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "atlas.db"
SCHEMA_PATH = ROOT / "pipeline" / "schema.sql"
CACHE_PROXY = ROOT / "data" / "cache_proxy"
CACHE_8K = ROOT / "data" / "cache_8k"

USER_AGENT = "OrgHealthAtlas/0.1 (research@orghealthatlas.local)"
REQUEST_DELAY_SEC = 0.16


def sec_fetch_cached(url: str, cache_dir: Path, filename: str) -> str:
    cache_dir.mkdir(parents=True, exist_ok=True)
    p = cache_dir / filename
    if p.exists() and p.stat().st_size > 200:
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
    with urllib.request.urlopen(req, timeout=45) as resp:
        raw = resp.read().decode("utf-8", errors="ignore")
    p.write_text(raw, encoding="utf-8")
    return raw


def clean_html_lines(raw_html: str) -> list[str]:
    s = re.sub(r"(?is)<(script|style|head|ix:header)\b.*?</\1>", " ", raw_html)
    s = re.sub(r'(?is)<div[^>]*display\s*:\s*none[^>]*>.*?</div>', " ", s)
    s = re.sub(r"(?is)<br\s*/?>", "\n", s)
    s = re.sub(r"(?is)</(p|div|tr|li|h[1-6]|section)>", "\n", s)
    s = re.sub(r"(?is)<(td|th)\b[^>]*>", " ", s)
    s = re.sub(r"(?is)</?(?:span|font|b|i|strong|em|u|a|sup|sub|ix:[^>\s]+)[^>]*>", "", s)
    s = re.sub(r"(?is)<[^>]+>", " ", s)
    s = html.unescape(s)
    s = s.replace("\xa0", " ").replace("\u200b", "").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    out = []
    for ln in s.splitlines():
        c = re.sub(r"[ \t]+", " ", ln).strip()
        if c:
            out.append(c)
    return out


def parse_dollar(raw: str) -> int | None:
    s = raw.replace("$", "").replace(",", "").strip().lower()
    m = re.match(r"^(\d+(?:\.\d+)?)\s*(million|billion)?", s)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2)
    if unit == "billion":
        val *= 1_000_000_000
    elif unit == "million":
        val *= 1_000_000
    return int(round(val))


def extract_pay_ratio_section(lines: list[str]) -> dict:
    """Locate the SEC Reg S-K Item 402(u) CEO Pay Ratio section and extract ratio, median pay, and CEO pay."""
    worker_re = r"median\s+(?:employee|associate|partner|teammate|team\s+member|compensated|worker)"
    ratio_cue_re = r"(?:[\-\s]to[\-\s]1\b|:\s*1\b)"

    # Find body occurrences of "pay ratio" (skip TOC in first 60 lines)
    candidate_blocks: list[str] = []
    for i, ln in enumerate(lines):
        if i < 60:
            continue
        if re.search(r"\b(?:ceo\s+)?pay\s+ratio\b", ln, flags=re.I) and len(ln) <= 95:
            chunk = "\n".join(lines[i : min(len(lines), i + 75)])
            if re.search(worker_re, chunk, flags=re.I) and re.search(ratio_cue_re, chunk, flags=re.I):
                candidate_blocks.append(chunk)

    # Fallback: scan full text for ratio-to-1 near "median"
    if not candidate_blocks:
        joined = "\n".join(lines)
        for m in re.finditer(worker_re, joined, flags=re.I):
            start = max(0, m.start() - 700)
            end = min(len(joined), m.end() + 2200)
            blk = joined[start:end]
            if re.search(ratio_cue_re, blk, flags=re.I):
                candidate_blocks.append(blk)
                break

    if not candidate_blocks:
        return {"ratio": None, "median_pay": None, "ceo_pay": None, "excerpt": None}

    # Prefer block containing dollar amounts + ratio
    best = max(candidate_blocks, key=lambda b: len(re.findall(r"\$\s?\d[\d,]+", b)))
    flat = re.sub(r"\s+", " ", best)

    # 1. Extract CEO-to-median ratio (supports up to 10,000,000:1, e.g. Tesla 2,522,203:1)
    # Use negative lookbehind (?<![\d,]) so multi-million ratios are NEVER truncated to trailing digits.
    ratio = None
    for pat in [
        r"(?:ratio\s+(?:of|was|is)\s+(?:approximately\s+)?|(?:estimated|approximately)\s+)(?<![\d,])([\d,]{1,10})(?:\.\d+)?\s*(?:[\-\s]to[\-\s]|:\s*)1\b",
        r"(?<![\d,])([\d,]{1,10})(?:\.\d+)?\s*(?:[\-\s]to[\-\s]|:\s*)1\b",
    ]:
        for m in re.finditer(pat, flat, flags=re.I):
            raw_digits = m.group(1).replace(",", "")
            if not raw_digits.isdigit():
                continue
            val = int(raw_digits)
            if 2 <= val <= 10_000_000:
                ratio = val
                break
        if ratio is not None:
            break

    # 2. Extract Median Employee Annual Total Compensation ($8,000 .. $900,000)
    median_pay = None
    med_patterns = [
        r"median(?:\s+20\d{2})?\s+(?:of\s+the\s+annual\s+total\s+compensation|annual\s+total\s+compensation|employee(?:'s)?|associate(?:'s)?|partner(?:'s)?|teammate(?:'s)?|team\s+member(?:'s)?|worker(?:'s)?)[^$.]{0,260}\$\s?([\d,]{5,9})",
        r"annual\s+(?:total\s+)?compensation\s+(?:of|for)\s+(?:our\s+|the\s+)?median[^$.]{0,220}\$\s?([\d,]{5,9})",
        r"\$\s?([\d,]{5,9})[^.]{0,120}median(?:\s+20\d{2})?\s+(?:annual|employee|associate|partner|teammate|team\s+member)",
    ]
    for pat in med_patterns:
        m = re.search(pat, flat, flags=re.I)
        if m:
            v = parse_dollar(m.group(1))
            if v and 8_000 <= v <= 900_000:
                median_pay = v
                break

    # 3. Extract CEO Annual Total Compensation directly from filing (NEVER back-compute as ratio * median)
    ceo_pay = None
    ceo_patterns = [
        r"(?:annual\s+total\s+compensation\s+(?:of|for)\s+(?:our\s+|the\s+)?(?:ceo|chief\s+executive\s+officer)|ceo(?:'s)?\s+(?:annual\s+)?total\s+compensation|chief\s+executive\s+officer(?:'s)?\s+(?:annual\s+)?total\s+compensation)[^$.]{0,140}\$\s?([\d,]+(?:\.\d+)?(?:\s*(?:million|billion))?)",
        r"(?:ceo|chief\s+executive\s+officer)[^$.]{0,100}was\s+\$\s?([\d,]+(?:\.\d+)?(?:\s*(?:million|billion))?)",
    ]
    for pat in ceo_patterns:
        m = re.search(pat, flat, flags=re.I)
        if m:
            v = parse_dollar(m.group(1))
            # Reject false match if equal to median_pay when ratio > 2 (e.g. Rivian prior)
            if v and v >= 100_000 and not (median_pay and v == median_pay and (ratio or 0) > 2):
                ceo_pay = v
                break

    # Only compute ratio if missing and both reported CEO and median figures are valid
    if median_pay and ceo_pay and not ratio and median_pay > 0 and ceo_pay >= median_pay:
        ratio = int(round(ceo_pay / median_pay))

    # Extract clean verbatim sentence containing ratio or median pay
    excerpt = None
    for sent in re.split(r"(?<=[.!?])\s+", flat):
        if re.search(ratio_cue_re, sent, flags=re.I) and 40 <= len(sent) <= 420:
            excerpt = sent.strip()
            break
    if not excerpt:
        for sent in re.split(r"(?<=[.!?])\s+", flat):
            if re.search(worker_re, sent, flags=re.I) and 50 <= len(sent) <= 420:
                excerpt = sent.strip()
                break

    return {"ratio": ratio, "median_pay": median_pay, "ceo_pay": ceo_pay, "excerpt": excerpt}


def audit_bonus_modifiers(lines: list[str]) -> tuple[str, str | None]:
    """
    Strictly audit CD&A text for explicit executive bonus modifiers tied to DEI/workforce
    representation/culture/human capital metrics.
    Eliminates generic English false positives like 'inclusive of salary' or 'for inclusion in this Proxy'.
    """
    # Require explicit incentive-plan/payout context (never bare 'compensation committee')
    bonus_re = re.compile(
        r"\b(?:annual\s+incentive(?:\s+plan|\s+program|\s+bonus)?|short-term\s+incentive|cash\s+bonus\s+plan|"
        r"executive\s+bonus|performance\s+modifier|esg\s+modifier|people\s+modifier|human\s+capital\s+modifier|"
        r"leadership\s+scorecard|individual\s+performance\s+factor|payout\s+modifier)\b",
        flags=re.I,
    )
    # Require explicit multi-word workforce/DEI/culture terms (NEVER standalone 'inclusion', 'inclusive', or 'equity')
    culture_re = re.compile(
        r"\b(?:workforce\s+diversity|diversity,?\s+equity|inclusion\s+and\s+diversity|diversity\s+and\s+inclusion|"
        r"representation\s+goals?|diversity\s+goals?|dei\s+(?:goals?|metrics?|modifier)|de&i|"
        r"human\s+capital\s+(?:goals?|metrics?|modifier|objectives?)|culture\s+and\s+people\s+goals?|"
        r"employee\s+engagement\s+(?:metric|goal)|workplace\s+safety\s+(?:metric|goal))\b",
        flags=re.I,
    )
    # Exclude proxy-statement boilerplate and pay-ratio prose
    exclude_re = re.compile(
        r"\b(?:for\s+inclusion\s+in\s+this\s+proxy|inclusive\s+of\s+salary|median\s+employee|pay\s+ratio)\b",
        flags=re.I,
    )
    removal_re = re.compile(
        r"\b(?:eliminated|removed|discontinued|no\s+longer\s+include|stopped\s+using)\b",
        flags=re.I,
    )

    best_active_sent = None
    best_removed_sent = None

    for ln in lines:
        if len(ln) < 60 or len(ln) > 750:
            continue
        if bonus_re.search(ln) and culture_re.search(ln) and not exclude_re.search(ln):
            for sent in re.split(r"(?<=[.!?])\s+", ln):
                if not (60 <= len(sent) <= 420):
                    continue
                if bonus_re.search(sent) and culture_re.search(sent) and not exclude_re.search(sent):
                    if removal_re.search(sent):
                        if not best_removed_sent:
                            best_removed_sent = sent.strip()
                    else:
                        if not best_active_sent:
                            best_active_sent = sent.strip()

    if best_removed_sent:
        return "explicitly_removed", best_removed_sent
    if best_active_sent:
        return "active", best_active_sent
    return "none", None


def fetch_say_on_pay_507(cik: str) -> dict:
    """
    Fetch the latest Form 8-K containing Item 5.07 (Annual Shareholder Meeting Vote Tally)
    and extract exact Say-on-Pay approval % and shareholder dissent %.
    """
    sub_url = f"https://data.sec.gov/submissions/CIK{cik}.json"
    raw = sec_fetch_cached(sub_url, CACHE_PROXY, f"sub_{cik}.json")
    data = json.loads(raw)
    rec = data["filings"]["recent"]
    cik_int = str(int(cik))

    candidates = []
    for i, form in enumerate(rec.get("form", [])):
        if form in ("8-K", "8-K/A"):
            raw_items = rec["items"][i]
            items = [x.strip() for x in raw_items.split(",")] if isinstance(raw_items, str) else list(raw_items or [])
            if "5.07" in items:
                candidates.append(
                    {
                        "date": rec["reportDate"][i] or rec["filingDate"][i],
                        "accession": rec["accessionNumber"][i],
                        "doc": rec["primaryDocument"][i],
                    }
                )
        if len(candidates) >= 3:
            break

    for c in candidates:
        acc_nd = c["accession"].replace("-", "")
        doc_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nd}/{c['doc']}"
        try:
            doc_html = sec_fetch_cached(doc_url, CACHE_8K, f"{acc_nd}.htm")
        except Exception:
            continue
        lines = clean_html_lines(doc_html)
        joined = "\n".join(lines)

        # Find the Say-on-Pay proposal block ("advisory vote ... executive compensation" / "named executive officers")
        m = re.search(
            r"(?:advisory\s+(?:vote|approval|resolution)[^.\n]{0,120}(?:executive\s+compensation|named\s+executive\s+officers)|"
            r"approve,?\s+on\s+an\s+advisory\s+basis,?\s+the\s+compensation|"
            r"say[- ]on[- ]pay)",
            joined,
            flags=re.I,
        )
        if not m:
            continue
        block = joined[m.start() : min(len(joined), m.start() + 1400)]
        # Stop at next Proposal if present
        nxt = re.search(r"(?i)\n\s*(?:proposal\s+\d|item\s+\d|3\.|4\.|5\.)", block[40:])
        if nxt:
            block = block[: 40 + nxt.start()]

        # Extract large vote integers (>= 1,000,000 or >= 100,000) in order: typically For, Against, Abstain, Broker Non-Votes
        nums = [int(x.replace(",", "")) for x in re.findall(r"\b(\d{1,3}(?:,\d{3}){2,4})\b", block)]
        # Make sure we didn't grab years/footnotes; first two big numbers in a standard 5.07 table are Votes For and Votes Against
        if len(nums) >= 2:
            votes_for, votes_against = nums[0], nums[1]
            # Sanity check: For + Against should be > 1,000,000 and approval between 20% and 99.9%
            total = votes_for + votes_against
            if total > 500_000:
                approval = round((votes_for / total) * 100.0, 1)
                dissent = round(100.0 - approval, 1)
                if 15.0 <= approval <= 99.9:
                    return {
                        "date": c["date"],
                        "approval_pct": approval,
                        "dissent_pct": dissent,
                        "url": doc_url,
                    }
    return {"date": None, "approval_pct": None, "dissent_pct": None, "url": None}


def run_proxy_audit() -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    companies = [dict(r) for r in conn.execute("SELECT * FROM companies ORDER BY name").fetchall()]
    print(f"Running Proxy 'Skin in the Game' Audit (DEF 14A + 8-K Item 5.07) across {len(companies)} companies...")

    ratios_found = 0
    sop_found = 0
    mod_removed = 0

    for comp in companies:
        cid = comp["id"]
        proxies = conn.execute(
            """
            SELECT occurred_at, filed_at, primary_source_url
            FROM signal_events
            WHERE company_id = ? AND source_type = 'sec_def14a'
            ORDER BY filed_at DESC
            LIMIT 2
            """,
            (cid,),
        ).fetchall()

        latest_pr = dict(proxies[0]) if len(proxies) >= 1 else None
        prior_pr = dict(proxies[1]) if len(proxies) >= 2 else None

        latest_res = {"ratio": None, "median_pay": None, "ceo_pay": None, "excerpt": None}
        prior_res = {"ratio": None, "median_pay": None, "ceo_pay": None, "excerpt": None}
        mod_latest, mod_latest_ex = "none", None
        mod_prior, mod_prior_ex = "none", None

        if latest_pr:
            fy_l = latest_pr["filed_at"][:4]
            try:
                raw_l = sec_fetch_cached(latest_pr["primary_source_url"], CACHE_PROXY, f"{cid}_{fy_l}_def14a.htm")
                lines_l = clean_html_lines(raw_l)
                latest_res = extract_pay_ratio_section(lines_l)
                mod_latest, mod_latest_ex = audit_bonus_modifiers(lines_l)
            except Exception as exc:
                print(f"  [WARN] {comp['ticker']} latest proxy error: {exc}")

        if prior_pr:
            fy_p = prior_pr["filed_at"][:4]
            try:
                raw_p = sec_fetch_cached(prior_pr["primary_source_url"], CACHE_PROXY, f"{cid}_{fy_p}_def14a.htm")
                lines_p = clean_html_lines(raw_p)
                prior_res = extract_pay_ratio_section(lines_p)
                mod_prior, mod_prior_ex = audit_bonus_modifiers(lines_p)
            except Exception as exc:
                print(f"  [WARN] {comp['ticker']} prior proxy error: {exc}")

        # NEVER infer "removed" purely from absence; only mark "removed" on explicit proxy statement of removal.
        if mod_latest == "explicitly_removed":
            mod_shift = "removed"
            mod_removed += 1
            mod_excerpt = mod_latest_ex
        elif mod_prior == "active" and mod_latest == "none":
            mod_shift = "prior_only"
            mod_excerpt = mod_prior_ex
        elif mod_prior == "none" and mod_latest == "active":
            mod_shift = "added"
            mod_excerpt = mod_latest_ex
        elif mod_latest == "active":
            mod_shift = "retained"
            mod_excerpt = mod_latest_ex
        else:
            mod_shift = "none"
            mod_excerpt = None

        sop = fetch_say_on_pay_507(comp["cik"])

        if latest_res["ratio"] is not None:
            ratios_found += 1
        if sop["approval_pct"] is not None:
            sop_found += 1

        conn.execute(
            """
            INSERT INTO proxy_governance (
                company_id, prior_proxy_fy, latest_proxy_fy, prior_proxy_url, latest_proxy_url,
                ceo_pay_ratio_prior, ceo_pay_ratio_latest,
                median_worker_pay_prior, median_worker_pay_latest,
                ceo_total_comp_prior, ceo_total_comp_latest,
                bonus_modifier_prior, bonus_modifier_latest, bonus_modifier_shift, bonus_modifier_excerpt,
                pay_ratio_excerpt, say_on_pay_date, say_on_pay_approval_pct, say_on_pay_dissent_pct, say_on_pay_url,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id) DO UPDATE SET
                prior_proxy_fy=excluded.prior_proxy_fy,
                latest_proxy_fy=excluded.latest_proxy_fy,
                prior_proxy_url=excluded.prior_proxy_url,
                latest_proxy_url=excluded.latest_proxy_url,
                ceo_pay_ratio_prior=excluded.ceo_pay_ratio_prior,
                ceo_pay_ratio_latest=excluded.ceo_pay_ratio_latest,
                median_worker_pay_prior=excluded.median_worker_pay_prior,
                median_worker_pay_latest=excluded.median_worker_pay_latest,
                ceo_total_comp_prior=excluded.ceo_total_comp_prior,
                ceo_total_comp_latest=excluded.ceo_total_comp_latest,
                bonus_modifier_prior=excluded.bonus_modifier_prior,
                bonus_modifier_latest=excluded.bonus_modifier_latest,
                bonus_modifier_shift=excluded.bonus_modifier_shift,
                bonus_modifier_excerpt=excluded.bonus_modifier_excerpt,
                pay_ratio_excerpt=excluded.pay_ratio_excerpt,
                say_on_pay_date=excluded.say_on_pay_date,
                say_on_pay_approval_pct=excluded.say_on_pay_approval_pct,
                say_on_pay_dissent_pct=excluded.say_on_pay_dissent_pct,
                say_on_pay_url=excluded.say_on_pay_url,
                updated_at=excluded.updated_at
            """,
            (
                cid,
                f"{prior_pr['filed_at'][:4]} Proxy" if prior_pr else None,
                f"{latest_pr['filed_at'][:4]} Proxy" if latest_pr else None,
                prior_pr["primary_source_url"] if prior_pr else None,
                latest_pr["primary_source_url"] if latest_pr else None,
                prior_res["ratio"],
                latest_res["ratio"],
                prior_res["median_pay"],
                latest_res["median_pay"],
                prior_res["ceo_pay"],
                latest_res["ceo_pay"],
                mod_prior,
                mod_latest,
                mod_shift,
                mod_excerpt,
                latest_res["excerpt"],
                sop["date"],
                sop["approval_pct"],
                sop["dissent_pct"],
                sop["url"],
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        r_str = f"{latest_res['ratio']}:1" if latest_res["ratio"] else "—"
        m_str = f"${latest_res['median_pay']:,}" if latest_res["median_pay"] else "—"
        s_str = f"{sop['approval_pct']}% for ({sop['dissent_pct']}% dissent)" if sop["approval_pct"] is not None else "—"
        print(f"  → [{comp['ticker']:5s}] Ratio {r_str:>7s} | Median {m_str:>10s} | Bonus Mod: {mod_shift:8s} | Say-on-Pay: {s_str}")

    conn.commit()
    conn.close()
    print(f"\n✓ Proxy Audit complete: {ratios_found}/{len(companies)} pay ratios, {sop_found}/{len(companies)} Say-on-Pay votes, {mod_removed} DEI/culture bonus modifiers removed.")


if __name__ == "__main__":
    run_proxy_audit()
