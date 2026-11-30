#!/usr/bin/env python3
"""
Org-Health Atlas — Live SEC EDGAR Ingestion + Deterministic Skeptic Verifier

Pulls real primary regulatory filings from SEC EDGAR (no API key, no scraping hacks)
for the seed roster, inspects actual 8-K document text to separate true leadership
departures / restructurings from routine compensation or governance noise, stores
normalized SignalEvents in SQLite, and exports a clean JSON bundle for the Atlas UI.
"""

from __future__ import annotations

import hashlib
import html
import json
import math
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:
    from classify_8k_llm import ensure_all_502_classified
except ImportError:
    from pipeline.classify_8k_llm import ensure_all_502_classified

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "atlas.db"
SCHEMA_PATH = ROOT / "pipeline" / "schema.sql"
COMPANIES_PATH = ROOT / "pipeline" / "companies.json"
CACHE_8K_DIR = ROOT / "data" / "cache_8k"
EXPORT_PATH = ROOT / "web" / "public" / "data" / "atlas.json"

USER_AGENT = "OrgHealthAtlas/0.1 (research@orghealthatlas.local)"
REQUEST_DELAY_SEC = 0.15  # Polite SEC EDGAR limit (<10 req/sec)
LOOKBACK_MONTHS = 36


def sec_get(url: str, timeout: int = 20) -> bytes:
    time.sleep(REQUEST_DELAY_SEC)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Encoding": "identity",
            "Accept": "*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def sec_get_cached_8k(url: str, accession: str) -> bytes:
    CACHE_8K_DIR.mkdir(parents=True, exist_ok=True)
    p = CACHE_8K_DIR / f"{accession.replace('-', '')}.htm"
    if p.exists() and p.stat().st_size > 100:
        return p.read_bytes()
    raw = sec_get(url)
    p.write_bytes(raw)
    return raw


def strip_html(raw: str) -> str:
    # Remove script/style/ix:header blocks first
    text = re.sub(r"(?is)<(script|style|head|ix:header)\b.*?</\1>", " ", raw)
    text = re.sub(r"(?is)<br\s*/?>", "\n", text)
    text = re.sub(r"(?is)</(p|div|tr|li|h[1-6])>", "\n", text)
    text = re.sub(r"(?is)<[^>]+>", " ", text)
    text = html.unescape(text)
    text = text.replace("\xa0", " ").replace("\u200b", "")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    return "\n".join(lines)


def resolve_ciks(tickers: list[str]) -> dict[str, str]:
    print("Fetching official SEC company_tickers.json...")
    raw = sec_get("https://www.sec.gov/files/company_tickers.json")
    data = json.loads(raw.decode("utf-8"))
    by_ticker: dict[str, str] = {}
    for entry in data.values():
        t = str(entry.get("ticker", "")).upper()
        if t in tickers:
            by_ticker[t] = str(entry["cik_str"]).zfill(10)
    return by_ticker


def extract_focused_section(text: str, item_code: str) -> str:
    """Pull the body text starting AFTER the real (non-TOC) statutory SEC Item heading."""
    # Find ALL matches of Item X.XX and choose the last one that has substantial body prose after it
    # (skips Table of Contents entries like Amazon's 2026-09-08 filing).
    matches = list(re.finditer(rf"(?im)^\s*item\s+{re.escape(item_code)}\b[^\n]*$", text))
    if not matches:
        matches = list(re.finditer(rf"(?im)\bitem\s+{re.escape(item_code)}\b", text))

    start_idx = 0
    for m in reversed(matches):
        # Prefer match followed by at least 80 chars of body text before SIGNATURES
        tail = text[m.end() : m.end() + 600]
        if len(tail.strip()) >= 80 and not re.match(r"(?i)^\s*(?:table\s+of\s+contents|\d+\s*$)", tail.strip()):
            start_idx = m.end()
            break
    if start_idx == 0 and matches:
        start_idx = matches[-1].end()

    snippet = text[start_idx : start_idx + 16000]
    # Strip any statutory Item 5.02 / 2.05 / 2.06 heading lines anywhere near the top
    statutory_re = re.compile(
        r"(?i)^(?:item\s+\d+\.\d+.*|departure\s+of\s+directors|election\s+of\s+directors|appointment\s+of\s+certain\s+officers|compensatory\s+arrangements|costs\s+associated\s+with\s+exit|material\s+impairments|certain\s+officers|and\s+certain\s+officers|table\s+of\s+contents|;|\.)"
    )
    lines = snippet.splitlines()
    cleaned_lines = []
    for idx, ln in enumerate(lines):
        stripped = ln.strip()
        if idx < 8 and (not stripped or statutory_re.match(stripped) or len(stripped) < 4):
            continue
        # Never allow the literal statutory 5.02 title string to survive anywhere in the excerpt
        if re.search(r"(?i)departure\s+of\s+directors\s+or\s+certain\s+officers", stripped):
            continue
        cleaned_lines.append(ln)
    snippet = "\n".join(cleaned_lines)
    # Trim trailing signature blocks or ANY subsequent SEC Item section
    sig = re.search(
        r"(?im)^(SIGNATURES\b|Pursuant to the requirements of the Securities Exchange Act|Item\s+\d+\.\d+\b)",
        snippet,
    )
    if sig and sig.start() > 80:
        snippet = snippet[: sig.start()]
    return snippet.strip()


def pick_best_excerpt(section: str, keywords: list[str], max_chars: int = 420) -> str:
    """Pick the most informative sentence/paragraph containing target evidence keywords."""
    paragraphs = [p.strip() for p in section.split("\n") if len(p.strip()) > 45]
    # Skip boilerplate header lines
    filtered = [
        p
        for p in paragraphs
        if not re.match(r"(?i)^(item\s+\d|check the appropriate box|securities and exchange commission|united states|exact name|indicate by check)", p)
    ]
    best = None
    best_score = -1
    for p in filtered[:25]:
        low = p.lower()
        score = sum(2 for kw in keywords if kw in low)
        # Prefer meaty prose over tables
        if 80 <= len(p) <= 750:
            score += 1
        if score > best_score:
            best_score = score
            best = p
    if not best:
        best = filtered[0] if filtered else section[:max_chars]
    best = re.sub(r"\s+", " ", best).strip()
    if len(best) > max_chars:
        best = best[: max_chars - 1].rsplit(" ", 1)[0] + "…"
    return best


def extract_dollar_amounts(text: str) -> list[str]:
    matches = re.findall(r"\$\s?\d[\d,]*(?:\.\d+)?\s*(?:billion|million|thousand)?", text, flags=re.I)
    seen = []
    for m in matches:
        clean = re.sub(r"\s+", " ", m).strip()
        if clean not in seen:
            seen.append(clean)
    return seen[:4]


def extract_role_hints(text: str) -> list[str]:
    # Strip subsidiary/division CEO titles and "Advisor/Reporting to the CEO" clauses
    # so division leaders or advisors are never conflated with the parent company CEO.
    cleaned = re.sub(
        r"(?i)\b(?:special\s+)?(?:advisor|assistant|reporting|reports|counsel)\s+to\s+(?:the\s+)?(?:chief\s+executive\s+officer|ceo)\b",
        "Special Advisor",
        text,
    )
    cleaned = re.sub(
        r"(?i)\b(?:chief\s+executive\s+officer|ceo)\s*(?:,|of)\s+(?:old\s+navy|banana\s+republic|athleta|north\s+america|international|emea|aws|google\s+cloud|youtube|ford\s+pro|ford\s+blue|ford\s+model\s+e|converse|vans|timberland|the\s+north\s+face)\b",
        "Division Chief Executive",
        cleaned,
    )
    roles = [
        ("CEO", r"(?<!deputy\s)(?<!former\s)(?<!division\s)\bchief\s+executive\s+officer\b(?!\s*(?:,|of)\s+(?:the\s+)?(?:division|brand|segment))|(?<!deputy\s)(?<!division\s)\bCEO\b"),
        ("CFO", r"(?<!former\s)\bchief\s+financial\s+officer\b|\bCFO\b"),
        ("COO", r"(?<!former\s)\bchief\s+operating\s+officer\b|\bCOO\b"),
        ("CTO", r"(?<!former\s)\bchief\s+technology\s+officer\b|\bCTO\b"),
        ("CPO / People", r"\bchief\s+people\s+officer\b|\bchief\s+human\s+resources\b"),
        ("Chief Accounting", r"\bchief\s+accounting\s+officer\b|\bcorporate\s+controller\b"),
        ("Chief Legal / GC", r"\bgeneral\s+counsel\b|\bchief\s+legal\s+officer\b"),
        ("Chief Brand / Commercial", r"\bchief\s+brand\b|\bchief\s+commercial\s+officer\b|\bchief\s+revenue\s+officer\b|\bchief\s+marketing\s+officer\b"),
        ("Division Exec", r"\bdivision\s+chief\s+executive\b"),
        ("President", r"(?<!executive vice )(?<!senior vice )(?<!vice )\bpresident\b"),
        ("Board Director", r"\bboard\s+of\s+directors\b|\bserve\s+as\s+a\s+director\b|\bmember\s+of\s+the\s+board\b"),
    ]
    found = []
    for label, pat in roles:
        if re.search(pat, cleaned, flags=re.I):
            found.append(label)
    return found[:2]


def strip_non_departure_boilerplate(text: str) -> str:
    """
    Remove standard SEC governance, equity-award, and retirement-plan boilerplate
    that contains words like 'resignation', 'termination', or 'retirement' without
    describing an actual executive departure.
    """
    s = text
    boilerplate_patterns = [
        r"(?i)subject\s+to\s+(?:their\s+|his\s+|her\s+)?(?:earlier|prior)\s+resignation(?:,\s+death)?\s+or\s+removal",
        r"(?i)until\s+[^.]{0,90}earlier\s+resignation",
        r"(?i)termination\s+of\s+(?:the\s+)?(?:waiting\s+period|vesting|plan|agreement|award|option)",
        r"(?i)(?:if|should|in\s+the\s+event(?:\s+that)?)\s+[^.]{0,110}(?:terminated|resign(?:s|ed|ation)?|retire(?:s|d|ment)?|separation|death|disability)[^.]{0,90}",
        r"(?i)(?:upon|following|in\s+the\s+event\s+of|prior\s+to|other\s+than)\s+(?:a\s+|his\s+|her\s+|their\s+|the\s+executive'?s\s+)?(?:qualifying\s+)?(?:termination|resignation|retirement|separation|death|disability)",
        r"(?i)resign(?:s|ed|ation)?\s+for\s+[\"\u201c]?good\s+reason[\"\u201d]?",
        r"(?i)terminated\s+(?:by\s+the\s+company\s+)?without\s+[\"\u201c]?cause[\"\u201d]?",
        r"(?i)\b(?:retirement\s+plan|savings\s+and\s+retirement|401\s*\(k\)\s+retirement|deferred\s+compensation|executive\s+separation\s+plan|severance\s+plan|change[- ]in[- ]control\s+severance)\b",
        r"(?i)\bnot\s+the\s+result\s+of\s+any\s+disagreement\b",
        r"(?i)\bstandard\s+indemnification\s+agreement\b",
    ]
    for pat in boilerplate_patterns:
        s = re.sub(pat, " ", s)
    return s


def normalize_person_key(person: str) -> tuple[str, str] | None:
    """Stable (first_initial, surname) key to dedupe same-person follow-up 8-Ks (e.g., announcement + effective date)."""
    tokens = [re.sub(r"[^a-zA-Z\-']", "", w).lower() for w in person.split()]
    tokens = [
        t
        for t in tokens
        if len(t) >= 2 and t not in ("mr", "ms", "mrs", "dr", "jr", "sr", "ii", "iii", "iv", "esq")
    ]
    if not tokens:
        return None
    if len(tokens) == 1:
        return (tokens[0][0], tokens[0])
    return (tokens[0][0], tokens[-1])


def events_from_llm_502(company_name: str, items: list[str], llm_obj: dict) -> list[dict]:
    """Convert grounded, cached LLM Item 5.02 JSON into canonical SignalEvent payloads (supports dual-event filings)."""
    out: list[dict] = []
    departures = llm_obj.get("departures") or []
    appointments = llm_obj.get("appointments") or []
    rationale = llm_obj.get("rationale") or "Grounded structured Item 5.02 extraction."

    for d in departures:
        person = d.get("person", "Executive / Director").strip()
        role = d.get("role", "Executive / Director").strip()
        quote = d.get("verbatim_quote", "")
        role_low = role.lower()
        quote_low = quote.lower()

        # Guard 1: Interim/Acting officer simply concluding interim service when permanent hire starts (staying at company)
        is_interim_handoff = bool(
            re.search(r"\b(?:interim|acting)\b", role_low)
            and re.search(
                r"\b(?:commencement\s+of\s+service|promoted\s+to|return(?:ing)?\s+to|resume|cease(?:d)?\s+serving\s+as\s+(?:the\s+company'?s\s+)?interim)\b",
                quote_low,
            )
            and not re.search(r"\b(?:resign|retir|leave\s+the\s+company|depart(?:ing|ed)?\s+from\s+the\s+company|terminated)\b", quote_low)
        )
        if is_interim_handoff:
            continue

        # Guard 2: Board Chair rotating to Lead Independent Director (remaining on Board, not departing)
        is_board_rotation = bool(
            bool(d.get("is_board_only"))
            and re.search(r"\b(?:become|appointed|serve\s+as)\s+lead\s+independent\s+director\b", quote_low)
            and not re.search(r"\b(?:resign|retir|step\s+down\s+from\s+the\s+board|not\s+stand\s+for\s+re-?election)\b", quote_low)
        )
        if is_board_rotation:
            continue

        is_ceo = bool(d.get("is_company_ceo"))
        is_c_suite = bool(d.get("is_c_suite")) or is_ceo
        is_board_only = bool(d.get("is_board_only")) and not is_c_suite
        is_involuntary = bool(d.get("is_involuntary"))
        is_retirement_only = bool(d.get("is_retirement_only")) and not is_involuntary
        is_disagreement = bool(d.get("is_disagreement"))
        is_orderly_exec_chair = bool(
            is_ceo
            and not is_involuntary
            and re.search(r"\b(?:executive\s+chair|chair\s+of\s+the\s+board)\b", quote_low)
            and re.search(r"\b(?:transition|continue\s+to\s+serve|will\s+become)\b", quote_low)
        )

        if is_board_only:
            severity = 26 if is_retirement_only else 34
        elif is_ceo and not is_retirement_only and not is_orderly_exec_chair:
            severity = 86
        elif is_ceo:
            severity = 70
        elif is_c_suite and is_involuntary:
            severity = 76
        elif is_c_suite:
            severity = 62
        else:
            severity = 46
        if is_disagreement:
            severity = min(95, severity + 12)

        action_word = "Retirement / Board Exit" if is_retirement_only else "Leadership Departure"
        status = "verified_turbulence" if severity >= 55 else "verified_transition"
        pkey = normalize_person_key(person)
        pslug = f"{pkey[0]}_{pkey[1]}" if pkey else "exec"

        out.append(
            {
                "signal_category": "exec_departure",
                "event_key_suffix": f"dep_{pslug}",
                "title": f"{role} ({person}) — {action_word}",
                "summary": f"{company_name} filed Item 5.02 disclosing a {action_word.lower()} for {person} ({role}).",
                "raw_excerpt": d.get("verbatim_quote", ""),
                "severity": severity,
                "confidence": "high",
                "skeptic_status": status,
                "skeptic_note": (
                    f"Grounded 5.02 audit confirmed {person} ({role}). "
                    + (
                        "Elevated weight: CEO/involuntary separation signal."
                        if severity >= 70
                        else "Calibrated as planned retirement/board exit."
                        if is_retirement_only
                        else "Verified executive transition."
                    )
                ),
                "metadata": {
                    "items": items,
                    "person": person,
                    "person_key": list(pkey) if pkey else None,
                    "roles": [role],
                    "is_ceo": is_ceo,
                    "is_c_suite": is_c_suite,
                    "is_board_only": is_board_only,
                    "is_retirement_only": is_retirement_only,
                    "is_involuntary": is_involuntary,
                    "classifier": llm_obj.get("classifier", "llm_sonnet_grounded_v1"),
                },
            }
        )

    for a in appointments:
        person = a.get("person", "Officer / Director").strip()
        role = a.get("role", "Officer / Director").strip()
        is_c_suite = bool(a.get("is_c_suite"))
        severity = 34 if is_c_suite else 14
        pkey = normalize_person_key(person)
        pslug = f"{pkey[0]}_{pkey[1]}" if pkey else "app"

        out.append(
            {
                "signal_category": "exec_appointment",
                "event_key_suffix": f"app_{pslug}",
                "title": f"{role} ({person}) — Appointment",
                "summary": f"{company_name} announced the appointment of {person} as {role} under Item 5.02.",
                "raw_excerpt": a.get("verbatim_quote", ""),
                "severity": severity,
                "confidence": "high",
                "skeptic_status": "verified_transition" if is_c_suite else "downgraded_routine",
                "skeptic_note": (
                    f"Grounded 5.02 audit verified appointment of {person} ({role}); "
                    f"tracked as leadership transition (excluded from turbulence spikes)."
                ),
                "metadata": {
                    "items": items,
                    "person": person,
                    "person_key": list(pkey) if pkey else None,
                    "roles": [role],
                    "is_c_suite": is_c_suite,
                    "classifier": llm_obj.get("classifier", "llm_sonnet_grounded_v1"),
                },
            }
        )

    if not out:
        if llm_obj.get("is_routine_comp_only") is False and not llm_obj.get("departures") and not llm_obj.get("appointments"):
            out.append(
                {
                    "signal_category": "unclassified_502",
                    "event_key_suffix": "review",
                    "title": "Item 5.02 Filing — Flagged for Review",
                    "summary": f"{company_name} filed Item 5.02 marked non-routine with zero grounded events extracted—flagged for manual verification.",
                    "raw_excerpt": rationale,
                    "severity": 15,
                    "confidence": "low",
                    "skeptic_status": "needs_review",
                    "skeptic_note": f"Non-routine Item 5.02 produced empty grounded extraction ({rationale}); flagged instead of silently downgrading.",
                    "metadata": {
                        "items": items,
                        "classifier": llm_obj.get("classifier", "llm_sonnet_grounded_v1"),
                    },
                }
            )
        else:
            out.append(
                {
                    "signal_category": "comp_governance",
                    "event_key_suffix": "comp",
                    "title": "Executive Compensation / Governance Update",
                    "summary": f"{company_name} filed Item 5.02 for compensation or equity-plan governance—filtered out of turbulence spikes.",
                    "raw_excerpt": rationale,
                    "severity": 6,
                    "confidence": "high",
                    "skeptic_status": "downgraded_routine",
                    "skeptic_note": f"Downgraded from turbulence: {rationale}",
                    "metadata": {
                        "items": items,
                        "classifier": llm_obj.get("classifier", "llm_sonnet_grounded_v1"),
                    },
                }
            )

    return out


def skeptic_classify_8k(
    company_name: str,
    items: list[str],
    doc_text: str,
    llm_502: dict | None = None,
) -> list[dict]:
    """
    Deterministic Skeptic Verifier:
    Reads the ACTUAL primary SEC 8-K document text to prevent false-positive
    turbulence spikes from routine Item 5.02 compensation or election filings.
    """
    results: list[dict] = []
    text_low = doc_text.lower()

    # 1. Item 2.05 — Costs Associated with Exit or Disposal Activities (Restructuring / Layoffs)
    if "2.05" in items:
        section = extract_focused_section(doc_text, "2.05")
        sec_low = section.lower()
        layoff_hits = [
            kw
            for kw in [
                "workforce reduction",
                "reduction in force",
                "severance",
                "employee termination",
                "headcount",
                "layoff",
                "restructuring",
                "store closures",
                "plant closure",
                "exit",
                "eliminat",
            ]
            if kw in sec_low
        ]
        dollars = extract_dollar_amounts(section)
        excerpt = pick_best_excerpt(
            section,
            ["workforce", "severance", "restructuring", "reduction", "charges", "million", "billion", "employees"],
        )
        is_workforce = any(
            k in sec_low
            for k in ["workforce", "severance", "employee", "headcount", "reduction in force", "layoff", "positions"]
        )
        severity = 92 if is_workforce else 76
        if any("billion" in d.lower() for d in dollars):
            severity = min(98, severity + 5)

        cost_tag = f" ({', '.join(dollars[:2])})" if dollars else ""
        title = (
            f"Restructuring & Workforce Exit Filing{cost_tag}"
            if is_workforce
            else f"Exit / Disposal Activity Filing{cost_tag}"
        )
        summary = (
            f"{company_name} filed Form 8-K Item 2.05 disclosing formal restructuring/exit charges"
            + (f" citing {', '.join(dollars[:2])}" if dollars else "")
            + (" with explicit workforce/severance impact." if is_workforce else ".")
        )
        term_word = "term" if len(layoff_hits) == 1 else "terms"
        skeptic_note = (
            f"Verified primary Item 2.05 disclosure. Matched {len(layoff_hits)} restructuring {term_word} "
            f"({', '.join(layoff_hits[:4]) or 'exit/disposal'})."
        )
        results.append(
            {
                "signal_category": "restructuring_exit",
                "title": title,
                "summary": summary,
                "raw_excerpt": excerpt,
                "severity": severity,
                "confidence": "high",
                "skeptic_status": "verified_turbulence",
                "skeptic_note": skeptic_note,
                "metadata": {
                    "items": items,
                    "dollars": dollars,
                    "matched_terms": layoff_hits,
                    "workforce_impact": is_workforce,
                },
            }
        )

    # 2. Item 2.06 — Material Impairments (Strategic Reset / Write-down)
    if "2.06" in items and "2.05" not in items:
        section = extract_focused_section(doc_text, "2.06")
        dollars = extract_dollar_amounts(section)
        excerpt = pick_best_excerpt(section, ["impairment", "charge", "write", "million", "billion", "goodwill"])
        cost_tag = f" ({dollars[0]})" if dollars else ""
        results.append(
            {
                "signal_category": "asset_impairment",
                "title": f"Material Asset Impairment{cost_tag}",
                "summary": f"{company_name} disclosed a material impairment charge under Item 2.06—often a lagging marker of strategic reversal or business-unit contraction.",
                "raw_excerpt": excerpt,
                "severity": 66,
                "confidence": "high",
                "skeptic_status": "verified_turbulence",
                "skeptic_note": "Verified Item 2.06 material impairment disclosure in primary filing.",
                "metadata": {"items": items, "dollars": dollars},
            }
        )

    # 3. Item 5.02 — Departure / Appointment / Compensatory Arrangements
    # Prefer grounded cached LLM extraction (handles dual-event filings cleanly); fallback to deterministic regex.
    if "5.02" in items:
        if llm_502 is not None:
            results.extend(events_from_llm_502(company_name, items, llm_502))
            return results
        section = extract_focused_section(doc_text, "5.02")
        cleaned_section = strip_non_departure_boilerplate(section)
        sec_low = cleaned_section.lower()

        # Require active, asserted departure verbs (catching 'decision to resign', 'elected to retire/leave',
        # 'decision to not stand for re-election', 'will cease to serve', while excluding offer-letter hypotheticals)
        departure_patterns = [
            r"\b(?:decision|decided|intent|elected|agreed|plan(?:s|ning)?)\s+to\s+(?:resign|retire|leave|step\s+down|depart)\b",
            r"\b(?:has\s+|will\s+|informed[^.]{0,50}|notified[^.]{0,50}|announced[^.]{0,50})resign(?:ed|ing|s)\b|\bresignation\s+(?:of|as|from|effective)\b",
            r"\b(?:will\s+|has\s+|is\s+|decided\s+to\s+)?step(?:ping|ped)?\s+down\b",
            r"\b(?:will\s+|has\s+|is\s+)?depart(?:ed|ing)\b|\bdeparture\s+(?:of|from|as|effective)\b",
            r"\b(?:was|were|has\s+been|will\s+be)\s+terminated\b|\btermination\s+of\s+(?:his|her|their)\s+employment\b",
            r"\bentered\s+into\s+a\s+separation\s+agreement\b",
            r"\b(?:will\s+|has\s+|is\s+|announced[^.]{0,40}|notified[^.]{0,40}|informed[^.]{0,40})retir(?:e|ed|ing)\b|\bretirement\s+(?:of|from|as|effective)\b",
            r"\b(?:will\s+not|decided\s+not\s+to|decision\s+(?:not\s+to|to\s+not)|not\s+to)\s+stand\s+for\s+re-?election\b",
            r"\b(?:will\s+)?cease(?:d)?\s+to\s+serve\b",
            r"\btransition(?:ed|ing)?\s+out\s+of\b",
            r"\bremoved\s+as\b",
            r"\blast\s+day\s+(?:as|with\s+the\s+company)\b",
        ]
        appointment_patterns = [
            r"\bappointed\b",
            r"\belected\s+(?:to\s+the\s+board|as)\b",
            r"\bnamed\s+as\b",
            r"\bwill\s+succeed\b",
            r"\bsuccessor\b",
        ]
        routine_comp_patterns = [
            r"\bbonus\s+plan\b",
            r"\bequity\s+incentive\s+plan\b",
            r"\bbase\s+salary\b",
            r"\bannual\s+incentive\b",
            r"\bperformance\s+share\b",
            r"\bperformance\s+award\b",
            r"\bstock\s+option\s+award\b",
            r"\bcompensation\s+committee\s+approved\b",
            r"\bamendment\s+to.*plan\b",
            r"\bsavings\s+and\s+retirement\s+plan\b",
        ]

        # Extract the exact sentence(s) that actually assert a departure (ignore pure offer-letter severance clauses)
        raw_sents = [st.strip() for st in re.split(r"(?<=[.!?])\s+|\n+", cleaned_section) if len(st.strip()) >= 30]
        lead_two = " ".join(raw_sents[:2]).lower()
        is_pure_hire_letter = bool(
            re.search(r"\b(?:approved\s+the\s+appointment|appointed\s+[A-Z]|elected\s+[A-Z][^.]*as\s+a\s+director|entered\s+into\s+an\s+(?:offer\s+letter|employment\s+agreement))\b", " ".join(raw_sents[:2]), flags=re.I)
            and not any(re.search(p, lead_two, flags=re.I) for p in departure_patterns)
        )
        dep_sents = (
            []
            if is_pure_hire_letter
            else [
                st
                for st in raw_sents
                if any(re.search(p, st, flags=re.I) for p in departure_patterns)
                and not re.search(r"(?i)\b(?:severance\s+benefit|good\s+reason|pro[- ]rata\s+bonus|forfeited\s+upon|vesting\s+acceleration|entitled\s+to\s+receive)\b", st)
            ]
        )
        dep_hits = [p for p in departure_patterns if any(re.search(p, st, flags=re.I) for st in dep_sents)]
        app_hits = [p for p in appointment_patterns if re.search(p, sec_low)]
        comp_hits = [p for p in routine_comp_patterns if re.search(p, section.lower())]

        # Guard: if the filing is overwhelmingly an equity award / compensation plan amendment with only an incidental mention, downgrade it
        if dep_sents and len(comp_hits) >= 2 and not re.search(r"\b(?:resign|step(?:ping|ped)?\s+down|retir(?:e|ed|ing)|depart(?:ed|ing)|leave\s+the\s+company|stand\s+for\s+re-?election|cease(?:d)?\s+to\s+serve)\b", " ".join(dep_sents), flags=re.I):
            dep_sents = []
            dep_hits = []

        role_source = " ".join(dep_sents[:2]) if dep_sents else section[:750]
        roles = extract_role_hints(role_source)
        is_c_suite = any(r in roles for r in ["CEO", "CFO", "COO", "CTO", "President", "CPO / People", "Chief Brand / Commercial"])
        is_ceo = "CEO" in roles
        is_board_only = roles == ["Board Director"] or (not is_c_suite and "Board Director" in roles)
        is_disagreement = bool(re.search(r"disagreement\s+with\s+the\s+company", sec_low)) and not bool(
            re.search(r"not\s+(?:the\s+)?result\s+of\s+any\s+disagreement|no\s+disagreement|not\s+as\s+a\s+result\s+of\s+any\s+disagreement", section.lower())
        )
        is_involuntary = bool(
            re.search(r"\b(?:was|were|been)\s+terminated\b|\bremoved\s+as\b|\bwithout\s+cause\b|\bentered\s+into\s+a\s+separation\s+agreement\b|\bstep(?:ping|ped)?\s+down\b", " ".join(dep_sents).lower())
        )
        is_retirement_only = bool(
            re.search(r"\bretir(?:e|ed|ing|ement)\b|\bstand\s+for\s+re-?election\b", " ".join(dep_sents).lower())
        ) and not is_involuntary

        if dep_sents:
            excerpt = dep_sents[0] if 55 <= len(dep_sents[0]) <= 420 else pick_best_excerpt(
                section,
                ["resign", "depart", "step down", "stepping down", "retir", "leave", "cease", "separation", "re-election"],
            )
            if len(excerpt) > 420:
                excerpt = excerpt[:419].rsplit(" ", 1)[0] + "…"
            role_label = " / ".join(roles[:2]) if roles else "Executive / Director"
            if is_board_only:
                severity = 26 if is_retirement_only else 34
            elif is_ceo and not is_retirement_only:
                severity = 86
            elif is_ceo:
                severity = 70
            elif is_c_suite and is_involuntary:
                severity = 76
            elif is_c_suite:
                severity = 62
            else:
                severity = 46
            if is_disagreement:
                severity = min(95, severity + 12)

            action_word = "Retirement / Board Exit" if is_retirement_only else "Leadership Departure"
            status = "verified_turbulence" if severity >= 55 else "verified_transition"
            cue_word = "cue" if len(dep_hits) == 1 else "cues"
            skeptic_note = (
                f"Skeptic confirmed departure sentence ({len(dep_hits)} {cue_word}; bound role: {role_label}). "
                + ("Elevated weight: CEO/involuntary separation signal." if severity >= 70 else "Calibrated as planned/board transition rather than crisis exit." if is_retirement_only else "Verified officer transition.")
            )
            results.append(
                {
                    "signal_category": "exec_departure",
                    "title": f"{role_label} — {action_word}",
                    "summary": f"{company_name} filed Item 5.02 disclosing a {action_word.lower()} involving {role_label}.",
                    "raw_excerpt": excerpt,
                    "severity": severity,
                    "confidence": "high",
                    "skeptic_status": status,
                    "skeptic_note": skeptic_note,
                    "metadata": {
                        "items": items,
                        "roles": roles,
                        "is_ceo": is_ceo,
                        "is_c_suite": is_c_suite,
                        "is_retirement_only": is_retirement_only,
                        "is_involuntary": is_involuntary,
                    },
                }
            )
        elif app_hits and not (len(comp_hits) >= 2 and not is_c_suite):
            excerpt = pick_best_excerpt(section, ["appointed", "elected", "named", "chief", "officer", "director", "board"])
            role_label = " / ".join(roles[:2]) if roles else "Officer / Director"
            severity = 34 if is_c_suite else 14
            results.append(
                {
                    "signal_category": "exec_appointment",
                    "title": f"{role_label} — Appointment",
                    "summary": f"{company_name} announced an officer or board appointment ({role_label}) under Item 5.02 with no simultaneous departure cited.",
                    "raw_excerpt": excerpt,
                    "severity": severity,
                    "confidence": "high",
                    "skeptic_status": "verified_transition" if is_c_suite else "downgraded_routine",
                    "skeptic_note": f"Skeptic verified appointment-only filing ({role_label}); no exit/resignation language detected, so turbulence score kept low.",
                    "metadata": {"items": items, "roles": roles},
                }
            )
        else:
            # Routine compensation / incentive plan update — DOWNGRADED by skeptic!
            excerpt = pick_best_excerpt(section, ["compensation", "salary", "bonus", "incentive", "equity", "stock purchase", "committee", "plan"])
            cue_desc = (
                f"{len(comp_hits)} compensation {'cue' if len(comp_hits) == 1 else 'cues'}"
                if len(comp_hits) > 0
                else "equity/shareholder plan language"
            )
            results.append(
                {
                    "signal_category": "comp_governance",
                    "title": "Executive Compensation / Governance Update",
                    "summary": f"{company_name} filed Item 5.02 for compensation or equity-plan governance—filtered out of turbulence spikes by the skeptic check.",
                    "raw_excerpt": excerpt,
                    "severity": 6,
                    "confidence": "high",
                    "skeptic_status": "downgraded_routine",
                    "skeptic_note": f"Downgraded from turbulence: primary 8-K text shows {cue_desc} and zero executive departure signals.",
                    "metadata": {"items": items, "roles": roles, "comp_cues": len(comp_hits)},
                }
            )

    return results


def make_event_id(company_id: str, source_type: str, external_id: str, category: str) -> str:
    raw = f"{company_id}|{source_type}|{external_id}|{category}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def fetch_submission_filings(cik: str, cutoff_iso: str) -> list[dict]:
    """Fetch recent filings (and overflow archive if needed) from SEC submissions API."""
    url = f"https://data.sec.gov/submissions/CIK{cik}.json"
    data = json.loads(sec_get(url).decode("utf-8"))

    def unpack_block(block: dict) -> list[dict]:
        rows = []
        forms = block.get("form", [])
        n = len(forms)
        for i in range(n):
            fdate = block["filingDate"][i]
            if fdate < cutoff_iso:
                continue
            rows.append(
                {
                    "form": forms[i],
                    "accession": block["accessionNumber"][i],
                    "filingDate": fdate,
                    "reportDate": block["reportDate"][i] or fdate,
                    "primaryDocument": block["primaryDocument"][i],
                    "items": block.get("items", [[] for _ in range(n)])[i],
                }
            )
        return rows

    filings = unpack_block(data["filings"]["recent"])
    # Check if recent block ended after cutoff_iso and older files exist
    recent_dates = data["filings"]["recent"].get("filingDate", [])
    if recent_dates and recent_dates[-1] >= cutoff_iso:
        for extra in data["filings"].get("files", [])[:2]:
            ex_name = extra.get("name")
            if not ex_name:
                continue
            ex_data = json.loads(sec_get(f"https://data.sec.gov/submissions/{ex_name}").decode("utf-8"))
            filings.extend(unpack_block(ex_data))
    return filings


def build_monthly_series(events: list[dict], months_back: int = LOOKBACK_MONTHS) -> list[dict]:
    """Build a continuous monthly turbulence waveform over the last N months."""
    today = date.today()
    # Generate ordered YYYY-MM keys
    ym_list = []
    y, m = today.year, today.month
    for _ in range(months_back):
        ym_list.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    ym_list.reverse()

    buckets: dict[str, dict] = {
        ym: {
            "month": ym,
            "turbulence": 0,
            "restructuring": 0,
            "departures": 0,
            "transitions": 0,
            "routine": 0,
            "event_ids": [],
        }
        for ym in ym_list
    }

    for ev in events:
        ym = ev["occurred_at"][:7]
        if ym not in buckets:
            continue
        b = buckets[ym]
        cat = ev["signal_category"]
        sev = ev["severity"]
        status = ev["skeptic_status"]

        if status == "downgraded_routine" or status == "baseline_filing":
            if status == "downgraded_routine":
                b["routine"] += 1
            continue

        b["event_ids"].append(ev["id"])
        if cat in ("restructuring_exit", "asset_impairment", "layoff_warn"):
            b["restructuring"] += 1
            b["turbulence"] = min(100, b["turbulence"] + sev)
        elif cat == "exec_departure":
            b["departures"] += 1
            b["turbulence"] = min(100, b["turbulence"] + sev)
        elif cat == "exec_appointment":
            b["transitions"] += 1

    return [buckets[ym] for ym in ym_list]


def compute_company_metrics(
    events: list[dict],
    monthly: list[dict],
    headcount_delta_pct: float | None = None,
    latest_headcount: int | None = None,
    as_of: date | None = None,
) -> dict:
    """
    Compute transparent, auditable, headcount-normalized org-health metrics strictly inside
    the active 36-month chart window (never leaking older events). Separates SEC restructurings
    & verified executive departures from scale-normalized State WARN layoffs so 2M-employee
    retailers closing regional sites do not saturate above companies in formal restructuring.
    """
    today = as_of or date.today()
    today_iso = today.isoformat()
    d_12m = (today - timedelta(days=365)).isoformat()
    window_start = f"{monthly[0]['month']}-01" if monthly else (today - timedelta(days=365 * 3)).isoformat()

    in_window = [e for e in events if window_start <= e["occurred_at"] <= today_iso]
    verified = [e for e in in_window if e["skeptic_status"] in ("verified_turbulence", "verified_transition")]
    downgraded = [e for e in in_window if e["skeptic_status"] == "downgraded_routine"]
    recent_12m = [e for e in verified if e["occurred_at"] >= d_12m]

    # Exclude pure appointments from turbulence scoring (appointments are transitions, not turbulence)
    turbulence_events = [e for e in verified if e["signal_category"] != "exec_appointment"]

    restructuring_36m = sum(1 for e in verified if e["signal_category"] == "restructuring_exit")
    departures_36m = sum(1 for e in verified if e["signal_category"] == "exec_departure")
    departures_12m = sum(1 for e in recent_12m if e["signal_category"] == "exec_departure")
    restructuring_12m = sum(1 for e in recent_12m if e["signal_category"] == "restructuring_exit")

    # Pillar 1 & 2: SEC 8-K restructurings, impairments, and verified executive departures
    # Recent 12m events weighted 1.0x, older 13-36m events weighted 0.45x
    sec_pts = sum(
        e["severity"] * (1.0 if e["occurred_at"] >= d_12m else 0.45)
        for e in turbulence_events
        if e["signal_category"] in ("restructuring_exit", "asset_impairment", "exec_departure")
    )

    # Pillar 3: Headcount-normalized State WARN layoff impact (capped at 140 weighted pts)
    warn_w_eff = sum(
        int((e.get("metadata") or {}).get("workers", 0)) * (1.0 if e["occurred_at"] >= d_12m else 0.45)
        for e in turbulence_events
        if e["signal_category"] == "layoff_warn"
    )
    if warn_w_eff > 0:
        if latest_headcount and latest_headcount > 0:
            warn_pct = (warn_w_eff / latest_headcount) * 100.0
            warn_pts = min(140.0, warn_pct * 22.0 + math.sqrt(warn_w_eff) * 0.65)
        else:
            warn_pts = min(120.0, math.sqrt(warn_w_eff) * 1.4)
    else:
        # Fallback if a unit test passes a WARN event without workers metadata
        warn_only_evs = [e for e in turbulence_events if e["signal_category"] == "layoff_warn"]
        warn_pts = min(120.0, sum(e["severity"] * (1.0 if e["occurred_at"] >= d_12m else 0.45) for e in warn_only_evs))

    # Pillar 4: Verified YoY 10-K global headcount contraction >= 4%
    hc_drop_pts = min(75.0, abs(headcount_delta_pct) * 4.0) if (headcount_delta_pct is not None and headcount_delta_pct <= -4.0) else 0.0

    weighted_pts = sec_pts + warn_pts + hc_drop_pts
    turbulence_index = int(round(100.0 * (1.0 - math.exp(-weighted_pts / 340.0)))) if weighted_pts > 0 else 0

    if turbulence_index >= 68:
        regime = "High Turbulence"
    elif turbulence_index >= 40:
        regime = "Active Transition"
    elif turbulence_index >= 18:
        regime = "Measured Shift"
    else:
        regime = "Structurally Calm"

    latest_major = next((e for e in turbulence_events if e["severity"] >= 45), None)
    peak_month = max(monthly, key=lambda x: x["turbulence"]) if monthly else None

    return {
        "turbulence_index": turbulence_index,
        "regime": regime,
        "window_start": window_start,
        "verified_signals_36m": len(verified),
        "downgraded_noise_36m": len(downgraded),
        "restructuring_36m": restructuring_36m,
        "restructuring_12m": restructuring_12m,
        "departures_36m": departures_36m,
        "departures_12m": departures_12m,
        "latest_major_date": latest_major["occurred_at"] if latest_major else None,
        "latest_major_title": latest_major["title"] if latest_major else "No major regulatory exits in 36m window",
        "peak_month": peak_month["month"] if peak_month and peak_month["turbulence"] > 0 else None,
        "peak_turbulence": peak_month["turbulence"] if peak_month else 0,
    }


def generate_executive_read(company: dict, metrics: dict, events: list[dict]) -> str:
    """Concise, strictly evidence-grounded editorial synthesis (no hallucinated claims)."""
    name = company["name"]
    t_idx = metrics["turbulence_index"]
    r36 = metrics["restructuring_36m"]
    r12 = metrics["restructuring_12m"]
    d36 = metrics["departures_36m"]
    d12 = metrics["departures_12m"]
    noise = metrics["downgraded_noise_36m"]

    parts = []
    if r36 > 0 and d36 >= 3:
        parts.append(
            f"{name} registers both formal restructuring charges ({r36} Item 2.05 filing{'s' if r36 != 1 else ''} in 36m) "
            f"and sustained leadership turnover ({d36} verified departure disclosures, {d12} in the past 12 months)."
        )
    elif r36 > 0:
        parts.append(
            f"{name} logged {r36} formal restructuring/exit filing{'s' if r36 != 1 else ''} over 36 months "
            f"({r12} in the last 12m), alongside {d36} leadership exit filing{'s' if d36 != 1 else ''}."
        )
    elif d36 >= 3:
        parts.append(
            f"No formal Item 2.05 restructuring charges in this window, but {name} shows notable executive motion: "
            f"{d36} verified departure disclosures over 36 months ({d12} in the last 12m)."
        )
    elif d36 > 0:
        parts.append(
            f"{name} shows a relatively contained filing footprint: zero Item 2.05 exit charges and "
            f"{d36} leadership/board transition{'s' if d36 != 1 else ''} over 36 months."
        )
    else:
        parts.append(
            f"No Form 8-K Item 2.05 exit charges or flagged Item 5.02 officer departures were detected for {name} in this 36-month window (review filtered filings and officer roster for additional context)."
        )

    if noise > 0:
        parts.append(
            f"The skeptic verifier filtered out {noise} routine compensation/governance 8-K{'s' if noise != 1 else ''} to prevent false spikes."
        )
    return " ".join(parts)


def run_ingestion() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    EXPORT_PATH.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    # Rebuild current snapshot cleanly so reclassified categories never leave stale duplicate rows
    conn.execute("DELETE FROM signal_events WHERE source_type IN ('sec_8k', 'sec_10k', 'sec_def14a')")

    companies = json.loads(COMPANIES_PATH.read_text(encoding="utf-8"))
    tickers = [c["ticker"] for c in companies]
    cik_map = resolve_ciks(tickers)

    started_at = datetime.now(timezone.utc).isoformat()
    cutoff_date = (date.today() - timedelta(days=365 * 3 + 30)).isoformat()

    filings_inspected = 0
    events_stored = 0
    events_downgraded = 0

    # Pass 1: Fetch/load all 8-K documents and collect Item 5.02 sections for batched cached LLM classification
    staged_companies: list[tuple[dict, list[tuple[dict, list[str], str, str]]]] = []
    pending_502: list[dict] = []

    for comp in companies:
        ticker = comp["ticker"]
        cik = cik_map.get(ticker)
        if not cik:
            print(f"[WARN] Could not resolve CIK for {ticker}, skipping.")
            continue
        comp["cik"] = cik
        conn.execute(
            """
            INSERT INTO companies (id, ticker, name, cik, sector, subsector, hq_location, ats_provider, ats_slug)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                cik=excluded.cik,
                sector=excluded.sector,
                subsector=excluded.subsector,
                hq_location=excluded.hq_location
            """,
            (
                comp["id"],
                ticker,
                comp["name"],
                cik,
                comp["sector"],
                comp["subsector"],
                comp["hq_location"],
                comp.get("ats_provider"),
                comp.get("ats_slug"),
            ),
        )

        print(f"→ Ingesting {comp['name']} ({ticker}, CIK {cik})...")
        filings = fetch_submission_filings(cik, cutoff_date)
        cik_int = str(int(cik))

        # 1. Inspect relevant 8-K filings (Items 2.05, 2.06, 5.02)
        target_8ks = []
        seen_report_keys: set[tuple[str, str]] = set()
        sorted_filings = sorted(filings, key=lambda x: (0 if x["form"] == "8-K" else 1, x["filingDate"]))
        for f in sorted_filings:
            if f["form"] in ("8-K", "8-K/A"):
                raw_items = f.get("items") or []
                if isinstance(raw_items, str):
                    items = [x.strip() for x in raw_items.split(",") if x.strip()]
                else:
                    items = [str(x).strip() for x in raw_items if str(x).strip()]
                relevant = tuple(sorted(it for it in items if it in ("2.05", "2.06", "5.02")))
                if relevant:
                    dedupe_key = (f["reportDate"], ",".join(relevant))
                    if f["form"] == "8-K/A" and dedupe_key in seen_report_keys:
                        continue
                    seen_report_keys.add(dedupe_key)
                    target_8ks.append((f, items))

        print(f"   Found {len(target_8ks)} candidate 8-K filings (Items 2.05/2.06/5.02) in 36m window")

        # Sort chronologically so same-person departure dedupe keeps the original announcement first
        target_8ks.sort(key=lambda pair: (pair[0]["reportDate"], pair[0]["filingDate"]))
        comp_docs: list[tuple[dict, list[str], str, str]] = []
        for f, items in target_8ks:
            filings_inspected += 1
            acc_nodash = f["accession"].replace("-", "")
            doc_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/{f['primaryDocument']}"
            try:
                raw_bytes = sec_get_cached_8k(doc_url, f["accession"])
                doc_text = strip_html(raw_bytes.decode("utf-8", errors="ignore"))
            except Exception as exc:
                print(f"   [WARN] Failed to fetch {doc_url}: {exc}")
                doc_text = f"Form 8-K filing items: {', '.join(items)}"
            comp_docs.append((f, items, doc_url, doc_text))
            if "5.02" in items:
                pending_502.append(
                    {
                        "accession": f["accession"],
                        "company_name": comp["name"],
                        "report_date": f["reportDate"],
                        "section_text": extract_focused_section(doc_text, "5.02"),
                    }
                )
        staged_companies.append((comp, comp_docs))

        # 2. Record latest 10-K and DEF 14A (Proxy) as baseline primary-source anchors
        for form_code, src_type, label in [
            ("10-K", "sec_10k", "Annual 10-K (Human Capital Disclosure)"),
            ("DEF 14A", "sec_def14a", "Annual Proxy Statement (Exec Comp & Pay Ratio)"),
        ]:
            matches = [f for f in filings if f["form"] == form_code][:2]
            for f in matches:
                acc_nodash = f["accession"].replace("-", "")
                doc_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/{f['primaryDocument']}"
                eid = make_event_id(comp["id"], src_type, f["accession"], "human_capital_filing")
                conn.execute(
                    """
                    INSERT INTO signal_events (
                        id, company_id, source_type, signal_category,
                        occurred_at, filed_at, external_id, item_codes,
                        title, summary, raw_excerpt, primary_source_url,
                        severity, confidence, skeptic_status, skeptic_note, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        primary_source_url=excluded.primary_source_url
                    """,
                    (
                        eid,
                        comp["id"],
                        src_type,
                        "human_capital_filing",
                        f["reportDate"],
                        f["filingDate"],
                        f["accession"],
                        form_code,
                        f"{label} — FY {f['reportDate'][:4]}",
                        f"Primary {form_code} regulatory anchor filed {f['filingDate']} for longitudinal Human Capital & governance diffing.",
                        None,
                        doc_url,
                        0,
                        "high",
                        "baseline_filing",
                        "Baseline annual disclosure anchor; excluded from turbulence scoring.",
                        json.dumps({"form": form_code}),
                    ),
                )
                events_stored += 1

    # Pass 2: Batched, permanently cached structured-LLM classification for all Item 5.02 filings
    print(f"\nResolving structured Item 5.02 classifications across {len(pending_502)} filings...")
    llm_502_map = ensure_all_502_classified(pending_502, batch_size=14)
    print(f"  ✓ Structured 5.02 classifications ready for {len(llm_502_map)}/{len(pending_502)} filings.")

    # Pass 3: Convert to SignalEvents with per-company 210-day same-person departure deduplication
    deduped_departures = 0
    for comp, comp_docs in staged_companies:
        seen_dep_dates: dict[tuple[str, str], date] = {}
        for f, items, doc_url, doc_text in comp_docs:
            llm_obj = llm_502_map.get(f["accession"]) if "5.02" in items else None
            classified = skeptic_classify_8k(comp["name"], items, doc_text, llm_502=llm_obj)
            try:
                cur_dt = date.fromisoformat(f["reportDate"][:10])
            except ValueError:
                cur_dt = date.today()

            for item_ev in classified:
                if item_ev["signal_category"] == "exec_departure":
                    pkey_raw = item_ev.get("metadata", {}).get("person_key")
                    pkey = tuple(pkey_raw) if isinstance(pkey_raw, list) and len(pkey_raw) == 2 else None
                    if pkey:
                        prev_dt = seen_dep_dates.get(pkey)
                        if prev_dt and abs((cur_dt - prev_dt).days) <= 210:
                            person_name = item_ev["metadata"].get("person", "executive")
                            item_ev["skeptic_status"] = "downgraded_routine"
                            item_ev["severity"] = 10
                            item_ev["skeptic_note"] = (
                                f"Deduplicated follow-up 8-K for {person_name}'s departure "
                                f"(already recorded {prev_dt.isoformat()}); excluded from turbulence to prevent double-counting."
                            )
                            item_ev["metadata"]["deduped_against"] = prev_dt.isoformat()
                            deduped_departures += 1
                        else:
                            seen_dep_dates[pkey] = cur_dt

                cat_key = item_ev["signal_category"]
                if item_ev.get("event_key_suffix"):
                    cat_key = f"{cat_key}:{item_ev['event_key_suffix']}"
                eid = make_event_id(comp["id"], "sec_8k", f["accession"], cat_key)
                if item_ev["skeptic_status"] == "downgraded_routine":
                    events_downgraded += 1
                conn.execute(
                    """
                    INSERT INTO signal_events (
                        id, company_id, source_type, signal_category,
                        occurred_at, filed_at, external_id, item_codes,
                        title, summary, raw_excerpt, primary_source_url,
                        severity, confidence, skeptic_status, skeptic_note, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        title=excluded.title,
                        summary=excluded.summary,
                        raw_excerpt=excluded.raw_excerpt,
                        severity=excluded.severity,
                        skeptic_status=excluded.skeptic_status,
                        skeptic_note=excluded.skeptic_note,
                        metadata_json=excluded.metadata_json
                    """,
                    (
                        eid,
                        comp["id"],
                        "sec_8k",
                        item_ev["signal_category"],
                        f["reportDate"],
                        f["filingDate"],
                        f["accession"],
                        ",".join(items),
                        item_ev["title"],
                        item_ev["summary"],
                        item_ev["raw_excerpt"],
                        doc_url,
                        item_ev["severity"],
                        item_ev["confidence"],
                        item_ev["skeptic_status"],
                        item_ev["skeptic_note"],
                        json.dumps(item_ev["metadata"]),
                    ),
                )
                events_stored += 1

    print(f"  ✓ Deduplicated {deduped_departures} follow-up same-person departure filings within 210d window.")

    completed_at = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """
        INSERT INTO ingest_runs (source, started_at, completed_at, companies_processed, filings_inspected, events_stored, events_downgraded, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        ("sec_edgar_live", started_at, completed_at, len(companies), filings_inspected, events_stored, events_downgraded, "completed"),
    )
    conn.commit()

    # Export clean JSON snapshot for the web UI
    export_bundle(conn, completed_at, filings_inspected, events_downgraded)
    conn.close()
    print(f"\n✓ Done! Inspected {filings_inspected} live 8-K filings, stored {events_stored} SignalEvents, downgraded {events_downgraded} routine noise filings.")
    print(f"✓ SQLite DB: {DB_PATH}")
    print(f"✓ UI Snapshot: {EXPORT_PATH}")


def export_bundle(conn: sqlite3.Connection, generated_at: str, filings_inspected: int, events_downgraded: int) -> None:
    comp_rows = [dict(r) for r in conn.execute("SELECT * FROM companies ORDER BY sector, name").fetchall()]
    all_events = [dict(r) for r in conn.execute("SELECT * FROM signal_events ORDER BY occurred_at DESC, severity DESC").fetchall()]

    events_by_comp: dict[str, list[dict]] = defaultdict(list)
    for ev in all_events:
        ev["metadata"] = json.loads(ev.pop("metadata_json") or "{}")
        events_by_comp[ev["company_id"]].append(ev)

    enriched_companies = []
    sector_buckets: dict[str, list[dict]] = defaultdict(list)

    for comp in comp_rows:
        evs = events_by_comp[comp["id"]]
        monthly = build_monthly_series(evs, LOOKBACK_MONTHS)
        metrics = compute_company_metrics(evs, monthly)
        exec_read = generate_executive_read(comp, metrics, evs)
        entry = {
            **comp,
            "metrics": metrics,
            "executive_read": exec_read,
            "monthly_waveform": monthly,
            "events": evs,
        }
        enriched_companies.append(entry)
        sector_buckets[comp["sector"]].append(entry)

    # Sort companies by turbulence_index descending by default
    enriched_companies.sort(key=lambda c: (-c["metrics"]["turbulence_index"], c["name"]))

    # Compute Sector Pulse (previewing Layer 3 / Option C aggregation on the exact same SignalEvents!)
    sectors = []
    for sname, slist in sector_buckets.items():
        avg_turb = round(sum(c["metrics"]["turbulence_index"] for c in slist) / max(1, len(slist)))
        tot_restruct = sum(c["metrics"]["restructuring_36m"] for c in slist)
        tot_depart = sum(c["metrics"]["departures_36m"] for c in slist)
        tot_noise = sum(c["metrics"]["downgraded_noise_36m"] for c in slist)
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

    verified_total = sum(
        1 for e in all_events if e["skeptic_status"] in ("verified_turbulence", "verified_transition")
    )
    restructuring_total = sum(
        1 for e in all_events if e["signal_category"] == "restructuring_exit" and e["skeptic_status"] == "verified_turbulence"
    )
    departure_total = sum(
        1 for e in all_events if e["signal_category"] == "exec_departure" and e["skeptic_status"] in ("verified_turbulence", "verified_transition")
    )

    payload = {
        "generated_at": generated_at,
        "window_months": LOOKBACK_MONTHS,
        "summary": {
            "companies_tracked": len(enriched_companies),
            "sectors_seeded": len(sectors),
            "filings_inspected": filings_inspected,
            "verified_signals": verified_total,
            "restructuring_filings": restructuring_total,
            "exec_departures": departure_total,
            "noise_filtered_by_skeptic": events_downgraded,
        },
        "sectors": sectors,
        "companies": enriched_companies,
    }
    tmp_path = EXPORT_PATH.parent / f".atlas.{os.getpid()}.json.tmp"
    tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp_path, EXPORT_PATH)


if __name__ == "__main__":
    run_ingestion()
