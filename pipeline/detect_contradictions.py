#!/usr/bin/env python3
"""
Org-Health Atlas — Stage 2 Pillar 1: Deterministic Cross-Signal Contradiction Detector

Audits each company across all 8 verified primary-source layers (SEC 8-K, 10-K Human Capital,
DEF 14A Proxy, 10-K Officer Roster, 6-State WARN, Open ATS APIs, SEC Form 4, Federal NLRB)
to surface verifiable "Say vs. Do" and cross-filing divergences with zero LLM hallucination.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "atlas.db"
SCHEMA_PATH = ROOT / "pipeline" / "schema.sql"
ATLAS_JSON_PATH = ROOT / "web" / "public" / "data" / "atlas.json"


def _cid(company_id: str, code: str) -> str:
    return hashlib.sha256(f"{company_id}|contradiction|{code}".encode("utf-8")).hexdigest()[:16]


def detect_company_contradictions(comp: dict) -> list[dict]:
    """
    Pure, deterministic contradiction rules operating strictly on one company's verified
    multi-layer record. Every number in `claim_side` and `reality_side` comes directly
    from primary fields on `comp`.
    """
    cid = comp["id"]
    name = comp["name"]
    m = comp.get("metrics") or {}
    hc = comp.get("human_capital_diff") or {}
    pg = comp.get("proxy_governance") or {}
    lr = comp.get("leadership_roster") or {}
    ats = comp.get("ats_pulse") or {}
    f4 = comp.get("form4_insider") or {}
    nlrb = comp.get("nlrb_labor") or {}
    events = comp.get("events") or []

    r36 = int(m.get("restructuring_36m") or 0)
    d36 = int(m.get("departures_36m") or 0)
    turb = int(m.get("turbulence_index") or 0)
    warn_w = int(m.get("warn_workers_36m") or 0)
    warn_e = int(m.get("warn_events_36m") or 0)
    warn_evs = [e for e in events if e.get("signal_category") == "layoff_warn"]
    warn_states = sorted({(e.get("metadata") or {}).get("state", "") for e in warn_evs if (e.get("metadata") or {}).get("state")})

    hc_delta = hc.get("headcount_delta_pct")
    latest_hc = hc.get("latest_headcount") or 0
    themes = {t["key"]: t for t in (hc.get("themes") or [])}
    dei_t = themes.get("dei_belonging") or {}
    ai_t = themes.get("ai_automation") or {}

    pay_ratio = pg.get("ceo_pay_ratio_latest")
    sop_dissent = pg.get("say_on_pay_dissent_pct")

    disc_usd = float(f4.get("discretionary_sale_usd") or 0.0)
    disc_sellers = int(f4.get("discretionary_sellers_count") or 0)
    sched_usd = float(f4.get("scheduled_10b5_1_usd") or 0.0)

    open_roles = int(ats.get("total_open_roles") or 0) if ats.get("status") == "live" else 0
    ai_role_pct = float(ats.get("ai_role_pct") or 0.0) if ats.get("status") == "live" else 0.0

    nlrb_open = int(nlrb.get("open_cases_count") or 0)
    nlrb_rc = int(nlrb.get("union_rc_12m") or 0)
    nlrb_ulp = int(nlrb.get("ulp_ca_12m") or 0)

    silent_exits = [o for o in (lr.get("removed") or []) if not o.get("also_in_8k")]

    found: list[dict] = []

    # 1. Silent Workforce Contraction (0 SEC Item 2.05s yet >= 1,000 WARN workers)
    if r36 == 0 and warn_w >= 1000:
        pct_str = f" ({(warn_w / latest_hc) * 100:.2f}% of {latest_hc:,} global staff)" if latest_hc > 0 else ""
        sev = "high" if (warn_w >= 3000 or (latest_hc > 0 and warn_w / latest_hc >= 0.02)) else "medium"
        found.append(
            {
                "id": _cid(cid, "silent_shrink"),
                "company_id": cid,
                "code": "silent_shrink",
                "title": "Silent Workforce Contraction (WARN Without 8-K 2.05)",
                "severity": sev,
                "claim_side": f"Zero Form 8-K Item 2.05 restructuring charges filed with the SEC in the active 36-month window.",
                "reality_side": (
                    f"{warn_w:,} affected workers recorded across {warn_e} official state WARN notice clusters "
                    f"({', '.join(warn_states)}){pct_str}."
                ),
                "evidence": {
                    "sec_205_count": 0,
                    "warn_workers_36m": warn_w,
                    "warn_clusters": warn_e,
                    "warn_states": warn_states,
                },
            }
        )

    # 2. Cut & Reload Churn (Active WARN layoffs or formal restructuring alongside heavy open hiring / AI hiring)
    if (warn_w >= 500 or r36 >= 2) and (open_roles >= 1000 or (open_roles >= 250 and ai_role_pct >= 10.0)):
        layoff_desc = (
            f"{warn_w:,} state WARN layoffs ({', '.join(warn_states)})"
            if warn_w >= 500
            else f"{r36} formal Form 8-K Item 2.05 restructuring filings"
        )
        found.append(
            {
                "id": _cid(cid, "cut_and_reload"),
                "company_id": cid,
                "code": "cut_and_reload",
                "title": "Cut & Reload Talent Churn",
                "severity": "medium",
                "claim_side": f"{name} currently lists {open_roles:,}+ open public roles ({ai_role_pct:.1f}% AI/ML tagged via {ats.get('ats_provider', 'ATS')}).",
                "reality_side": f"Simultaneously logged {layoff_desc} inside the 36-month window—indicating structural skill swap rather than clean growth.",
                "evidence": {
                    "open_roles": open_roles,
                    "ai_role_pct": ai_role_pct,
                    "warn_workers_36m": warn_w,
                    "restructuring_36m": r36,
                },
            }
        )

    # 3. C-Suite Discretionary Selling Into Strain (strictly isOfficer=1, excluding 10b5-1 & tax withholding)
    if disc_usd >= 5_000_000 and (turb >= 45 or (hc_delta is not None and hc_delta <= -3.0) or warn_w >= 500):
        strain_bits = []
        if turb >= 45:
            strain_bits.append(f"Turbulence Index {turb}/100 ({m.get('regime')})")
        if hc_delta is not None and hc_delta <= -3.0:
            strain_bits.append(f"{hc_delta:+.1f}% YoY 10-K headcount")
        if warn_w >= 500:
            strain_bits.append(f"{warn_w:,} WARN workers")
        found.append(
            {
                "id": _cid(cid, "insider_divergence"),
                "company_id": cid,
                "code": "insider_divergence",
                "title": "Discretionary Officer Selling Into Org Strain",
                "severity": "high" if disc_usd >= 15_000_000 else "medium",
                "claim_side": f"Active organizational strain signals: {'; '.join(strain_bits)}.",
                "reality_side": (
                    f"{disc_sellers} executive officer{'s' if disc_sellers != 1 else ''} sold "
                    f"${disc_usd / 1e6:.1f}M in non-10b5-1 discretionary Form 4 stock sales "
                    f"(separately from ${sched_usd / 1e6:.1f}M in scheduled 10b5-1 plans)."
                ),
                "evidence": {
                    "discretionary_sale_usd": disc_usd,
                    "discretionary_sellers_count": disc_sellers,
                    "scheduled_10b5_1_usd": sched_usd,
                    "turbulence_index": turb,
                },
            }
        )

    # 4. Culture Rhetoric Retreat vs. Pay Ratio / Labor Friction
    dei_prior = int(dei_t.get("prior") or 0)
    dei_latest = int(dei_t.get("latest") or 0)
    if dei_prior >= 3 and dei_latest <= dei_prior * 0.6 and ((pay_ratio and pay_ratio >= 250) or nlrb_open >= 5 or (sop_dissent and sop_dissent >= 15.0)):
        drop_pct = int(round(((dei_latest - dei_prior) / dei_prior) * 100))
        pressure_bits = []
        if pay_ratio and pay_ratio >= 250:
            pressure_bits.append(f"{pay_ratio:,}:1 CEO-to-median pay ratio")
        if nlrb_open >= 5:
            pressure_bits.append(f"{nlrb_open} open NLRB cases in sample")
        if sop_dissent and sop_dissent >= 15.0:
            pressure_bits.append(f"{sop_dissent:.1f}% Say-on-Pay shareholder dissent")
        found.append(
            {
                "id": _cid(cid, "rhetoric_retreat"),
                "company_id": cid,
                "code": "rhetoric_retreat",
                "title": "10-K Culture Rhetoric Retreat Amid Pay / Labor Tension",
                "severity": "high" if drop_pct <= -65 else "medium",
                "claim_side": f"Form 10-K DEI & Belonging disclosures dropped {drop_pct}% YoY ({dei_prior} → {dei_latest} mentions from {hc.get('prior_fy')} to {hc.get('latest_fy')}).",
                "reality_side": f"Coincides with measurable workforce/governance friction: {', '.join(pressure_bits)}.",
                "evidence": {
                    "dei_prior": dei_prior,
                    "dei_latest": dei_latest,
                    "ceo_pay_ratio_latest": pay_ratio,
                    "nlrb_open_cases": nlrb_open,
                    "say_on_pay_dissent_pct": sop_dissent,
                },
            }
        )

    # 5. Frontline Labor Friction Below SEC Radar
    if (nlrb_open >= 10 or nlrb_rc >= 2) and (r36 == 0 or turb < 45):
        regime_str = str(m.get("regime") or "Measured Shift")
        art = "an" if regime_str[:1].lower() in "aeiou" else "a"
        found.append(
            {
                "id": _cid(cid, "frontline_below_sec"),
                "company_id": cid,
                "code": "frontline_below_sec",
                "title": "Frontline Labor Friction Below SEC Radar",
                "severity": "high" if (nlrb_open >= 20 or nlrb_rc >= 3) else "medium",
                "claim_side": f"Corporate SEC filings register {r36} Item 2.05 restructurings and {art} {regime_str} score ({turb}/100).",
                "reality_side": (
                    f"Federal NLRB docket shows {nlrb_open} open cases in recent sample "
                    f"({nlrb_ulp} ULP charges, {nlrb_rc} union election petitions in 12m)."
                ),
                "evidence": {
                    "nlrb_open_cases": nlrb_open,
                    "nlrb_ulp_12m": nlrb_ulp,
                    "nlrb_rc_12m": nlrb_rc,
                    "turbulence_index": turb,
                },
            }
        )

    # 6. Quiet Leadership Bench Drain (10-K officer roster removals without matching 8-K departure)
    if len(silent_exits) >= 1:
        names = [o["name"] for o in silent_exits[:3]]
        found.append(
            {
                "id": _cid(cid, "quiet_bench_drain"),
                "company_id": cid,
                "code": "quiet_bench_drain",
                "title": "Quiet Leadership Bench Exit (10-K Roster Without 8-K)",
                "severity": "medium",
                "claim_side": f"No matching Form 8-K Item 5.02 departure filing for {', '.join(names)}.",
                "reality_side": (
                    f"Removed from the Form 10-K Executive Officer roster between {lr.get('prior_fy')} and {lr.get('latest_fy')} "
                    f"({len(silent_exits)} roster-only exit{'s' if len(silent_exits) != 1 else ''})."
                ),
                "evidence": {
                    "silent_exits": names,
                    "prior_fy": lr.get("prior_fy"),
                    "latest_fy": lr.get("latest_fy"),
                },
            }
        )

    # 7. Shareholder Pay Revolt Alongside High Pay Ratio or Strain
    if sop_dissent is not None and sop_dissent >= 15.0:
        found.append(
            {
                "id": _cid(cid, "shareholder_pay_revolt"),
                "company_id": cid,
                "code": "shareholder_pay_revolt",
                "title": "Shareholder Say-on-Pay Pushback",
                "severity": "high" if sop_dissent >= 25.0 else "medium",
                "claim_side": (
                    f"CEO-to-median worker pay ratio stands at {pay_ratio:,}:1"
                    if pay_ratio
                    else f"Executive compensation submitted to annual Say-on-Pay vote"
                ) + ".",
                "reality_side": f"Shareholders cast {sop_dissent:.1f}% dissent against executive pay in Form 8-K Item 5.07 ({pg.get('say_on_pay_date')}).",
                "evidence": {
                    "say_on_pay_dissent_pct": sop_dissent,
                    "ceo_pay_ratio_latest": pay_ratio,
                    "say_on_pay_date": pg.get("say_on_pay_date"),
                },
            }
        )

    # 8. AI Rhetoric Surge vs. Flat/Shrinking Workforce
    ai_prior = int(ai_t.get("prior") or 0)
    ai_latest = int(ai_t.get("latest") or 0)
    if ((ai_latest > ai_prior and ai_latest >= 2) or ai_role_pct >= 12.0) and ((hc_delta is not None and hc_delta <= 0.0) or warn_w >= 500):
        ai_signal = (
            f"10-K AI & Automation mentions rose {ai_prior} → {ai_latest}"
            if ai_latest > ai_prior and ai_latest >= 2
            else f"{ai_role_pct:.1f}% of sampled open ATS roles are AI/ML focused"
        )
        workforce_bits = []
        if hc_delta is not None and hc_delta <= 0.0:
            workforce_bits.append(f"{hc_delta:+.1f}% YoY 10-K headcount")
        if warn_w >= 500:
            workforce_bits.append(f"{warn_w:,} WARN layoffs")
        found.append(
            {
                "id": _cid(cid, "ai_pivot_vs_headcount"),
                "company_id": cid,
                "code": "ai_pivot_vs_headcount",
                "title": "AI Rhetoric / Hiring Surge vs. Workforce Contraction",
                "severity": "medium",
                "claim_side": f"{ai_signal}, signaling aggressive automation/AI investment.",
                "reality_side": f"Paired with {', '.join(workforce_bits)}—pointing to AI-era operating-model compression.",
                "evidence": {
                    "ai_prior": ai_prior,
                    "ai_latest": ai_latest,
                    "ai_role_pct": ai_role_pct,
                    "headcount_delta_pct": hc_delta,
                    "warn_workers_36m": warn_w,
                },
            }
        )

    # Sort highest severity first, stable by code
    found.sort(key=lambda x: (0 if x["severity"] == "high" else 1, x["code"]))
    return found


def run_contradiction_detection() -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    # Use current authoritative atlas.json (already strictly 36m windowed & reconciled)
    atlas = json.loads(ATLAS_JSON_PATH.read_text(encoding="utf-8"))
    now_iso = datetime.now(timezone.utc).isoformat()

    conn.execute("DELETE FROM company_contradictions")
    total = 0
    high_cnt = 0
    for comp in atlas["companies"]:
        items = detect_company_contradictions(comp)
        for item in items:
            total += 1
            if item["severity"] == "high":
                high_cnt += 1
            conn.execute(
                """
                INSERT INTO company_contradictions (
                    id, company_id, code, title, severity,
                    claim_side, reality_side, evidence_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item["id"],
                    item["company_id"],
                    item["code"],
                    item["title"],
                    item["severity"],
                    item["claim_side"],
                    item["reality_side"],
                    json.dumps(item["evidence"]),
                    now_iso,
                ),
            )
        if items:
            codes = ", ".join(x["code"] for x in items)
            print(f"  → [{comp['ticker']:5s}] {len(items)} contradiction{'s' if len(items) != 1 else ''}: {codes}")

    conn.commit()
    conn.close()
    print(f"\n✓ Detected {total} verified cross-signal contradictions ({high_cnt} high-severity) across 25 companies.")


if __name__ == "__main__":
    run_contradiction_detection()
