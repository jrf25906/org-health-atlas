#!/usr/bin/env python3
"""
Org-Health Atlas — Phase A: 10-K Human Capital "Say vs. Do" Rhetoric Diff Engine

Downloads the last two annual Form 10-K filings for each tracked company (with local cache),
extracts the verbatim Item 1 Human Capital section, cross-checks official headcount via
prose + SEC XBRL CompanyFacts, quantifies thematic rhetoric shifts (DEI, AI, Efficiency,
RTO/Hybrid, Pay/Wellbeing, Labor/Safety), and surfaces verbatim "Quietly Added" and
"Quietly Dropped" clauses.
"""

from __future__ import annotations

import difflib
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
CACHE_DIR = ROOT / "data" / "cache_10k"
EXPORT_PATH = ROOT / "web" / "public" / "data" / "atlas.json"

USER_AGENT = "OrgHealthAtlas/0.1 (research@orghealthatlas.local)"
REQUEST_DELAY_SEC = 0.18

THEMES: list[tuple[str, str, str]] = [
    (
        "dei_belonging",
        "DEI & Belonging",
        # Exclude standalone 'equity' / 'equitable' so stock equity awards never inflate DEI counts
        r"\b(?:diversity|diverse|belonging|underrepresented|dei|de&i|racial|equal\s+opportunity|inclusion\s+and\s+diversity|diversity\s+and\s+inclusion|diversity,?\s+equity|inclusive\s+(?:culture|workplace|environment|workforce))\b",
    ),
    (
        "ai_automation",
        "AI & Automation",
        r"\b(?:artificial\s+intelligence|generative\s+ai|\bai\b|machine\s+learning|automation|automated)\b",
    ),
    (
        "efficiency_restruct",
        "Efficiency & Restructuring",
        r"\b(?:restructur\w*|workforce\s+reduction|reduction\s+in\s+force|cost\s+reduction|streamlin\w*|efficienc\w*|realign\w*|layoff\w*|right-?siz\w*)\b",
    ),
    (
        "workplace_rto",
        "RTO & Workplace Mode",
        r"\b(?:return\s+to\s+office|in-person|in\s+person|hybrid|remote\s+work|flexible\s+work|on-site|onsite|office\s+attendance)\b",
    ),
    (
        "pay_wellbeing",
        "Pay & Wellbeing",
        r"\b(?:compensation|benefits|well-?being|mental\s+health|health\s+care|healthcare|tuition|parental\s+leave|minimum\s+wage|equity\s+award)\b",
    ),
    (
        "labor_safety",
        "Safety, Retention & Labor",
        r"\b(?:safety|injury|union\w*|collective\s+bargaining|turnover|retention|attrition|engagement|listening|survey)\b",
    ),
]

HIGH_SIGNAL_CLAUSE_RE = re.compile(
    r"\b(?:diversity|diverse|inclusion|inclusive|equity|belonging|underrepresented|dei|racial|women|"
    r"artificial\s+intelligence|\bai\b|automation|restructur\w*|workforce\s+reduction|layoff|streamlin\w*|efficienc\w*|"
    r"return\s+to\s+office|in-person|hybrid|remote|flexible|union\w*|collective\s+bargaining|safety|turnover|retention|"
    r"culture|values|headcount|employees|partners|team\s+members|store\s+closure|layoffs|merit)\b",
    flags=re.I,
)


def sec_get_cached(url: str, cache_name: str) -> str:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cpath = CACHE_DIR / cache_name
    if cpath.exists() and cpath.stat().st_size > 500:
        return cpath.read_text(encoding="utf-8", errors="ignore")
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
    cpath.write_text(raw, encoding="utf-8")
    return raw


def html_to_lines(raw_html: str) -> list[str]:
    # Strip hidden iXBRL header and script/style blocks
    cleaned = re.sub(r"(?is)<(script|style|head|ix:header)\b.*?</\1>", " ", raw_html)
    # Remove hidden display:none divs often used for XBRL metadata
    cleaned = re.sub(r'(?is)<div[^>]*display\s*:\s*none[^>]*>.*?</div>', " ", cleaned)
    cleaned = re.sub(r"(?is)<br\s*/?>", "\n", cleaned)
    cleaned = re.sub(r"(?is)</(p|div|tr|li|h[1-6]|section)>", "\n", cleaned)
    cleaned = re.sub(r"(?is)<(td|th)\b[^>]*>", " ", cleaned)
    # Strip inline spans/iXBRL tags without injecting stray mid-word spaces (e.g. "emplo<span>yees</span>")
    cleaned = re.sub(r"(?is)</?(?:span|font|b|i|strong|em|u|a|sup|sub|ix:[^>\s]+)[^>]*>", "", cleaned)
    cleaned = re.sub(r"(?is)<[^>]+>", " ", cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = cleaned.replace("\xa0", " ").replace("\u200b", "").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    lines = []
    for ln in cleaned.splitlines():
        s = re.sub(r"[ \t]+", " ", ln).strip()
        if s:
            lines.append(s)
    return lines


def extract_human_capital_section(lines: list[str]) -> str:
    """
    Locate the real Item 1 Human Capital section in a 10-K (skipping Table of Contents
    and Risk Factors) and return its clean prose paragraphs.
    """
    heading_re = re.compile(
        r"^(?:human\s+capital(?:\s+resources|\s+management|\s+and\s+culture|\s+overview)?|"
        r"sustainability\s+and\s+human\s+capital(?:\s+management)?|"
        r"culture\s+and\s+workforce|focus\s+on\s+our\s+people|"
        r"our\s+people|our\s+partners|our\s+team|team\s+members|"
        r"employees(?:\s+and\s+human\s+capital(?:\s+resources)?)?|"
        r"workforce|people\s+and\s+culture)$",
        flags=re.I,
    )
    stop_re = re.compile(
        r"^(?:item\s+1a\b|item\s+1b\b|item\s+1c\b|item\s+2\b|risk\s+factors\b|"
        r"information\s+about\s+our\s+executive\s+officers|executive\s+officers\s+of|"
        r"available\s+information|government\s+regulation|governmental\s+regulation|"
        r"environmental(?:\s+matters|\s+and\s+regulatory)?|intellectual\s+property|"
        r"patents\s+and\s+trademarks|seasonality|competition\b|raw\s+materials|supply\s+chain|"
        r"international\s+operations|corporate\s+information|properties\b)",
        flags=re.I,
    )
    risk_factors_idx = len(lines)
    # Find where Item 1A Risk Factors actually begins (skipping TOC hits in first 200 lines)
    for i, ln in enumerate(lines):
        if i > 180 and re.match(r"(?i)^item\s+1a\.?\s*risk\s+factors\b", ln):
            risk_factors_idx = i
            break

    # Candidate heading indices in Item 1 (before Item 1A)
    candidates: list[int] = []
    for i in range(len(lines)):
        if i >= risk_factors_idx:
            break
        ln = lines[i].rstrip(":.").strip()
        if heading_re.match(ln):
            # Verify it is followed by real prose within next 6 lines (not a TOC list of short items/numbers)
            next_block = lines[i + 1 : i + 10]
            prose_chars = sum(len(x) for x in next_block if len(x) > 75)
            if prose_chars >= 180:
                candidates.append(i)

    # Fallback: look for bolded/inline "Human Capital" paragraph opener inside Item 1 (e.g. GM)
    if not candidates:
        for i in range(min(risk_factors_idx, len(lines))):
            if i < 50:
                continue
            if re.match(r"(?i)^human\s+capital\b", lines[i]):
                next_block = lines[i : i + 10]
                if sum(len(x) for x in next_block if len(x) > 75) >= 180:
                    candidates.append(i)

    if not candidates:
        return ""

    # Pick the best candidate (prefer one with the highest employee/workforce keyword density in following 40 lines)
    best_text = ""
    best_score = -1
    for start in candidates:
        collected = []
        total_chars = 0
        # If the heading line itself contains inline prose (e.g. "Human Capital The foundation of GM's..."), include it!
        if len(lines[start]) > 80:
            collected.append(re.sub(r"(?i)^human\s+capital(?:\s+resources|\s+management)?\s*", "", lines[start]).strip())
            total_chars += len(collected[-1])
        for j in range(start + 1, min(risk_factors_idx, start + 180)):
            ln = lines[j]
            # Only treat a line as a section-boundary stop if it looks like a real heading (short line)
            if len(ln) <= 78 and stop_re.match(ln) and total_chars > 500:
                break
            # Skip standalone page numbers / headers like "Table of Contents" or "2025 Form 10-K | 12"
            if re.match(r"(?i)^(table\s+of\s+contents|\d{1,3}|.*\bform\s+10-k\b.*)$", ln) and len(ln) < 60:
                continue
            collected.append(ln)
            total_chars += len(ln)
            if total_chars > 22000:
                break
        blob = "\n".join(collected)
        low = blob.lower()
        score = (
            low.count("employee") * 3
            + low.count("workforce") * 3
            + low.count("partner") * 2
            + low.count("team member") * 2
            + low.count("compensation") * 2
            + low.count("talent") * 2
            + low.count("culture") * 2
        )
        if score > best_score:
            best_score = score
            best_text = blob

    return best_text.strip()


def fetch_xbrl_headcounts(cik: str) -> dict[str, int]:
    """Fetch official SEC XBRL dei:EntityNumberOfEmployees by fiscal year."""
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
    try:
        raw = sec_get_cached(url, f"facts_{cik}.json")
        data = json.loads(raw)
        units = data.get("facts", {}).get("dei", {}).get("EntityNumberOfEmployees", {}).get("units", {})
        by_year: dict[str, tuple[str, int]] = {}
        for entries in units.values():
            for e in entries:
                val = e.get("val")
                end = str(e.get("end", ""))
                filed = str(e.get("filed", ""))
                if isinstance(val, (int, float)) and val >= 500 and len(end) >= 4:
                    yr = end[:4]
                    if yr not in by_year or filed > by_year[yr][0]:
                        by_year[yr] = (filed, int(round(val)))
        return {yr: v for yr, (_, v) in by_year.items()}
    except Exception:
        return {}


def extract_headcount_from_prose(text: str) -> int | None:
    """Extract global employee headcount from Human Capital prose."""
    # Check million pattern explicitly (e.g., Amazon 1.56 million, Walmart 2.1 million associates)
    m_mil = re.search(
        r"(?:approximately|about|over)?\s*(\d+(?:\.\d+)?)\s+million\s+(?:[a-z,\-]+\s+){0,5}(?:employees|team\s+members|associates|teammates|partners|people)",
        text,
        flags=re.I,
    )
    if m_mil:
        val = int(round(float(m_mil.group(1)) * 1_000_000))
        if 100_000 <= val <= 5_000_000:
            return val

    # Check split hourly + salaried disclosure (e.g., GM: 88,000 hourly and 68,000 salaried)
    m_split = re.search(
        r"([\d,]{4,7})\s*(?:\(\d+%\)\s*)?hourly\s+employees\s+and\s+(?:approximately\s+)?([\d,]{4,7})\s*(?:\(\d+%\)\s*)?salaried\s+employees",
        text,
        flags=re.I,
    )
    if m_split:
        h = int(m_split.group(1).replace(",", ""))
        s = int(m_split.group(2).replace(",", ""))
        if 2000 <= h + s <= 2_000_000:
            return h + s

    # Check "(in thousands)" Total Company table disclosure (e.g., Ford: "Total Company 171 169")
    if re.search(r"\(in\s+thousands\)", text, flags=re.I):
        m_tbl = re.search(r"total\s+company\s+([\d,]+)\s+([\d,]+)", text, flags=re.I)
        if m_tbl:
            latest_k = int(m_tbl.group(2).replace(",", ""))
            if 5 <= latest_k <= 3000:
                return latest_k * 1000

    patterns = [
        r"(?:global\s+workforce|employee\s+headcount|workforce)(?:\s+worldwide)?\s+(?:of|was|totaled)\s+(?:approximately\s+|about\s+)?([\d,]{4,9})",
        r"(?:employed|had)\s+(?:approximately\s+|about\s+|nearly\s+|over\s+)?([\d,]{4,9})\s+(?:[a-z,\-]+\s+){0,6}(?:employees|team\s+members|associates|teammates|partners|people|full-time\s+equivalent)",
        r"(?:approximately|about|nearly|over|total\s+of)\s+([\d,]{4,9})\s+(?:[a-z,\-]+\s+){0,5}(?:employees|team\s+members|associates|teammates|partners|people|full-time\s+equivalent)",
        r"([\d,]{4,9})\s+(?:full-time\s+equivalent|full-time\s+and\s+part-time|global|total|worldwide)\s+(?:employees|team\s+members|associates|teammates|partners|people)",
    ]

    candidates = []
    for pat in patterns:
        for m in re.finditer(pat, text, flags=re.I):
            # Restrict negative context check to the SAME sentence so adjacent sentences (e.g. stock ownership) don't disqualify headcount
            sent_start = max(text.rfind(".", 0, m.start()), text.rfind("\n", 0, m.start())) + 1
            sent_end_dot = text.find(".", m.end())
            sent_end_nl = text.find("\n", m.end())
            ends = [e for e in (sent_end_dot, sent_end_nl) if e != -1]
            sent_end = min(ends) if ends else len(text)
            ctx = text[sent_start:sent_end].lower()
            if any(bad in ctx for bad in ["grant", "stock", "eligible", "tuition", "scholarship", "participat", "received", "award", "advanc", "uaw", "represented by"]):
                continue
            raw_num = m.group(1).replace(",", "")
            if raw_num.isdigit():
                n = int(raw_num)
                if 2000 <= n <= 3_000_000:
                    candidates.append(n)
    return max(candidates) if candidates else None


def split_sentences(text: str) -> list[str]:
    # Join wrapped lines inside prose while preserving paragraph breaks
    paras = [p.strip() for p in text.split("\n") if len(p.strip()) >= 50]
    sents: list[str] = []
    for p in paras:
        # Protect common abbreviations before splitting
        safe = re.sub(r"\b(U\.S|Inc|Corp|Mr|Ms|Dr|No|St|vs|etc)\.", r"\1<DOT>", p)
        parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\"“])", safe)
        for s in parts:
            s = s.replace("<DOT>", ".").strip()
            s = re.sub(r"\s+", " ", s)
            if 55 <= len(s) <= 440:
                sents.append(s)
    return sents


def norm_for_compare(s: str) -> str:
    # Normalize years and pure numbers so "As of May 31, 2025..." vs "As of May 31, 2026..." isn't flagged as a rhetoric deletion
    s = s.lower()
    s = re.sub(r"\b20\d{2}\b", "<YEAR>", s)
    s = re.sub(r"\b\d[\d,\.%]*\b", "<NUM>", s)
    s = re.sub(r"[^a-z0-9<>\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def diff_clauses(prior_text: str, latest_text: str) -> tuple[list[dict], list[dict]]:
    prior_sents = split_sentences(prior_text)
    latest_sents = split_sentences(latest_text)

    prior_norm = [norm_for_compare(s) for s in prior_sents]
    latest_norm = [norm_for_compare(s) for s in latest_sents]

    def find_unique(source_sents: list[str], source_norm: list[str], target_norm: list[str]) -> list[dict]:
        uniq = []
        seen = set()
        for raw, n_s in zip(source_sents, source_norm):
            if n_s in seen or len(n_s) < 35:
                continue
            seen.add(n_s)
            best_sim = 0.0
            for t_s in target_norm:
                # Fast length check before SequenceMatcher
                if abs(len(n_s) - len(t_s)) > max(len(n_s), len(t_s)) * 0.65:
                    continue
                sim = difflib.SequenceMatcher(None, n_s, t_s).ratio()
                if sim > best_sim:
                    best_sim = sim
                    if best_sim >= 0.62:
                        break
            if best_sim < 0.56:
                hits = HIGH_SIGNAL_CLAUSE_RE.findall(raw)
                # Score by cultural/strategic relevance
                signal_tags = []
                for key, label, pat in THEMES:
                    if re.search(pat, raw, flags=re.I):
                        signal_tags.append(label)
                relevance = len(hits) * 3 + len(signal_tags) * 4 + (2 if 85 <= len(raw) <= 300 else 0)
                uniq.append(
                    {
                        "text": raw,
                        "themes": signal_tags[:2],
                        "relevance": relevance,
                    }
                )
        uniq.sort(key=lambda x: (-x["relevance"], -len(x["text"])))
        return uniq[:4]

    added = find_unique(latest_sents, latest_norm, prior_norm)
    dropped = find_unique(prior_sents, prior_norm, latest_norm)
    return added, dropped


def count_themes(prior_text: str, latest_text: str, prior_words: int, latest_words: int) -> list[dict]:
    out = []
    p_k = max(0.1, prior_words / 1000.0)
    l_k = max(0.1, latest_words / 1000.0)
    for key, label, pat in THEMES:
        p_cnt = len(re.findall(pat, prior_text, flags=re.I))
        l_cnt = len(re.findall(pat, latest_text, flags=re.I))
        p_rate = round(p_cnt / p_k, 1)
        l_rate = round(l_cnt / l_k, 1)
        delta = l_cnt - p_cnt
        rate_delta = round(l_rate - p_rate, 1)
        pct = None
        if p_cnt > 0:
            pct = int(round(((l_cnt - p_cnt) / p_cnt) * 100))
        elif l_cnt > 0:
            pct = 100
        out.append(
            {
                "key": key,
                "label": label,
                "prior": p_cnt,
                "latest": l_cnt,
                "delta": delta,
                "delta_pct": pct,
                "prior_per_1k": p_rate,
                "latest_per_1k": l_rate,
                "rate_delta": rate_delta,
            }
        )
    return out


def build_rhetoric_headline(
    company_name: str,
    themes: list[dict],
    hc_delta_pct: float | None,
    word_delta_pct: int,
    dropped_count: int,
    added_count: int,
) -> tuple[int, str]:
    """
    Score pure rhetoric shift using symmetric per-1,000-word rate changes across ALL 6 themes
    (strictly separated from headcount contraction and free of clause-cap padding).
    """
    tmap = {t["key"]: t for t in themes}
    dei = tmap["dei_belonging"]
    ai = tmap["ai_automation"]
    eff = tmap["efficiency_restruct"]
    rto = tmap["workplace_rto"]

    # Symmetric per-1,000-word rate shift across all 6 cultural lenses (no headcount leakage, no free clause points)
    total_rate_shift = sum(abs(t["rate_delta"]) for t in themes)
    length_penalty = min(20, int(abs(word_delta_pct) * 0.3)) if abs(word_delta_pct) >= 25 else 0
    score = int(round(min(100, total_rate_shift * 2.8 + length_penalty)))

    cues = []
    if word_delta_pct <= -40:
        cues.append(f"Human Capital section cut {abs(word_delta_pct)}% in length (rate-adjusted)")
    if dei["prior"] >= 3 and dei["rate_delta"] <= -2.5:
        cues.append(f"DEI density fell {dei['prior_per_1k']}→{dei['latest_per_1k']}/1k words ({dei['prior']}→{dei['latest']})")
    elif dei["rate_delta"] >= 2.5:
        cues.append(f"DEI density rose {dei['prior_per_1k']}→{dei['latest_per_1k']}/1k words")

    if ai["delta"] >= 2:
        cues.append(f"AI/Automation mentions rose ({ai['prior']}→{ai['latest']})")

    if eff["delta"] >= 2:
        cues.append(f"Efficiency/Restructuring language expanded ({eff['prior']}→{eff['latest']})")

    if rto["delta"] >= 1:
        cues.append(f"In-person / RTO mentions rose ({rto['prior']}→{rto['latest']})")

    if not cues:
        if abs(word_delta_pct) >= 20:
            verb = "expanded" if word_delta_pct > 0 else "trimmed"
            cues.append(f"Human Capital disclosure {verb} {abs(word_delta_pct)}% with steady thematic mix")
        else:
            cues.append("Human Capital framing remained steady year-over-year")

    headline = "; ".join(cues[:2])
    headline = headline[0].upper() + headline[1:] + "."
    return score, headline


def run_human_capital_diff() -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    companies = [dict(r) for r in conn.execute("SELECT * FROM companies ORDER BY name").fetchall()]
    diffs_by_company: dict[str, dict] = {}

    for comp in companies:
        cid = comp["id"]
        rows = conn.execute(
            """
            SELECT occurred_at, filed_at, primary_source_url
            FROM signal_events
            WHERE company_id = ? AND source_type = 'sec_10k'
            ORDER BY filed_at DESC
            LIMIT 2
            """,
            (cid,),
        ).fetchall()

        if len(rows) < 2:
            print(f"[SKIP] {comp['name']}: fewer than two 10-Ks stored")
            continue

        latest_row, prior_row = dict(rows[0]), dict(rows[1])
        latest_fy = latest_row["occurred_at"][:4]
        prior_fy = prior_row["occurred_at"][:4]

        print(f"→ Diffing 10-K Human Capital for {comp['name']} (FY{prior_fy} → FY{latest_fy})...")

        latest_html = sec_get_cached(latest_row["primary_source_url"], f"{cid}_{latest_fy}_10k.htm")
        prior_html = sec_get_cached(prior_row["primary_source_url"], f"{cid}_{prior_fy}_10k.htm")

        latest_hc = extract_human_capital_section(html_to_lines(latest_html))
        prior_hc = extract_human_capital_section(html_to_lines(prior_html))

        latest_words = len(latest_hc.split())
        prior_words = len(prior_hc.split())

        # Headcount: prefer official XBRL EntityNumberOfEmployees when both years exist, else prose
        xbrl_hc = fetch_xbrl_headcounts(comp["cik"])
        prose_latest = extract_headcount_from_prose(latest_hc)
        prose_prior = extract_headcount_from_prose(prior_hc)
        if latest_fy in xbrl_hc and prior_fy in xbrl_hc:
            latest_headcount = xbrl_hc[latest_fy]
            prior_headcount = xbrl_hc[prior_fy]
        else:
            latest_headcount = prose_latest or xbrl_hc.get(latest_fy)
            prior_headcount = prose_prior or xbrl_hc.get(prior_fy)

        hc_delta_pct = None
        if latest_headcount and prior_headcount and prior_headcount > 0:
            hc_delta_pct = round(((latest_headcount - prior_headcount) / prior_headcount) * 100.0, 1)

        themes = count_themes(prior_hc, latest_hc, prior_words, latest_words)
        added, dropped = diff_clauses(prior_hc, latest_hc)
        word_delta_pct = int(round(((latest_words - prior_words) / max(1, prior_words)) * 100))

        shift_score, headline = build_rhetoric_headline(
            comp["name"], themes, hc_delta_pct, word_delta_pct, len(dropped), len(added)
        )

        print(
            f"   Words: {prior_words}→{latest_words} | Headcount: {prior_headcount}→{latest_headcount} "
            f"({hc_delta_pct}%) | Shift {shift_score} | +{len(added)}/-{len(dropped)} clauses"
        )
        print(f"   Read: {headline}")

        diff_obj = {
            "company_id": cid,
            "prior_fy": f"FY{prior_fy}",
            "latest_fy": f"FY{latest_fy}",
            "prior_filed_at": prior_row["filed_at"],
            "latest_filed_at": latest_row["filed_at"],
            "prior_url": prior_row["primary_source_url"],
            "latest_url": latest_row["primary_source_url"],
            "prior_word_count": prior_words,
            "latest_word_count": latest_words,
            "word_delta_pct": word_delta_pct,
            "prior_headcount": prior_headcount,
            "latest_headcount": latest_headcount,
            "headcount_delta_pct": hc_delta_pct,
            "rhetoric_shift_score": shift_score,
            "headline": headline,
            "themes": themes,
            "added_clauses": added,
            "dropped_clauses": dropped,
        }
        diffs_by_company[cid] = diff_obj

        conn.execute(
            """
            INSERT INTO human_capital_diffs (
                company_id, prior_fy, latest_fy, prior_filed_at, latest_filed_at,
                prior_url, latest_url, prior_word_count, latest_word_count,
                prior_headcount, latest_headcount, headcount_delta_pct,
                rhetoric_shift_score, headline, themes_json, added_clauses_json, dropped_clauses_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id) DO UPDATE SET
                prior_fy=excluded.prior_fy,
                latest_fy=excluded.latest_fy,
                prior_filed_at=excluded.prior_filed_at,
                latest_filed_at=excluded.latest_filed_at,
                prior_url=excluded.prior_url,
                latest_url=excluded.latest_url,
                prior_word_count=excluded.prior_word_count,
                latest_word_count=excluded.latest_word_count,
                prior_headcount=excluded.prior_headcount,
                latest_headcount=excluded.latest_headcount,
                headcount_delta_pct=excluded.headcount_delta_pct,
                rhetoric_shift_score=excluded.rhetoric_shift_score,
                headline=excluded.headline,
                themes_json=excluded.themes_json,
                added_clauses_json=excluded.added_clauses_json,
                dropped_clauses_json=excluded.dropped_clauses_json,
                updated_at=excluded.updated_at
            """,
            (
                cid,
                diff_obj["prior_fy"],
                diff_obj["latest_fy"],
                diff_obj["prior_filed_at"],
                diff_obj["latest_filed_at"],
                diff_obj["prior_url"],
                diff_obj["latest_url"],
                prior_words,
                latest_words,
                prior_headcount,
                latest_headcount,
                hc_delta_pct,
                shift_score,
                headline,
                json.dumps(themes),
                json.dumps(added),
                json.dumps(dropped),
                datetime.now(timezone.utc).isoformat(),
            ),
        )

    conn.commit()
    conn.close()

    # Merge human_capital_diff into web/public/data/atlas.json
    if EXPORT_PATH.exists():
        bundle = json.loads(EXPORT_PATH.read_text(encoding="utf-8"))
        for c in bundle["companies"]:
            c["human_capital_diff"] = diffs_by_company.get(c["id"])

        # Add high-level Say-vs-Do summary metrics
        valid_diffs = [d for d in diffs_by_company.values() if d["latest_word_count"] > 0]
        total_dei_prior = sum(next(t["prior"] for t in d["themes"] if t["key"] == "dei_belonging") for d in valid_diffs)
        total_dei_latest = sum(next(t["latest"] for t in d["themes"] if t["key"] == "dei_belonging") for d in valid_diffs)
        total_ai_prior = sum(next(t["prior"] for t in d["themes"] if t["key"] == "ai_automation") for d in valid_diffs)
        total_ai_latest = sum(next(t["latest"] for t in d["themes"] if t["key"] == "ai_automation") for d in valid_diffs)

        bundle["summary"]["ten_k_diffs_analyzed"] = len(valid_diffs)
        bundle["summary"]["dei_mentions_prior"] = total_dei_prior
        bundle["summary"]["dei_mentions_latest"] = total_dei_latest
        bundle["summary"]["ai_mentions_prior"] = total_ai_prior
        bundle["summary"]["ai_mentions_latest"] = total_ai_latest
        bundle["generated_at"] = datetime.now(timezone.utc).isoformat()

        EXPORT_PATH.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
        print(
            f"\n✓ Merged {len(valid_diffs)} 10-K Human Capital diffs into {EXPORT_PATH}\n"
            f"  Across roster: DEI mentions {total_dei_prior} → {total_dei_latest} | AI mentions {total_ai_prior} → {total_ai_latest}"
        )


if __name__ == "__main__":
    run_human_capital_diff()
