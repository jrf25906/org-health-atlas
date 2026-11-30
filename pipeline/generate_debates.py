#!/usr/bin/env python3
"""
Org-Health Atlas — Stage 2 Pillar 2: Rival "Bull vs. Bear" Analyst Debate Engine (v2)

Synthesizes a strictly source-grounded, 3-role editorial debate for each of the 25 companies:
  - Bull Analyst (strategic renewal / disciplined efficiency / resilience case)
  - Bear Analyst (leadership churn / hidden layoffs / culture & frontline strain case)
  - Chief EX Editor (seasoned Fortune-500 EX synthesis, 90-day watch metric, & EX Taxonomy)

Hardened v2 guarantees:
  - Input dossier carries dated, excerpt-linked 8-Ks (all high-severity >= 65 + recent),
    explicit 12m vs 36m counts, Form 4 filing-cap boundaries, NLRB sample spans, and ATS sample sizes.
  - PROMPT_VERSION is folded into input_hash so prompt upgrades invalidate stale caches cleanly.
  - Partial refreshes NEVER wipe previously published SQLite debates; incomplete runs fail non-zero.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from detect_contradictions import detect_company_contradictions

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "atlas.db"
SCHEMA_PATH = ROOT / "pipeline" / "schema.sql"
ATLAS_JSON_PATH = ROOT / "web" / "public" / "data" / "atlas.json"
CACHE_DEBATES = ROOT / "data" / "cache_debates"

PROMPT_VERSION = "debate_v3_numeric_grounded"
MODEL_ALIAS = "sonnet"

ALLOWED_TAXONOMIES = (
    "Healthy Reset",
    "Managed Transition",
    "Acute Strain",
    "Structural Rot",
)

FORBIDDEN_UNGROUNDED_RE = re.compile(
    r"\b(?:glassdoor|blind\s+app|levels\.fyi|p/e\s+ratio|stock\s+price|market\s+cap|share\s+price|eps|ebitda|"
    r"below\s+sec\s+materiality|below\s+the\s+formal[- ]disclosure\s+line|unannounced\s+warn|internal\s+successor|"
    r"backfilled\s+from\s+inside|labor\s+friction\s+is\s+rising|rising\s+labor\s+friction|"
    r"attrition\s+or\s+hiring\s+freezes|reads\s+as\s+a\s+skill\s+shift|quiet\s+shrink|cut[- ]and[- ]reload|"
    r"only\s+primary[- ]source\s+trace|unexplained)\b",
    flags=re.I,
)

# Catch unit confusions like "15,000 WARN notices" or "6,897 WARN notices" (workers != notices!)
WARN_UNIT_CONFUSION_RE = re.compile(r"\b\d{1,3},\d{3}\s+warn\s+notices?\b", flags=re.I)

# Catch impossible NLRB subset phrasing ("9 open NLRB cases..., including 10 ULP...")
NLRB_SUBSET_CONFUSION_RE = re.compile(r"\bopen\s+nlrb\s+cases?\b[^.;]*\bincluding\b[^.;]*\b(?:ulp|rc|charges?)\b", flags=re.I)

DEBATE_SYSTEM_PROMPT = """You are running an audit-grade People Analytics & Org-Health Editorial Desk (McKinsey / Gallup partner caliber).
For EACH company in the input JSON array, produce a rival Bull vs. Bear debate plus a Chief EX Editor Verdict using EXCLUSIVELY the verified primary-source facts inside that company's input dossier.

NON-NEGOTIABLE FACTUAL PRECISION RULES (AUDITED AGAINST RAW SEC & LABOR FILINGS):
1. ZERO FABRICATION OR EXTERNAL CLAIMS: Cite ONLY numbers, dates, executive names, WARN worker counts, 10-K headcount/theme figures, Form 4 dollar totals, NLRB counts, and ATS metrics present in the input dossier. NEVER mention Glassdoor, Blind, stock prices, P/E, revenue, or unstated causes (no "attrition or hiring freezes", no "below SEC materiality", no "unannounced WARN").
2. DISTINGUISH ANNOUNCEMENT, FILING, AND EFFECTIVE DATES: Check each 8-K's `report_date`, `filed_at`, and `excerpt` carefully in chronological order! NEVER call `report_date` the "filing date" if `filed_at` is different! If an 8-K announces a future effective date (e.g., Dec 1, 2026 after the Nov 2026 snapshot), describe it as a "pending/scheduled transition", NEVER as completed turnover! Conversely, if a LATER 8-K already refers to the departing officer as "former" (e.g., a Sept 2026 Transition Agreement with the "former Chief Financial Officer"), the handoff has ALREADY occurred—do NOT treat it as still pending or watch for an Item 5.02 confirming it! If a later 8-K reinstates a CEO, do NOT treat the temporary interim CEO as still unresolved!
3. DISTINGUISH UNITS & SCOPES EXACTLY:
   - `warn_workers_36m` is AFFECTED WORKERS; `warn_clusters_36m` is NOTICE CLUSTERS. NEVER call affected workers "WARN notices"!
   - `restructuring_8k_205_12m` is the 12-month count; `restructuring_8k_205_36m` is the 36-month count. NEVER conflate them!
   - Check EVERY officer departure in `source_linked_8ks` before calling a period "board-only exits" (if an EVP/officer departed in 2025, do not call 2025–26 "board-only"!).
   - When citing 10-K theme counts, check `ten_k_prior_word_count` vs `ten_k_latest_word_count` so a shorter section isn't misrepresented as a culture collapse.
   - `form4_all_insiders_10b5_1_usd` covers ALL insiders (officers + directors), NOT officers alone. When `form4_hit_filing_cap` is true, cite `form4_coverage_since`.
   - `nlrb_open_cases` is from a capped sample (`nlrb_sampled_cases` since `nlrb_oldest_date`), NOT a trend. NEVER say "rising labor friction". NEVER write "X open NLRB cases..., including Y ULP/RC cases"—ALWAYS state open sample count and 12-month ULP/RC filing counts separately (e.g., "9 open NLRB cases in a 28-case sample; separately, 10 ULP and 1 RC case filed in the last 12 months").
   - `roster_removed_no_502` means no longer listed on the 10-K officer roster without a matching Item 5.02 filing—NEVER assert confirmed departure from the employer.
4. NO INVENTED CLAIMS, UNIVERSAL ABSENCE CLAIMS, OR MATERIALITY INFERENCES: Scope any absence statement strictly to the Atlas dataset (e.g., "in the tracked Item 5.02 excerpt" or "within tracked SEC/WARN filings")—NEVER claim "the only primary-source trace" globally, NEVER call an event globally "unexplained", and NEVER claim "the filings gave no reason" when Exhibits/press releases/10-Qs are outside the excerpt! NEVER infer "below SEC materiality" or "below the formal-disclosure line". NEVER say "internal successor", "from inside", "same-day handoff" (unless dates match), "skill shift", "quiet shrink", or "cut-and-reload". NEVER describe a future-effective CEO change (e.g., Dec 1, 2026) as already completed before Dec 1! NEVER invent numbers not in the dossier!
5. INTERNAL TRANSFERS VS. ADVISORY TRANSITIONS: Only describe an 8-K move as an ongoing internal role transfer if the filing names a permanent operating/board role (e.g., Chief Technologist, Executive Chair). NEVER claim that stepping down from CFO/CCO to serve as a temporary "advisor to the CEO" or "senior advisor" is "not an exit" or proves continued employment—standard SEC separation agreements use brief advisory windows before full departure!
6. CHIEF EX EDITOR TAXONOMY (choose ONE exact enum value):
   - "Healthy Reset": Disciplined modernization or structurally calm primary-source profile with low/contained churn.
   - "Managed Transition": Meaningful executive succession, regional WARN adjustments, or skill-shift hiring that appears orderly/contained relative to company scale.
   - "Acute Strain": Active high-severity organizational pressure—multiple formal Item 2.05 restructurings, CEO/C-suite upheaval, sharp headcount contraction, or heavy multi-state layoffs.
   - "Structural Rot": Chronic, compounding multi-layer breakdown across repeated restructurings, leadership turnover, deep workforce contraction, and governance/frontline friction.
7. `key_watch_metric`: One concrete, future-looking 90-day primary-source watchpoint (never reference a past vote date as upcoming!).

Return ONLY a valid JSON array (no markdown fences, no commentary) with one object per company:
[
  {
    "company_id": "string",
    "suggested_taxonomy": "Healthy Reset | Managed Transition | Acute Strain | Structural Rot",
    "confidence": "high | medium",
    "bull_thesis": "One sharp sentence (<= 220 chars).",
    "bull_points": ["Evidence-backed bullet 1 (<= 210 chars)", "Evidence-backed bullet 2", "Evidence-backed bullet 3"],
    "bear_thesis": "One sharp sentence (<= 220 chars).",
    "bear_points": ["Evidence-backed bullet 1 (<= 210 chars)", "Evidence-backed bullet 2", "Evidence-backed bullet 3"],
    "editor_verdict": "2-3 crisp sentences weighing Bull vs. Bear (<= 480 chars).",
    "key_watch_metric": "One concrete 90-day primary-source watchpoint (<= 190 chars)."
  }
]"""


def build_fact_dossier(comp: dict, contradictions: list[dict]) -> tuple[dict, str]:
    """Construct a rich, source-linked primary-source dossier & stable SHA256 fingerprint."""
    m = comp.get("metrics") or {}
    hc = comp.get("human_capital_diff") or {}
    pg = comp.get("proxy_governance") or {}
    lr = comp.get("leadership_roster") or {}
    ats = comp.get("ats_pulse") or {}
    f4 = comp.get("form4_insider") or {}
    nlrb = comp.get("nlrb_labor") or {}

    verified_8ks = [
        e
        for e in (comp.get("events") or [])
        if e.get("source_type") == "sec_8k"
        and e.get("skeptic_status") in ("verified_turbulence", "verified_transition")
    ]
    # Keep ALL high-severity 8-Ks (>= 65: restructurings & CEO/C-suite exits) PLUS recent filings up to 14 unique
    high_sev = [e for e in verified_8ks if int(e.get("severity") or 0) >= 65]
    selected_8ks: list[dict] = []
    seen_ids: set[str] = set()
    for e in high_sev + verified_8ks:
        if e["id"] in seen_ids:
            continue
        seen_ids.add(e["id"])
        selected_8ks.append(e)
        if len(selected_8ks) >= 14:
            break
    selected_8ks.sort(key=lambda x: x["occurred_at"], reverse=True)

    top_8ks = [
        {
            "event_id": e["id"],
            "accession": e.get("external_id"),
            "source_url": e.get("primary_source_url"),
            "report_date": e["occurred_at"],
            "filed_at": e.get("filed_at"),
            "cat": e["signal_category"],
            "sev": e["severity"],
            "title": e["title"],
            "excerpt": (e.get("raw_excerpt") or "")[:260],
        }
        for e in selected_8ks
    ]

    # Include deduplicated follow-up Item 5.02 transition/separation 8-Ks (not double-counted in turbulence metrics,
    # but critical for confirming whether a previously announced handoff has already occurred or has a scheduled date)
    followup_8ks = [
        {
            "event_id": e["id"],
            "accession": e.get("external_id"),
            "source_url": e.get("primary_source_url"),
            "report_date": e["occurred_at"],
            "filed_at": e.get("filed_at"),
            "title": e["title"],
            "excerpt": (e.get("raw_excerpt") or "")[:260],
        }
        for e in (comp.get("events") or [])
        if e.get("source_type") == "sec_8k"
        and e.get("skeptic_status") == "downgraded_routine"
        and e.get("signal_category") == "exec_departure"
    ]

    warn_evs = [
        e
        for e in (comp.get("events") or [])
        if e.get("signal_category") == "layoff_warn"
        and e.get("skeptic_status") in ("verified_turbulence", "verified_transition")
    ]
    warn_states = sorted(
        {(e.get("metadata") or {}).get("state", "") for e in warn_evs if (e.get("metadata") or {}).get("state")}
    )

    themes_compact = {
        t["key"]: f"{t['prior']}->{t['latest']}"
        for t in (hc.get("themes") or [])
        if t.get("prior") or t.get("latest")
    }

    dossier = {
        "prompt_version": PROMPT_VERSION,
        "company_id": comp["id"],
        "name": comp["name"],
        "ticker": comp["ticker"],
        "sector": comp["sector"],
        "turbulence_index": m.get("turbulence_index"),
        "regime": m.get("regime"),
        "restructuring_8k_205_36m": m.get("restructuring_36m"),
        "restructuring_8k_205_12m": m.get("restructuring_12m"),
        "officer_board_exits_36m": m.get("departures_36m"),
        "officer_board_exits_12m": m.get("departures_12m"),
        "warn_workers_36m": m.get("warn_workers_36m"),
        "warn_clusters_36m": m.get("warn_events_36m"),
        "warn_states": warn_states,
        "headcount_prior": hc.get("prior_headcount"),
        "headcount_latest": hc.get("latest_headcount"),
        "headcount_delta_pct": hc.get("headcount_delta_pct"),
        "rhetoric_shift_score": hc.get("rhetoric_shift_score"),
        "ten_k_prior_fy": hc.get("prior_fy"),
        "ten_k_latest_fy": hc.get("latest_fy"),
        "ten_k_prior_word_count": hc.get("prior_word_count"),
        "ten_k_latest_word_count": hc.get("latest_word_count"),
        "ten_k_themes_yoy": themes_compact,
        "ceo_pay_ratio": pg.get("ceo_pay_ratio_latest"),
        "median_worker_pay": pg.get("median_worker_pay_latest"),
        "say_on_pay_dissent_pct": pg.get("say_on_pay_dissent_pct"),
        "say_on_pay_date": pg.get("say_on_pay_date"),
        "roster_removed_no_502": [o["name"] for o in (lr.get("removed") or []) if not o.get("also_in_8k")],
        "ats_open_roles": ats.get("total_open_roles") if ats.get("status") == "live" else None,
        "ats_sampled_roles": ats.get("sampled_roles") if ats.get("status") == "live" else None,
        "ats_ai_role_pct": ats.get("ai_role_pct") if ats.get("status") == "live" else None,
        "form4_coverage_since": f4.get("coverage_since"),
        "form4_hit_filing_cap": bool(f4.get("hit_filing_cap")) if f4 else False,
        "form4_officer_disc_usd": round(float(f4.get("discretionary_sale_usd") or 0.0)),
        "form4_all_insiders_10b5_1_usd": round(float(f4.get("scheduled_10b5_1_usd") or 0.0)),
        "form4_director_disc_usd": round(float(f4.get("director_sale_usd") or 0.0)),
        "form4_buys_usd": round(float(f4.get("open_market_buy_usd") or 0.0)),
        "nlrb_open_cases": nlrb.get("open_cases_count"),
        "nlrb_sampled_cases": nlrb.get("matched_cases_sampled"),
        "nlrb_oldest_date": nlrb.get("oldest_sampled_date"),
        "nlrb_ulp_12m": nlrb.get("ulp_ca_12m"),
        "nlrb_union_rc_12m": nlrb.get("union_rc_12m"),
        "source_linked_8ks": top_8ks,
        "contradictions": [
            {"code": x["code"], "severity": x["severity"], "evidence": x.get("evidence") or {}}
            for x in contradictions
        ],
    }
    if followup_8ks:
        dossier["followup_transition_8ks"] = followup_8ks
    canonical = json.dumps(dossier, sort_keys=True, ensure_ascii=False)
    input_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return dossier, input_hash


def cache_path(company_id: str, input_hash: str) -> Path:
    CACHE_DEBATES.mkdir(parents=True, exist_ok=True)
    return CACHE_DEBATES / f"{company_id}_{input_hash}.json"


def load_cached_debate(company_id: str, input_hash: str) -> dict | None:
    p = cache_path(company_id, input_hash)
    if p.exists() and p.stat().st_size > 50:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if data.get("input_hash") == input_hash and data.get("suggested_taxonomy") in ALLOWED_TAXONOMIES:
                return data
        except json.JSONDecodeError:
            return None
    return None


def _extract_dossier_numbers(dossier: dict) -> set[float]:
    """Collect legitimate primary & derived numbers from dossier (excluding accession/URL/hash/severity IDs)."""
    nums: set[float] = {10.0, 12.0, 36.0, 50.0, 90.0, 100.0}
    sanitized = dict(dossier)
    for list_key in ("source_linked_8ks", "followup_transition_8ks"):
        if isinstance(sanitized.get(list_key), list):
            sanitized[list_key] = [
                {k: v for k, v in item.items() if k not in ("event_id", "accession", "source_url", "sev")}
                for item in sanitized[list_key]
            ]
    raw_str = json.dumps(sanitized, ensure_ascii=False)
    for tok in re.findall(r"(?<![A-Za-z0-9/])\d[\d,]*(?:\.\d+)?", raw_str):
        try:
            v = abs(float(tok.replace(",", "")))
        except ValueError:
            continue
        nums.add(v)
        if v >= 1_000_000:
            nums.add(round(v / 1e6, 2))
            nums.add(round(v / 1e6, 1))
            nums.add(round(v / 1e6))
            nums.add(round(v / 1e9, 2))
            nums.add(round(v / 1e9, 1))
        elif v >= 1_000:
            nums.add(round(v / 1e3, 1))
            nums.add(round(v / 1e3))
    # Derived legitimate ratios (WARN % of headcount, headcount diff, Say-on-Pay approval %)
    hc_latest = dossier.get("headcount_latest") or 0
    hc_prior = dossier.get("headcount_prior") or 0
    warn_w = dossier.get("warn_workers_36m") or 0
    if hc_latest > 0 and warn_w > 0:
        nums.add(round((warn_w / hc_latest) * 100.0, 2))
        nums.add(round((warn_w / hc_latest) * 100.0, 1))
    if hc_latest > 0 and hc_prior > 0:
        nums.add(abs(hc_latest - hc_prior))
    dissent = dossier.get("say_on_pay_dissent_pct")
    if dissent is not None:
        nums.add(round(100.0 - float(dissent), 1))
    for combo in (
        (dossier.get("form4_officer_disc_usd") or 0) + (dossier.get("form4_all_insiders_10b5_1_usd") or 0),
        (dossier.get("form4_director_disc_usd") or 0) + (dossier.get("form4_all_insiders_10b5_1_usd") or 0),
        (dossier.get("form4_officer_disc_usd") or 0) + (dossier.get("form4_director_disc_usd") or 0),
    ):
        if combo > 0:
            nums.add(float(combo))
            nums.add(round(combo / 1e6, 1))
            nums.add(round(combo / 1e6))
            nums.add(round(combo / 1e9, 2))
    return nums


def check_numeric_grounding(text: str, dossier: dict, company_id: str) -> None:
    """
    Semantic + general numeric grounding check:
      1. Explicitly verifies any '<N> restructuring(s)' count against dossier 2.05 counts (catches '999 restructurings'
         even if an unrelated dollar amount like $999,451 exists in Form 4!).
      2. Rejects any standalone large number (>= 32, excluding years/form codes/'per 1,000 words') absent from dossier.
    """
    # 1. Semantic count check for restructuring filings (Item 2.05)
    allowed_r = {
        int(dossier.get("restructuring_8k_205_36m") or 0),
        int(dossier.get("restructuring_8k_205_12m") or 0),
    }
    for m_r in re.finditer(r"(?<![.\d])\b(\d[\d,]*)\s+(?:formal\s+|item\s+2\.05\s+)?restructuring(?:s|\s+filings?|\s+8-ks?)\b", text, flags=re.I):
        cnt = int(m_r.group(1).replace(",", ""))
        if cnt not in allowed_r:
            raise ValueError(f"Ungrounded restructuring count '{m_r.group(0)}' (allowed {sorted(allowed_r)}) for {company_id}")

    # 2. General numeric grounding check (stripped of accession/URL/severity noise)
    allowed = _extract_dossier_numbers(dossier)
    cleaned = re.sub(
        r"\b(?:10b5-1|5\.02|2\.05|2\.06|5\.07|8-K|10-K|10-Q|14A|Form\s+4|FY\d{2,4}|20\d{2}-\d{2}-\d{2}|per\s+1,000\s+words)\b",
        " ",
        text,
        flags=re.I,
    )
    for m in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*(billion|million|thousand|B|M|K)?\b", cleaned):
        raw_num, unit = m.group(1), (m.group(2) or "").lower()
        try:
            val = float(raw_num.replace(",", ""))
        except ValueError:
            continue
        if not unit and (val <= 31 or 1990 <= val <= 2035):
            continue
        candidates = [val]
        if unit in ("m", "million"):
            candidates.append(val * 1e6)
        elif unit in ("b", "billion"):
            candidates.append(val * 1e9)
        elif unit in ("k", "thousand"):
            candidates.append(val * 1e3)
        matched = any(
            any(abs(c - a) <= max(1.0, abs(a) * 0.025) for a in allowed)
            for c in candidates
        )
        if not matched:
            raise ValueError(f"Ungrounded number '{m.group(0).strip()}' in debate for {company_id}")


def validate_debate_entry(raw: dict, company_id: str, input_hash: str, dossier: dict | None = None) -> dict:
    """Strictly validate enum constraints, required fields, banned phrases, and numeric grounding."""
    taxonomy = str(raw.get("suggested_taxonomy", "")).strip()
    if taxonomy not in ALLOWED_TAXONOMIES:
        raise ValueError(f"Invalid suggested_taxonomy '{taxonomy}' for {company_id}")

    confidence = str(raw.get("confidence", "medium")).strip().lower()
    if confidence not in ("high", "medium"):
        confidence = "medium"

    bull_thesis = str(raw.get("bull_thesis", "")).strip()[:280]
    bear_thesis = str(raw.get("bear_thesis", "")).strip()[:280]
    editor_verdict = str(raw.get("editor_verdict", "")).strip()[:580]
    key_watch_metric = str(raw.get("key_watch_metric", "")).strip()[:220]
    bull_points = [str(x).strip()[:240] for x in (raw.get("bull_points") or []) if str(x).strip()][:3]
    bear_points = [str(x).strip()[:240] for x in (raw.get("bear_points") or []) if str(x).strip()][:3]

    if (
        not bull_thesis
        or not bear_thesis
        or not editor_verdict
        or len(key_watch_metric) < 20
        or len(bull_points) < 2
        or len(bear_points) < 2
    ):
        raise ValueError(f"Incomplete debate fields for {company_id}")

    combined = " ".join([bull_thesis, bear_thesis, editor_verdict, key_watch_metric, *bull_points, *bear_points])
    m_forbid = FORBIDDEN_UNGROUNDED_RE.search(combined)
    if m_forbid:
        raise ValueError(f"Ungrounded claim '{m_forbid.group(0)}' in debate for {company_id}")
    m_unit = WARN_UNIT_CONFUSION_RE.search(combined)
    if m_unit:
        raise ValueError(f"WARN unit confusion '{m_unit.group(0)}' (workers called notices) for {company_id}")
    m_nlrb = NLRB_SUBSET_CONFUSION_RE.search(combined)
    if m_nlrb:
        raise ValueError(f"NLRB open-vs-12m subset confusion '{m_nlrb.group(0)}' for {company_id}")
    if dossier is not None:
        check_numeric_grounding(combined, dossier, company_id)

    return {
        "company_id": company_id,
        "input_hash": input_hash,
        "suggested_taxonomy": taxonomy,
        "confidence": confidence,
        "bull_thesis": bull_thesis,
        "bull_points": bull_points,
        "bear_thesis": bear_thesis,
        "bear_points": bear_points,
        "editor_verdict": editor_verdict,
        "key_watch_metric": key_watch_metric,
        "model_id": f"claude-{MODEL_ALIAS}-{PROMPT_VERSION}",
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def generate_batch_debates(batch: list[tuple[dict, str]]) -> dict[str, dict]:
    dossiers = [d for d, _ in batch]
    hash_by_cid = {d["company_id"]: h for d, h in batch}
    dossier_by_cid = {d["company_id"]: d for d, _ in batch}

    prompt = (
        f"{DEBATE_SYSTEM_PROMPT}\n\n"
        f"Generate strictly grounded Bull vs. Bear debates + Chief EX Editor Verdicts for these {len(dossiers)} companies:\n"
        f"{json.dumps(dossiers, ensure_ascii=False)}"
    )
    res = subprocess.run(
        ["claude", "-p", "--model", MODEL_ALIAS, "--tools", ""],
        input=prompt,
        capture_output=True,
        text=True,
        timeout=210,
    )
    if res.returncode != 0:
        raise RuntimeError(f"claude debate batch failed (code {res.returncode}): {res.stderr[:250]}")

    raw_out = res.stdout.strip()
    m = re.search(r"\[\s*\{.*\}\s*\]", raw_out, flags=re.S)
    if not m:
        raise RuntimeError(f"Could not parse JSON array from debate output: {raw_out[:250]}")
    parsed = json.loads(m.group(0))

    results: dict[str, dict] = {}
    for entry in parsed:
        cid = str(entry.get("company_id", "")).strip()
        if cid not in hash_by_cid:
            continue
        clean = validate_debate_entry(entry, cid, hash_by_cid[cid], dossier=dossier_by_cid[cid])
        cache_path(cid, hash_by_cid[cid]).write_text(json.dumps(clean, indent=2), encoding="utf-8")
        results[cid] = clean
    return results


def persist_debates_safely(conn: sqlite3.Connection, resolved: dict[str, dict], expected_ids: set[str]) -> bool:
    """
    Upsert all resolved debates without deleting existing published rows on partial failure.
    Returns True iff the full expected company set was resolved.
    """
    for cid, d in resolved.items():
        conn.execute(
            """
            INSERT INTO company_debates (
                company_id, input_hash, suggested_taxonomy, confidence,
                bull_thesis, bull_points_json, bear_thesis, bear_points_json,
                editor_verdict, key_watch_metric, model_id, generated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id) DO UPDATE SET
                input_hash=excluded.input_hash,
                suggested_taxonomy=excluded.suggested_taxonomy,
                confidence=excluded.confidence,
                bull_thesis=excluded.bull_thesis,
                bull_points_json=excluded.bull_points_json,
                bear_thesis=excluded.bear_thesis,
                bear_points_json=excluded.bear_points_json,
                editor_verdict=excluded.editor_verdict,
                key_watch_metric=excluded.key_watch_metric,
                model_id=excluded.model_id,
                generated_at=excluded.generated_at
            """,
            (
                cid,
                d["input_hash"],
                d["suggested_taxonomy"],
                d["confidence"],
                d["bull_thesis"],
                json.dumps(d["bull_points"]),
                d["bear_thesis"],
                json.dumps(d["bear_points"]),
                d["editor_verdict"],
                d["key_watch_metric"],
                d["model_id"],
                d["generated_at"],
            ),
        )
    return expected_ids.issubset(resolved.keys())


def run_debate_generation(
    batch_size: int = 5,
    db_path: Path | None = None,
    atlas_json_path: Path | None = None,
) -> None:
    target_db = db_path or DB_PATH
    target_atlas = atlas_json_path or ATLAS_JSON_PATH
    conn = sqlite3.connect(target_db)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    atlas = json.loads(target_atlas.read_text(encoding="utf-8"))
    expected_ids = {c["id"] for c in atlas["companies"]}
    resolved: dict[str, dict] = {}
    missing: list[tuple[dict, str]] = []

    for comp in atlas["companies"]:
        contradictions = detect_company_contradictions(comp)
        dossier, ihash = build_fact_dossier(comp, contradictions)
        cached = load_cached_debate(comp["id"], ihash)
        if cached is not None:
            resolved[comp["id"]] = cached
        else:
            missing.append((dossier, ihash))

    if missing:
        print(f"Generating v3 source-linked Bull vs. Bear debates for {len(missing)} uncached companies (batches of {batch_size})...")
        for i in range(0, len(missing), batch_size):
            chunk = missing[i : i + batch_size]
            bnum = (i // batch_size) + 1
            btot = (len(missing) + batch_size - 1) // batch_size
            tickers = ", ".join(d["ticker"] for d, _ in chunk)
            print(f"  → Batch {bnum}/{btot}: {tickers}...")
            try:
                resolved.update(generate_batch_debates(chunk))
            except Exception as exc:
                print(f"  [WARN] Batch {bnum} failed ({exc}); retrying individually...")
                for single in chunk:
                    try:
                        resolved.update(generate_batch_debates([single]))
                    except Exception as exc2:
                        print(f"  [ERR] Failed {single[0]['ticker']}: {exc2}")
    else:
        print(f"Loaded all {len(resolved)} v3 Bull vs. Bear debates from permanent input-hash cache.")

    complete = persist_debates_safely(conn, resolved, expected_ids)
    conn.commit()
    conn.close()

    for cid, d in resolved.items():
        print(f"  ✓ [{cid.upper():5s}] {d['suggested_taxonomy']:18s} ({d['confidence']:6s}) | Watch: {d['key_watch_metric'][:72]}")

    if not complete:
        missing_ids = sorted(expected_ids - set(resolved.keys()))
        print(f"\n[ERR] Incomplete debate refresh: missing {missing_ids}. Preserved existing SQLite rows.")
        sys.exit(1)

    print(f"\n✓ Stored {len(resolved)}/{len(expected_ids)} grounded v3 Bull vs. Bear analyst debates in SQLite.")


if __name__ == "__main__":
    import argparse
    from roster_config import resolve_roster

    p = argparse.ArgumentParser(description="Generate source-linked Bull vs. Bear debates.")
    p.add_argument("--roster", default=None, help="Optional client roster JSON path")
    p.add_argument("--batch-size", type=int, default=5)
    p.add_argument(
        "--allow-external-llm",
        action="store_true",
        help="Explicit opt-in required to send private client roster data to external Claude CLI",
    )
    args = p.parse_args()
    ctx = resolve_roster(args.roster)
    if not ctx.is_flagship and not args.allow_external_llm:
        raise PermissionError(
            f"Refusing to send private client roster '{ctx.slug}' to external LLM without --allow-external-llm."
        )
    run_debate_generation(batch_size=args.batch_size, db_path=ctx.db_path, atlas_json_path=ctx.atlas_json_path)
