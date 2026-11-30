#!/usr/bin/env python3
"""
Org-Health Atlas — Stage 2 Pillar 1: Deterministic Cross-Signal Contradiction Detector

Audits each company across all 8 verified primary-source layers (SEC 8-K, 10-K Human Capital,
DEF 14A Proxy, 10-K Officer Roster, 6-State WARN, Open ATS APIs, SEC Form 4, Federal NLRB)
to surface verifiable cross-filing divergences with neutral, strictly evidence-bounded wording.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "atlas.db"
SCHEMA_PATH = ROOT / "pipeline" / "schema.sql"
ATLAS_JSON_PATH = ROOT / "web" / "public" / "data" / "atlas.json"


def _cid(company_id: str, code: str) -> str:
    return hashlib.sha256(f"{company_id}|contradiction|{code}".encode("utf-8")).hexdigest()[:16]


def detect_company_contradictions(comp: dict) -> list[dict]:
    """
    Pure, deterministic cross-signal divergence rules operating strictly on one company's
    verified multi-layer record. Reports only verifiable facts with explicit time windows,
    sample caps, and zero invented causal inferences.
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
    turb = int(m.get("turbulence_index") or 0)
    warn_w = int(m.get("warn_workers_36m") or 0)
    warn_e = int(m.get("warn_events_36m") or 0)
    warn_evs = [e for e in events if e.get("signal_category") == "layoff_warn"]
    warn_states = sorted(
        {(e.get("metadata") or {}).get("state", "") for e in warn_evs if (e.get("metadata") or {}).get("state")}
    )

    hc_delta = hc.get("headcount_delta_pct")
    latest_hc = hc.get("latest_headcount") or 0
    prior_words = int(hc.get("prior_word_count") or 0)
    latest_words = int(hc.get("latest_word_count") or 0)
    themes = {t["key"]: t for t in (hc.get("themes") or [])}
    dei_t = themes.get("dei_belonging") or {}
    ai_t = themes.get("ai_automation") or {}

    pay_ratio = pg.get("ceo_pay_ratio_latest")
    sop_dissent = pg.get("say_on_pay_dissent_pct")
    sop_date = pg.get("say_on_pay_date") or ""

    disc_usd = float(f4.get("discretionary_sale_usd") or 0.0)
    disc_sellers = int(f4.get("discretionary_sellers_count") or 0)
    sched_usd = float(f4.get("scheduled_10b5_1_usd") or 0.0)
    f4_since = f4.get("coverage_since")
    f4_capped = bool(f4.get("hit_filing_cap"))

    is_ats_live = ats.get("status") == "live"
    open_roles = int(ats.get("total_open_roles") or 0) if is_ats_live else 0
    sampled_roles = int(ats.get("sampled_roles") or 0) if is_ats_live else 0
    ai_role_pct = float(ats.get("ai_role_pct") or 0.0) if is_ats_live else 0.0

    nlrb_open = int(nlrb.get("open_cases_count") or 0)
    nlrb_sampled = int(nlrb.get("matched_cases_sampled") or 0)
    nlrb_oldest = nlrb.get("oldest_sampled_date")
    nlrb_rc = int(nlrb.get("union_rc_12m") or 0)
    nlrb_ulp = int(nlrb.get("ulp_ca_12m") or 0)

    roster_only_removed = [o for o in (lr.get("removed") or []) if not o.get("also_in_8k")]

    found: list[dict] = []

    # 1. State WARN Layoffs Without SEC Form 8-K Item 2.05
    if r36 == 0 and warn_w >= 1000:
        ratio_pct = (warn_w / latest_hc) * 100.0 if latest_hc > 0 else 0.0
        pct_str = f" (equivalent to {ratio_pct:.2f}% of {latest_hc:,} global staff)" if latest_hc > 0 else ""
        sev = "high" if (warn_w >= 2500 and (latest_hc == 0 or ratio_pct >= 1.0)) else "medium"
        found.append(
            {
                "id": _cid(cid, "silent_shrink"),
                "company_id": cid,
                "code": "silent_shrink",
                "signal_class": "divergence",
                "title": "State WARN Layoffs Without SEC 8-K Item 2.05",
                "severity": sev,
                "claim_side": (
                    "Zero Form 8-K Item 2.05 restructuring filings recorded in the active 36-month window "
                    "(Item 2.05 applies only to qualifying plans with material charges; flags a disclosure-channel gap, not non-compliance)."
                ),
                "reality_side": (
                    f"{warn_w:,} affected workers logged across {warn_e} official U.S. state WARN notice clusters "
                    f"({', '.join(warn_states)}, 36m window){pct_str}."
                ),
                "evidence": {
                    "sec_205_count": 0,
                    "warn_workers_36m": warn_w,
                    "warn_clusters": warn_e,
                    "warn_states": warn_states,
                    "warn_pct_of_global_hc": round(ratio_pct, 2) if latest_hc > 0 else None,
                },
            }
        )

    # 2. Active Public Hiring Alongside 36m Layoff Filings (operating context, not automatic contradiction)
    if (warn_w >= 500 or r36 >= 2) and (open_roles >= 1000 or (open_roles >= 250 and sampled_roles >= 30 and ai_role_pct >= 10.0)):
        layoff_desc = (
            f"{warn_w:,} state WARN workers across {warn_e} notice clusters ({', '.join(warn_states)})"
            if warn_w >= 500
            else f"{r36} Form 8-K Item 2.05 restructuring filings"
        )
        ai_note = f" ({ai_role_pct:.1f}% AI/ML tagged across {sampled_roles} sampled postings)" if sampled_roles >= 30 else ""
        found.append(
            {
                "id": _cid(cid, "cut_and_reload"),
                "company_id": cid,
                "code": "cut_and_reload",
                "signal_class": "context",
                "title": "Active Open Hiring Alongside 36m Layoff Filings",
                "severity": "medium",
                "claim_side": f"Current public career API ({ats.get('ats_provider', 'ATS')}) lists {open_roles:,}+ open roles{ai_note}.",
                "reality_side": (
                    f"Inside the 36-month window, {name} also recorded {layoff_desc}. "
                    f"(Routine store/field turnover can coexist with corporate cuts; verify functional overlap.)"
                ),
                "evidence": {
                    "open_roles": open_roles,
                    "sampled_roles": sampled_roles,
                    "ai_role_pct": ai_role_pct,
                    "warn_workers_36m": warn_w,
                    "restructuring_36m": r36,
                },
            }
        )

    # 3. Discretionary Officer Form 4 Selling During Active Strain (explicit window & cap)
    if disc_usd >= 5_000_000 and (turb >= 45 or (hc_delta is not None and hc_delta <= -3.0) or warn_w >= 500):
        strain_bits = []
        if turb >= 45:
            strain_bits.append(f"Atlas Turbulence Index {turb}/100 ({m.get('regime')})")
        if hc_delta is not None and hc_delta <= -3.0:
            strain_bits.append(f"{hc_delta:+.1f}% YoY 10-K headcount")
        if warn_w >= 500:
            strain_bits.append(f"{warn_w:,} 36m WARN workers")
        window_note = f" (50-filing cap since {f4_since})" if (f4_capped and f4_since) else " (12m window)"
        found.append(
            {
                "id": _cid(cid, "insider_divergence"),
                "company_id": cid,
                "code": "insider_divergence",
                "title": "Discretionary Officer Form 4 Sales During Strain Period",
                "severity": "high" if disc_usd >= 15_000_000 else "medium",
                "claim_side": f"Concurrent strain indicators: {'; '.join(strain_bits)}.",
                "reality_side": (
                    f"{disc_sellers} executive officer{'s' if disc_sellers != 1 else ''} recorded "
                    f"${disc_usd / 1e6:.1f}M in non-10b5-1 Form 4 sales{window_note}, "
                    f"separate from ${sched_usd / 1e6:.1f}M in scheduled 10b5-1 insider sales."
                ),
                "evidence": {
                    "discretionary_sale_usd": disc_usd,
                    "discretionary_sellers_count": disc_sellers,
                    "scheduled_10b5_1_usd": sched_usd,
                    "coverage_since": f4_since,
                    "hit_filing_cap": f4_capped,
                    "turbulence_index": turb,
                },
            }
        )

    # 4. 10-K DEI Mention Rate Decline Amid Pay / Labor Friction (rate-normalized per 1,000 words!)
    dei_prior = int(dei_t.get("prior") or 0)
    dei_latest = int(dei_t.get("latest") or 0)
    prior_rate = (dei_prior / max(1, prior_words)) * 1000.0 if prior_words > 0 else float(dei_prior)
    latest_rate = (dei_latest / max(1, latest_words)) * 1000.0 if latest_words > 0 else float(dei_latest)
    rate_drop_pct = int(round(((prior_rate - latest_rate) / prior_rate) * 100.0)) if prior_rate > 0 else 0
    if (
        dei_prior >= 3
        and rate_drop_pct >= 35
        and ((pay_ratio and pay_ratio >= 250) or nlrb_open >= 5 or (sop_dissent and sop_dissent >= 15.0))
    ):
        pressure_bits = []
        if pay_ratio and pay_ratio >= 250:
            pressure_bits.append(f"{pay_ratio:,}:1 CEO-to-median pay ratio")
        if nlrb_open >= 5:
            pressure_bits.append(f"{nlrb_open} open NLRB cases in sample")
        if sop_dissent and sop_dissent >= 15.0:
            pressure_bits.append(f"{sop_dissent:.1f}% Say-on-Pay dissent ({sop_date[:4]})")
        found.append(
            {
                "id": _cid(cid, "rhetoric_retreat"),
                "company_id": cid,
                "code": "rhetoric_retreat",
                "title": "10-K DEI Disclosure Rate Declined Amid Pay / Labor Pressure",
                "severity": "high" if rate_drop_pct >= 65 else "medium",
                "claim_side": (
                    f"Form 10-K DEI & Belonging mention rate declined {rate_drop_pct}% YoY "
                    f"({dei_prior} → {dei_latest} mentions; {prior_rate:.1f} → {latest_rate:.1f} per 1k words, "
                    f"{hc.get('prior_fy')} to {hc.get('latest_fy')})."
                ),
                "reality_side": f"Observed alongside: {', '.join(pressure_bits)}.",
                "evidence": {
                    "dei_prior": dei_prior,
                    "dei_latest": dei_latest,
                    "prior_rate_per_1k": round(prior_rate, 2),
                    "latest_rate_per_1k": round(latest_rate, 2),
                    "rate_drop_pct": rate_drop_pct,
                    "ceo_pay_ratio_latest": pay_ratio,
                    "nlrb_open_cases": nlrb_open,
                    "say_on_pay_dissent_pct": sop_dissent,
                },
            }
        )

    # 5. Elevated NLRB Frontline Docket With Zero SEC Item 2.05 Restructurings
    if r36 == 0 and (nlrb_open >= 12 or nlrb_rc >= 2):
        sample_span = f"since {nlrb_oldest}" if nlrb_oldest else "recent sample"
        cap_plus = "+" if nlrb_sampled >= 30 and nlrb_open >= 30 else ""
        found.append(
            {
                "id": _cid(cid, "frontline_below_sec"),
                "company_id": cid,
                "code": "frontline_below_sec",
                "title": "Active NLRB Frontline Docket Without SEC Restructuring Filings",
                "severity": "high" if (nlrb_open >= 20 or nlrb_rc >= 3) else "medium",
                "claim_side": f"Zero Form 8-K Item 2.05 restructuring filings recorded over 36 months (Atlas Index {turb}/100).",
                "reality_side": (
                    f"Federal NLRB sample ({nlrb_sampled} cases {sample_span}) shows {nlrb_open}{cap_plus} open cases; "
                    f"separately, {nlrb_ulp} ULP (CA) charges and {nlrb_rc} union representation (RC) petitions were filed in the last 12m."
                ),
                "evidence": {
                    "nlrb_open_cases": nlrb_open,
                    "nlrb_sampled_cases": nlrb_sampled,
                    "nlrb_oldest_date": nlrb_oldest,
                    "nlrb_ulp_12m": nlrb_ulp,
                    "nlrb_rc_12m": nlrb_rc,
                    "sec_205_count": 0,
                },
            }
        )

    # 6. Removed from 10-K Executive Officer Roster Without Matching Item 5.02 Departure
    if len(roster_only_removed) >= 1:
        names = [o["name"] for o in roster_only_removed[:3]]
        found.append(
            {
                "id": _cid(cid, "quiet_bench_drain"),
                "company_id": cid,
                "code": "quiet_bench_drain",
                "title": "No Longer Listed as 10-K Executive Officer (No 5.02 on File)",
                "severity": "medium",
                "claim_side": (
                    f"No matching Form 8-K Item 5.02 departure filing on record for {', '.join(names)} "
                    f"(Item 5.02 covers Principal/Named Executive Officers and Directors)."
                ),
                "reality_side": (
                    f"Removed from the {lr.get('prior_fy')} → {lr.get('latest_fy')} Form 10-K Executive Officer table "
                    f"({len(roster_only_removed)} roster change{'s' if len(roster_only_removed) != 1 else ''}; "
                    f"reflects either an unfiled departure or an internal role reclassification)."
                ),
                "evidence": {
                    "roster_removed_no_502": names,
                    "prior_fy": lr.get("prior_fy"),
                    "latest_fy": lr.get("latest_fy"),
                },
            }
        )

    # 7. Shareholder Say-on-Pay Dissent Alongside Second Governance / Strain Signal
    if sop_dissent is not None and sop_dissent >= 15.0 and ((pay_ratio and pay_ratio >= 200) or turb >= 45):
        second_bits = []
        if pay_ratio and pay_ratio >= 200:
            second_bits.append(f"{pay_ratio:,}:1 CEO-to-median worker pay ratio")
        if turb >= 45:
            second_bits.append(f"Atlas Turbulence Index {turb}/100 ({m.get('regime')})")
        found.append(
            {
                "id": _cid(cid, "shareholder_pay_revolt"),
                "company_id": cid,
                "code": "shareholder_pay_revolt",
                "title": "Elevated Say-on-Pay Shareholder Dissent Alongside Pay / Strain",
                "severity": "high" if sop_dissent >= 25.0 else "medium",
                "claim_side": f"Governance context: {'; '.join(second_bits)}.",
                "reality_side": f"Shareholders recorded {sop_dissent:.1f}% dissent on executive compensation in Form 8-K Item 5.07 ({sop_date}).",
                "evidence": {
                    "say_on_pay_dissent_pct": sop_dissent,
                    "ceo_pay_ratio_latest": pay_ratio,
                    "say_on_pay_date": sop_date,
                    "turbulence_index": turb,
                },
            }
        )

    # 8. AI Mention / Hiring Rise Paired With Verified 10-K Headcount Contraction (NEVER on growing/flat headcount!)
    ai_prior = int(ai_t.get("prior") or 0)
    ai_latest = int(ai_t.get("latest") or 0)
    has_ai_surge = (ai_latest > ai_prior and ai_latest >= 2) or (sampled_roles >= 30 and ai_role_pct >= 12.0)
    if has_ai_surge and hc_delta is not None and hc_delta < -1.0:
        ai_signal = (
            f"10-K AI & Automation mentions increased {ai_prior} → {ai_latest} ({hc.get('prior_fy')} to {hc.get('latest_fy')})"
            if ai_latest > ai_prior and ai_latest >= 2
            else f"{ai_role_pct:.1f}% of {sampled_roles} sampled open ATS roles are AI/ML tagged"
        )
        warn_clause = f" and {warn_w:,} 36m WARN workers" if warn_w >= 500 else ""
        found.append(
            {
                "id": _cid(cid, "ai_pivot_vs_headcount"),
                "company_id": cid,
                "code": "ai_pivot_vs_headcount",
                "title": "AI Disclosure / Hiring Rise Alongside 10-K Headcount Contraction",
                "severity": "medium",
                "claim_side": f"{ai_signal}.",
                "reality_side": f"Reported alongside {hc_delta:+.1f}% YoY 10-K global headcount contraction{warn_clause}.",
                "evidence": {
                    "ai_prior": ai_prior,
                    "ai_latest": ai_latest,
                    "sampled_roles": sampled_roles,
                    "ai_role_pct": ai_role_pct,
                    "headcount_delta_pct": hc_delta,
                    "warn_workers_36m": warn_w,
                },
            }
        )

    # Rule 9: DOL H-1B/LCA Hub Shift (HQ-state share dropped >= 10 pp YoY with sufficient volume)
    lca = comp.get("dol_lca") or {}
    prior_lcas = int(lca.get("prior_certified_lcas") or 0)
    latest_lcas = int(lca.get("latest_certified_lcas") or 0)
    hq_shift = lca.get("hq_share_shift_pp")
    if (
        prior_lcas >= 25
        and latest_lcas >= 20
        and hq_shift is not None
        and float(hq_shift) <= -10.0
        and lca.get("hq_share_prior_pct") is not None
        and lca.get("hq_share_latest_pct") is not None
    ):
        top_non_hq = [
            f"{s['state']} {s['share_pct']:.1f}%"
            for s in (lca.get("top_states_latest") or [])
            if s.get("state") != lca.get("hq_state")
        ][:2]
        non_hq_txt = f" (top non-HQ hubs: {', '.join(top_non_hq)})" if top_non_hq else ""
        delta_txt = f"{lca['lca_delta_pct']:+.1f}% YoY" if lca.get("lca_delta_pct") is not None else "YoY"
        found.append(
            {
                "id": f"{cid}_lca_hub_shift",
                "company_id": cid,
                "code": "lca_hub_shift",
                "title": "DOL LCA Hub Shift",
                "severity": "high" if float(hq_shift) <= -18.0 else "medium",
                "claim_side": (
                    f"Headquartered in {comp.get('hq_location', lca.get('hq_state'))}, where "
                    f"{lca['hq_share_prior_pct']:.1f}% of certified H-1B LCAs were placed in {lca.get('prior_quarter')} "
                    f"({prior_lcas:,} filings)."
                ),
                "reality_side": (
                    f"{lca.get('hq_state')} worksite share fell {abs(float(hq_shift)):.1f} pp to "
                    f"{lca['hq_share_latest_pct']:.1f}% in {lca.get('latest_quarter')} "
                    f"({latest_lcas:,} certified LCAs, {delta_txt}){non_hq_txt}."
                ),
                "evidence": {
                    "prior_quarter": lca.get("prior_quarter"),
                    "latest_quarter": lca.get("latest_quarter"),
                    "prior_certified_lcas": prior_lcas,
                    "latest_certified_lcas": latest_lcas,
                    "lca_delta_pct": lca.get("lca_delta_pct"),
                    "hq_state": lca.get("hq_state"),
                    "hq_share_prior_pct": lca.get("hq_share_prior_pct"),
                    "hq_share_latest_pct": lca.get("hq_share_latest_pct"),
                    "hq_share_shift_pp": hq_shift,
                },
            }
        )

    DIVERGENCE_CODES = {"silent_shrink", "quiet_bench_drain", "insider_divergence", "shareholder_pay_revolt"}
    for item in found:
        item.setdefault("signal_class", "divergence" if item["code"] in DIVERGENCE_CODES else "context")

    found.sort(key=lambda x: (0 if x["signal_class"] == "divergence" else 1, 0 if x["severity"] == "high" else 1, x["code"]))
    return found


def run_contradiction_detection() -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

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
            print(f"  → [{comp['ticker']:5s}] {len(items)} divergence{'s' if len(items) != 1 else ''}: {codes}")

    conn.commit()
    conn.close()
    print(f"\n✓ Detected {total} verified cross-signal divergences ({high_cnt} high-severity) across 25 companies.")


if __name__ == "__main__":
    run_contradiction_detection()
