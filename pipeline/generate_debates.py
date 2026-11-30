#!/usr/bin/env python3
"""
Org-Health Atlas — Stage 2 Pillar 2: Rival "Bull vs. Bear" Analyst Debate Engine

Synthesizes a primary-source-grounded, 3-role editorial debate for each of the 25 companies:
  - Bull Analyst (strategic renewal / disciplined efficiency / resilience case)
  - Bear Analyst (leadership churn / hidden layoffs / culture & frontline strain case)
  - Chief EX Editor (seasoned Fortune-500 EX synthesis, 90-day watch metric, & EX Taxonomy)

CACHED PERMANENTLY per (company_id, input_hash) in `data/cache_debates/` so unchanged
company dossiers require zero LLM calls. Stores validated results in `company_debates`.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from detect_contradictions import detect_company_contradictions

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "atlas.db"
SCHEMA_PATH = ROOT / "pipeline" / "schema.sql"
ATLAS_JSON_PATH = ROOT / "web" / "public" / "data" / "atlas.json"
CACHE_DEBATES = ROOT / "data" / "cache_debates"

ALLOWED_TAXONOMIES = (
    "Healthy Reset",
    "Managed Transition",
    "Acute Strain",
    "Structural Rot",
)

FORBIDDEN_UNGROUNDED_RE = re.compile(
    r"\b(?:glassdoor|blind\s+app|levels\.fyi|p/e\s+ratio|stock\s+price|market\s+cap|share\s+price|eps|ebitda)\b",
    flags=re.I,
)

DEBATE_SYSTEM_PROMPT = """You are running a rigorous, evidence-locked People Analytics & Org-Health Editorial Desk (McKinsey / Gallup partner caliber).
For EACH company in the input JSON array, produce a rival Bull vs. Bear debate plus a Chief EX Editor Verdict using EXCLUSIVELY the verified primary-source facts inside that company's input dossier.

STRICT GROUNDING RULES (NON-NEGOTIABLE):
1. ZERO FABRICATION: Cite ONLY numbers, dates, executive names, WARN worker counts, 10-K headcount/theme shifts, Form 4 dollar totals, NLRB counts, ATS role counts, and contradictions present in the input dossier. NEVER cite Glassdoor, Blind, stock prices, P/E ratios, revenue, or outside news not in the dossier.
2. BULL ANALYST: Build the strongest, most intellectually honest case that the company's signals reflect strategic discipline, healthy succession, AI modernization, or organizational resilience.
3. BEAR ANALYST: Build the sharpest, most candid skeptical case that the signals expose executive instability, hidden workforce contraction, frontline labor friction, insider selling divergence, or cultural erosion.
4. CHIEF EX EDITOR VERDICT: Weigh both sides candidly in 2-3 crisp sentences (zero corporate fluff or sycophancy). Choose ONE `suggested_taxonomy` from this exact enum:
   - "Healthy Reset": Deliberate restructuring/modernization with coherent leadership, limited uncontrolled churn, or strong growth/calm fundamentals.
   - "Managed Transition": Meaningful executive succession, skill-swap hiring, or regional adjustments that appear orderly and contained relative to company scale.
   - "Acute Strain": Active high-severity organizational pressure—multiple formal restructurings, CEO/C-suite upheaval, sharp headcount contraction, or heavy multi-state layoffs.
   - "Structural Rot": Chronic, compounding multi-layer breakdown across leadership turnover, repeated restructurings, deep workforce/frontline friction, and governance pushback.
5. `key_watch_metric`: One concrete, verifiable primary-source signal to watch over the next 90 days (e.g., "Next Form 10-K headcount vs. WA/CA WARN cadence" or "Q1 Form 4 officer selling vs. new CEO bench retention").

Return ONLY a valid JSON array (no markdown fences, no commentary) with one object per company:
[
  {
    "company_id": "string",
    "suggested_taxonomy": "Healthy Reset | Managed Transition | Acute Strain | Structural Rot",
    "confidence": "high | medium",
    "bull_thesis": "One sharp sentence (<= 220 chars).",
    "bull_points": ["Evidence-backed bullet 1 (<= 190 chars)", "Evidence-backed bullet 2", "Evidence-backed bullet 3"],
    "bear_thesis": "One sharp sentence (<= 220 chars).",
    "bear_points": ["Evidence-backed bullet 1 (<= 190 chars)", "Evidence-backed bullet 2", "Evidence-backed bullet 3"],
    "editor_verdict": "2-3 crisp sentences weighing Bull vs. Bear (<= 460 chars).",
    "key_watch_metric": "One concrete 90-day primary-source watchpoint (<= 180 chars)."
  }
]"""


def build_fact_dossier(comp: dict, contradictions: list[dict]) -> tuple[dict, str]:
    """Construct a compact, deterministic primary-source dossier & stable SHA256 fingerprint."""
    m = comp.get("metrics") or {}
    hc = comp.get("human_capital_diff") or {}
    pg = comp.get("proxy_governance") or {}
    lr = comp.get("leadership_roster") or {}
    ats = comp.get("ats_pulse") or {}
    f4 = comp.get("form4_insider") or {}
    nlrb = comp.get("nlrb_labor") or {}

    verified_evs = [
        e
        for e in (comp.get("events") or [])
        if e.get("skeptic_status") in ("verified_turbulence", "verified_transition")
    ]
    top_8ks = [
        {
            "date": e["occurred_at"],
            "cat": e["signal_category"],
            "sev": e["severity"],
            "title": e["title"],
        }
        for e in verified_evs
        if e["source_type"] == "sec_8k"
    ][:10]

    warn_states = sorted(
        {
            (e.get("metadata") or {}).get("state", "")
            for e in verified_evs
            if e["signal_category"] == "layoff_warn" and (e.get("metadata") or {}).get("state")
        }
    )

    themes_compact = {
        t["key"]: f"{t['prior']}->{t['latest']}"
        for t in (hc.get("themes") or [])
        if t.get("prior") or t.get("latest")
    }

    dossier = {
        "company_id": comp["id"],
        "name": comp["name"],
        "ticker": comp["ticker"],
        "sector": comp["sector"],
        "turbulence_index": m.get("turbulence_index"),
        "regime": m.get("regime"),
        "restructuring_8k_205_36m": m.get("restructuring_36m"),
        "officer_board_exits_36m": m.get("departures_36m"),
        "officer_board_exits_12m": m.get("departures_12m"),
        "warn_workers_36m": m.get("warn_workers_36m"),
        "warn_clusters_36m": m.get("warn_events_36m"),
        "warn_states": warn_states,
        "headcount_latest": hc.get("latest_headcount"),
        "headcount_delta_pct": hc.get("headcount_delta_pct"),
        "rhetoric_shift_score": hc.get("rhetoric_shift_score"),
        "ten_k_themes_yoy": themes_compact,
        "ceo_pay_ratio": pg.get("ceo_pay_ratio_latest"),
        "median_worker_pay": pg.get("median_worker_pay_latest"),
        "say_on_pay_dissent_pct": pg.get("say_on_pay_dissent_pct"),
        "roster_silent_exits": [o["name"] for o in (lr.get("removed") or []) if not o.get("also_in_8k")],
        "ats_open_roles": ats.get("total_open_roles") if ats.get("status") == "live" else None,
        "ats_ai_role_pct": ats.get("ai_role_pct") if ats.get("status") == "live" else None,
        "form4_officer_disc_usd": round(float(f4.get("discretionary_sale_usd") or 0.0)),
        "form4_10b5_1_usd": round(float(f4.get("scheduled_10b5_1_usd") or 0.0)),
        "form4_director_usd": round(float(f4.get("director_sale_usd") or 0.0)),
        "form4_buys_usd": round(float(f4.get("open_market_buy_usd") or 0.0)),
        "nlrb_open_cases": nlrb.get("open_cases_count"),
        "nlrb_ulp_12m": nlrb.get("ulp_ca_12m"),
        "nlrb_union_rc_12m": nlrb.get("union_rc_12m"),
        "top_verified_8ks": top_8ks,
        "contradictions": [
            {"code": x["code"], "severity": x["severity"], "evidence": x.get("evidence") or {}}
            for x in contradictions
        ],
    }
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


def validate_debate_entry(raw: dict, company_id: str, input_hash: str) -> dict:
    """Strictly validate enum constraints, lengths, and zero ungrounded external-source leakage."""
    taxonomy = str(raw.get("suggested_taxonomy", "")).strip()
    if taxonomy not in ALLOWED_TAXONOMIES:
        raise ValueError(f"Invalid suggested_taxonomy '{taxonomy}' for {company_id}")

    confidence = str(raw.get("confidence", "medium")).strip().lower()
    if confidence not in ("high", "medium"):
        confidence = "medium"

    bull_thesis = str(raw.get("bull_thesis", "")).strip()[:280]
    bear_thesis = str(raw.get("bear_thesis", "")).strip()[:280]
    editor_verdict = str(raw.get("editor_verdict", "")).strip()[:560]
    key_watch_metric = str(raw.get("key_watch_metric", "")).strip()[:220]
    bull_points = [str(x).strip()[:240] for x in (raw.get("bull_points") or []) if str(x).strip()][:3]
    bear_points = [str(x).strip()[:240] for x in (raw.get("bear_points") or []) if str(x).strip()][:3]

    if not bull_thesis or not bear_thesis or not editor_verdict or len(bull_points) < 2 or len(bear_points) < 2:
        raise ValueError(f"Incomplete debate fields for {company_id}")

    combined = " ".join([bull_thesis, bear_thesis, editor_verdict, key_watch_metric, *bull_points, *bear_points])
    m_forbid = FORBIDDEN_UNGROUNDED_RE.search(combined)
    if m_forbid:
        raise ValueError(f"Ungrounded external reference '{m_forbid.group(0)}' in debate for {company_id}")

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
        "model_id": "claude-sonnet-debate-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def generate_batch_debates(batch: list[tuple[dict, str]]) -> dict[str, dict]:
    dossiers = [d for d, _ in batch]
    hash_by_cid = {d["company_id"]: h for d, h in batch}

    prompt = (
        f"{DEBATE_SYSTEM_PROMPT}\n\n"
        f"Generate grounded Bull vs. Bear debates + Chief EX Editor Verdicts for these {len(dossiers)} companies:\n"
        f"{json.dumps(dossiers, ensure_ascii=False)}"
    )
    res = subprocess.run(
        ["claude", "-p", "--model", "sonnet", "--tools", ""],
        input=prompt,
        capture_output=True,
        text=True,
        timeout=180,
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
        clean = validate_debate_entry(entry, cid, hash_by_cid[cid])
        cache_path(cid, hash_by_cid[cid]).write_text(json.dumps(clean, indent=2), encoding="utf-8")
        results[cid] = clean
    return results


def run_debate_generation(batch_size: int = 5) -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    atlas = json.loads(ATLAS_JSON_PATH.read_text(encoding="utf-8"))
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
        print(f"Generating rival Bull vs. Bear debates for {len(missing)} uncached companies (batches of {batch_size})...")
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
        print(f"Loaded all {len(resolved)} Bull vs. Bear debates from permanent input-hash cache.")

    conn.execute("DELETE FROM company_debates")
    for cid, d in resolved.items():
        conn.execute(
            """
            INSERT INTO company_debates (
                company_id, input_hash, suggested_taxonomy, confidence,
                bull_thesis, bull_points_json, bear_thesis, bear_points_json,
                editor_verdict, key_watch_metric, model_id, generated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
        print(f"  ✓ [{cid.upper():5s}] {d['suggested_taxonomy']:18s} ({d['confidence']:6s}) | Watch: {d['key_watch_metric'][:72]}")

    conn.commit()
    conn.close()
    print(f"\n✓ Stored {len(resolved)}/25 grounded Bull vs. Bear analyst debates in SQLite.")


if __name__ == "__main__":
    run_debate_generation()
