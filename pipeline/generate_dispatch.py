#!/usr/bin/env python3
"""
Org-Health Atlas — Stage 3 Weekly Editorial Dispatch Engine (v2 Pooled-Truth Hardened)

Synthesizes 3 publication-ready, strictly primary-source-grounded editorial formats from
the Atlas dataset, cross-signal contradictions, Bull vs. Bear verdicts, pooled & company-level
DOL OFLC H-1B/LCA metrics, and James's ★ Editor EX Notes:
  1. Substack Long-Form Issue (`substack.md`)
  2. LinkedIn Executive Post (`linkedin.txt`)
  3. X / Twitter Thread (`x_thread.txt`, numbered 1/N..N/N, strictly <= 280 chars per post)

Permanently cached per (roster_slug, input_hash) in `data/cache_dispatches/`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ingest_warn import rebuild_atlas_json
from roster_config import resolve_roster

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "pipeline" / "schema.sql"
CACHE_DISPATCHES = ROOT / "data" / "cache_dispatches"

DISPATCH_PROMPT_VERSION = "dispatch_v2_pooled_truth"
MODEL_ALIAS = "sonnet"

FORBIDDEN_DISPATCH_RE = re.compile(
    r"\b(?:glassdoor|blind\s+app|levels\.fyi|p/e\s+ratio|stock\s+price|market\s+cap|share\s+price|eps|ebitda|"
    r"below\s+sec\s+materiality|unannounced\s+warn|quiet\s+shrink|cut[- ]and[- ]reload|"
    r"only\s+primary[- ]source\s+trace|unexplained|rising\s+labor\s+friction|"
    r"reading\s+only\s+sec\s+filings\s+would\s+not\s+see|"
    r"filed\s+in\s+fy202[56])\b",
    flags=re.I,
)

FAKE_EDITOR_CLAIM_RE = re.compile(
    r"\b(?:my\s+editor\s+notes?|editor\s+overrides?\s+(?:flag|call|classify|show|confirm)|"
    r"editor[- ](?:approved|verified|locked)|our\s+editor\s+(?:signed|approved|verified|rated|classified)|"
    r"editor\s+signed\s+off|human\s+editor\s+(?:approved|signed|verified)|"
    r"james'?s\s+(?:notes?|overrides?))\b",
    flags=re.I,
)

BASELINE_MOVER_CLAIM_RE = re.compile(
    r"\b(?:this\s+week'?s\s+biggest\s+movers?|jumped\s+\d+\s+points\s+this\s+week|"
    r"week[- ]over[- ]week\s+(?:surge|jump|spike|movers?\s+show))\b",
    flags=re.I,
)

DISPATCH_SYSTEM_PROMPT = """You are the Chief Editorial Director of *The Org-Health Atlas* (Financial Times / McKinsey Partner executive-briefing caliber), writing for CHROs, Chief People Officers, institutional investors, and corporate boards.

Generate ONE weekly multi-channel editorial dispatch strictly from the verified primary-source facts inside the input JSON packet.

NON-NEGOTIABLE GROUNDING & ACCURACY RULES (AUDITED LINE-BY-LINE):
1. ZERO FABRICATION & EXACT BINDING: Cite ONLY numbers, company names, dates, percentages, dollar figures, and watchpoints present in the input packet. Keep every company's exact watchpoint faithful to `key_watch_metric` (never invent extra filing types for a company's watchpoint!).
2. ROSTER-WIDE H-1B TRUTH (`dol_lca_roster_summary`):
   - Check `dol_lca_roster_summary` BEFORE framing the H-1B section!
   - Across the full roster, pooled primary-worksite HQ share ROSE (`pooled_hq_share_prior_pct` -> `pooled_hq_share_latest_pct`), and MORE companies concentrated toward HQ (`hq_share_up_count`) than moved away (`hq_share_down_count`), led by Big Tech filers!
   - NEVER claim globally that "H-1B work is moving away from headquarters"! Frame it accurately: **"Mixed, net toward HQ: overall certified H-1B volume fell and pooled HQ share rose, while a smaller set of Consumer/EV names (Nike, Lucid, Walmart) diversified away from HQ."**
   - Always describe DOL OFLC datasets accurately: **"certified H-1B LCAs with decision dates in FY2025 Q1 (Oct–Dec 2024) vs. FY2026 Q1 (Oct–Dec 2025)"** (NEVER say "filed in FY2025 Q1"!) and **"primary listed worksite"** (multi-worksite applications cannot prove employee relocation).
   - If two non-HQ states are tied in `top_non_hq_states` (e.g., equal `share_pct`), cite BOTH tied states!
   - NEVER lead with tiny-N companies (< 20 certified LCAs).
3. HONEST PROVENANCE & SCOPE:
   - If `human_editor_notes` is empty, state clearly that 0 human editor notes are saved and every taxonomy/verdict is an **Atlas AI Draft** (never claim "editor-approved" or "my editor notes").
   - If `weekly_diff.is_baseline` is true, state this is the **T0 baseline edition** (no week-over-week movers yet).
   - For Meta's WARN vs. Item 2.05 gap, scope strictly to **"Item 2.05 8-Ks"** (NEVER claim "an investor reading only SEC filings would not see this").
   - For NLRB counts (e.g., Starbucks `30 open`), always preserve the capped-sample caveat (`30 open in a 30-case sample`).
4. RELEVANT CITATIONS ONLY:
   - In `## Primary Sources`, cite ONLY exact URLs from `verified_sources` that directly support the companies and datasets discussed in this issue (zero unrelated URLs!).
5. SHARP EXECUTIVE FORMATS:
   - `substack_markdown`: Clean Markdown (700–1,050 words) with:
     * `## Executive Signal`
     * `## Three Primary-Source Divergences Worth Watching`
     * `## The H-1B Worksite Map (DOL OFLC Decision Dates: FY2025 Q1 → FY2026 Q1)` (lead with the pooled roster-wide trend + clean Markdown table!)
     * `## Bull vs. Bear Desk Split`
     * `## Primary Sources` (markdown links strictly from `verified_sources`)
   - `linkedin_text`: Crisp executive LinkedIn post (1,050–1,600 chars), scannable bullets, grounded CHRO/Board question, max 3 clean hashtags.
   - `x_thread`: JSON array of 5 to 6 numbered posts (`"1/6 ..."`, `"2/6 ..."` ... `"6/6 ..."`), EVERY post strictly `<= 270` characters!

Return ONLY a valid JSON object (no markdown fences, no commentary):
{
  "headline": "Sharp FT-style issue headline matching the real roster-wide data (<= 110 chars)",
  "subhead": "One crisp explanatory deck line (<= 180 chars)",
  "substack_markdown": "Full Markdown issue body",
  "linkedin_text": "Plain text LinkedIn post",
  "x_thread": ["1/6 ...", "2/6 ...", "3/6 ...", "4/6 ...", "5/6 ...", "6/6 ..."]
}"""


def build_dispatch_packet(atlas: dict, roster_slug: str) -> tuple[dict, str]:
    summary = atlas.get("summary") or {}
    companies: list[dict] = atlas.get("companies") or []
    by_ticker = {c["ticker"]: c for c in companies}
    gen_date = str(atlas.get("generated_at") or "")[:10]

    # Human ★ Editor notes
    editor_notes = []
    for c in companies:
        n = c.get("editorial_note")
        if n and (n.get("taxonomy") or n.get("headline") or n.get("note_body")):
            editor_notes.append(
                {
                    "ticker": c["ticker"],
                    "name": c["name"],
                    "taxonomy": n.get("taxonomy"),
                    "conviction": n.get("conviction"),
                    "headline": n.get("headline"),
                    "note_body": (n.get("note_body") or "")[:400],
                }
            )

    # Top high-severity contradictions
    all_contras = []
    for c in companies:
        for ct in c.get("contradictions") or []:
            all_contras.append(
                {
                    "ticker": c["ticker"],
                    "name": c["name"],
                    "turbulence_index": (c.get("metrics") or {}).get("turbulence_index"),
                    "code": ct["code"],
                    "title": ct["title"],
                    "severity": ct["severity"],
                    "claim_side": ct["claim_side"],
                    "reality_side": ct["reality_side"],
                }
            )
    all_contras.sort(key=lambda x: (0 if x["severity"] == "high" else 1, -(x["turbulence_index"] or 0), x["ticker"], x["code"]))

    # Top 5 companies by Turbulence Index with exact Bull/Bear & watchpoints
    top_debates = []
    for c in companies[:5]:
        deb = c.get("analyst_debate") or {}
        m = c.get("metrics") or {}
        nlrb = c.get("nlrb_labor") or {}
        top_debates.append(
            {
                "ticker": c["ticker"],
                "name": c["name"],
                "turbulence_index": m.get("turbulence_index"),
                "warn_workers_36m": m.get("warn_workers_36m"),
                "restructuring_12m": m.get("restructuring_12m"),
                "departures_12m": m.get("departures_12m"),
                "nlrb_open_and_sample": (
                    f"{nlrb.get('open_cases_count')} open in {nlrb.get('matched_cases_sampled')}-case sample"
                    if nlrb and nlrb.get("matched_cases_sampled")
                    else None
                ),
                "ai_draft_taxonomy": deb.get("suggested_taxonomy"),
                "bull_thesis": deb.get("bull_thesis"),
                "bear_thesis": deb.get("bear_thesis"),
                "key_watch_metric": deb.get("key_watch_metric"),
            }
        )

    # Pooled roster-wide DOL H-1B/LCA summary (eliminates selection-bias reversal!)
    comp_us_hq = 0
    hq_up = 0
    hq_down = 0
    hq_flat = 0
    pooled_prior_lcas = 0
    pooled_latest_lcas = 0
    pooled_hq_prior_num = 0.0
    pooled_hq_prior_den = 0
    pooled_hq_latest_num = 0.0
    pooled_hq_latest_den = 0

    lca_entries = []
    for c in companies:
        lca = c.get("dol_lca")
        if not lca:
            continue
        p_cnt = int(lca.get("prior_certified_lcas") or 0)
        l_cnt = int(lca.get("latest_certified_lcas") or 0)
        pooled_prior_lcas += p_cnt
        pooled_latest_lcas += l_cnt

        hp = lca.get("hq_share_prior_pct")
        hl = lca.get("hq_share_latest_pct")
        hs = lca.get("hq_share_shift_pp")
        if hp is not None and hl is not None and hs is not None and p_cnt > 0 and l_cnt > 0:
            comp_us_hq += 1
            if float(hs) > 0:
                hq_up += 1
            elif float(hs) < 0:
                hq_down += 1
            else:
                hq_flat += 1
            pooled_hq_prior_num += (float(hp) / 100.0) * p_cnt
            pooled_hq_prior_den += p_cnt
            pooled_hq_latest_num += (float(hl) / 100.0) * l_cnt
            pooled_hq_latest_den += l_cnt

        # Only include volume-qualified (>= 20 latest certified LCAs) rows in dispatch highlights
        if p_cnt >= 25 and l_cnt >= 20 and hs is not None:
            non_hq = [
                {"state": s["state"], "share_pct": s["share_pct"]}
                for s in (lca.get("top_states_latest") or [])
                if s.get("state") != lca.get("hq_state")
            ][:3]
            lca_entries.append(
                {
                    "ticker": c["ticker"],
                    "name": c["name"],
                    "prior_quarter": lca.get("prior_quarter"),
                    "latest_quarter": lca.get("latest_quarter"),
                    "prior_date_range": lca.get("prior_date_range"),
                    "latest_date_range": lca.get("latest_date_range"),
                    "prior_certified_lcas": p_cnt,
                    "latest_certified_lcas": l_cnt,
                    "lca_delta_pct": lca.get("lca_delta_pct"),
                    "median_wage_latest_usd": lca.get("median_wage_latest_usd"),
                    "hq_state": lca.get("hq_state"),
                    "hq_share_prior_pct": hp,
                    "hq_share_latest_pct": hl,
                    "hq_share_shift_pp": hs,
                    "top_non_hq_states": non_hq,
                }
            )

    pooled_hp_pct = round((pooled_hq_prior_num / pooled_hq_prior_den) * 100.0, 1) if pooled_hq_prior_den else None
    pooled_hl_pct = round((pooled_hq_latest_num / pooled_hq_latest_den) * 100.0, 1) if pooled_hq_latest_den else None
    pooled_shift_pp = (
        round(((pooled_hq_latest_num / pooled_hq_latest_den) - (pooled_hq_prior_num / pooled_hq_prior_den)) * 100.0, 1)
        if (pooled_hq_prior_den and pooled_hq_latest_den)
        else None
    )
    pooled_vol_delta = (
        round(((pooled_latest_lcas - pooled_prior_lcas) / pooled_prior_lcas) * 100.0, 1)
        if pooled_prior_lcas
        else None
    )

    comparable_vol_delta = (
        round(((pooled_hq_latest_den - pooled_hq_prior_den) / pooled_hq_prior_den) * 100.0, 1)
        if pooled_hq_prior_den
        else None
    )

    # Balanced highlights: top 4 HQ concentrators + top 4 HQ diversifiers (all >= 20 latest LCAs)
    concentrators = sorted([x for x in lca_entries if float(x["hq_share_shift_pp"]) > 0], key=lambda x: -float(x["hq_share_shift_pp"]))[:4]
    diversifiers = sorted([x for x in lca_entries if float(x["hq_share_shift_pp"]) < 0], key=lambda x: float(x["hq_share_shift_pp"]))[:4]
    lca_highlights = concentrators + diversifiers

    dol_roster_summary = {
        "prior_quarter": "FY2025 Q1 (decision dates 2024-10-01..2024-12-31)",
        "latest_quarter": "FY2026 Q1 (decision dates 2025-10-01..2025-12-31)",
        "basis": "Certified H-1B LCAs by DOL decision date and primary listed worksite state",
        "all_25_certified_prior": pooled_prior_lcas,
        "all_25_certified_latest": pooled_latest_lcas,
        "all_25_volume_delta_pct": pooled_vol_delta,
        "comparable_us_hq_companies": comp_us_hq,
        "comparable_us_hq_certified_prior": pooled_hq_prior_den,
        "comparable_us_hq_certified_latest": pooled_hq_latest_den,
        "comparable_us_hq_volume_delta_pct": comparable_vol_delta,
        "hq_share_up_count": hq_up,
        "hq_share_down_count": hq_down,
        "hq_share_flat_count": hq_flat,
        "pooled_hq_share_prior_pct": pooled_hp_pct,
        "pooled_hq_share_latest_pct": pooled_hl_pct,
        "pooled_hq_share_shift_pp": pooled_shift_pp,
    }

    # Relevant primary-source URLs ONLY for companies featured in contradictions/debates/LCA + DOL workbooks
    featured_tickers: list[str] = []
    for item in [*all_contras[:8], *top_debates[:4]]:
        if item["ticker"] not in featured_tickers:
            featured_tickers.append(item["ticker"])

    verified_sources: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    def _add_src(label: str, url: str | None) -> None:
        if url and url.startswith("https://") and url not in seen_urls:
            seen_urls.add(url)
            verified_sources.append({"label": label, "url": url})

    # Put both official DOL OFLC workbooks FIRST so [:12] never clips FY2025 Q1!
    for c in companies:
        lca = c.get("dol_lca") or {}
        if lca.get("latest_source_url"):
            _add_src(f"DOL OFLC {lca.get('latest_quarter')} LCA Disclosure Data (.xlsx)", lca["latest_source_url"])
            _add_src(f"DOL OFLC {lca.get('prior_quarter')} LCA Disclosure Data (.xlsx)", lca.get("prior_source_url"))
            break

    for tkr in featured_tickers[:6]:
        c = by_ticker.get(tkr)
        if not c:
            continue
        pg = c.get("proxy_governance") or {}
        hc = c.get("human_capital_diff") or {}
        if pg.get("say_on_pay_dissent_pct") and float(pg["say_on_pay_dissent_pct"]) >= 15.0 and pg.get("say_on_pay_url"):
            _add_src(f"{tkr} Form 8-K Item 5.07 ({pg.get('say_on_pay_date', '')}): Say-on-Pay Vote", pg["say_on_pay_url"])
        if any(x["code"] == "rhetoric_retreat" for x in (c.get("contradictions") or [])) and hc.get("latest_url"):
            _add_src(f"{tkr} {hc.get('latest_fy', 'Latest')} Form 10-K Human Capital", hc["latest_url"])
        for ev in c.get("events") or []:
            if ev.get("source_type") == "sec_8k" and ev.get("skeptic_status") in ("verified_turbulence", "verified_transition"):
                _add_src(f"{tkr} ({ev['occurred_at']}): {ev['title'][:68]}", ev.get("primary_source_url"))
                break
        if any(x["code"] == "silent_shrink" for x in (c.get("contradictions") or [])):
            for ev in c.get("events") or []:
                if ev.get("signal_category") == "layoff_warn" and "edd.ca.gov" in str(ev.get("primary_source_url") or ""):
                    _add_src(f"{tkr} California EDD WARN Filing ({ev['occurred_at']})", ev.get("primary_source_url"))
                    break

    packet = {
        "prompt_version": DISPATCH_PROMPT_VERSION,
        "roster_slug": roster_slug,
        "roster_title": (atlas.get("roster") or {}).get("title", "The Org-Health Atlas"),
        "snapshot_date": gen_date,
        "summary": {
            "companies_tracked": summary.get("companies_tracked"),
            "verified_signals": summary.get("verified_signals"),
            "warn_workers_affected": summary.get("warn_workers_affected"),
            "warn_events_matched": summary.get("warn_events_matched"),
            "contradictions_detected": summary.get("contradictions_detected"),
            "high_contradictions_detected": summary.get("high_contradictions_detected"),
            "leadership_pages_live": summary.get("leadership_pages_live"),
            "dol_lca_certified_latest": summary.get("dol_lca_certified_latest"),
            "editorial_notes_saved": len(editor_notes),
            "taxonomy_counts": summary.get("taxonomy_counts"),
        },
        "weekly_diff": atlas.get("weekly_diff") or {"is_baseline": True, "summary_line": "Initial baseline snapshot locked."},
        "human_editor_notes": editor_notes,
        "top_contradictions": all_contras[:10],
        "top_ai_draft_debates": top_debates,
        "dol_lca_roster_summary": dol_roster_summary,
        "dol_lca_highlights": lca_highlights,
        "verified_sources": verified_sources[:12],
    }
    canonical = json.dumps(packet, sort_keys=True, ensure_ascii=False)
    ihash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return packet, ihash


def _extract_packet_numbers(packet: dict) -> set[float]:
    nums: set[float] = {1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 10.0, 12.0, 25.0, 36.0, 90.0, 100.0}
    sanitized = dict(packet)
    sanitized.pop("verified_sources", None)
    raw = json.dumps(sanitized, ensure_ascii=False)
    for tok in re.findall(r"(?<![A-Za-z0-9/])\d[\d,]*(?:\.\d+)?", raw):
        try:
            v = float(tok.replace(",", ""))
        except ValueError:
            continue
        nums.add(v)
        nums.add(round(v, 1))
        nums.add(round(v))
        if v >= 1_000_000:
            nums.add(round(v / 1e6, 1))
            nums.add(round(v / 1e6))
            nums.add(round(v / 1e9, 2))
        elif v >= 1_000:
            nums.add(round(v / 1e3, 1))
            nums.add(round(v / 1e3))
    return nums


def validate_dispatch_entry(raw: dict, packet: dict, input_hash: str) -> dict:
    headline = str(raw.get("headline") or "").strip()[:140]
    subhead = str(raw.get("subhead") or "").strip()[:220]
    substack = str(raw.get("substack_markdown") or "").strip()
    linkedin = str(raw.get("linkedin_text") or "").strip()
    x_raw = raw.get("x_thread") or []
    if not isinstance(x_raw, list):
        raise ValueError("x_thread must be a list of strings")
    x_thread = [str(p).strip() for p in x_raw if str(p).strip()]

    if not headline or not subhead or len(substack) < 400 or len(linkedin) < 300:
        raise ValueError("Dispatch output missing required editorial sections")
    if not (4 <= len(x_thread) <= 8):
        raise ValueError(f"Expected 4-8 X thread posts, got {len(x_thread)}")
    n_posts = len(x_thread)
    for idx, post in enumerate(x_thread, start=1):
        if len(post) > 280:
            raise ValueError(f"X thread post #{idx} exceeds 280 chars ({len(post)} chars)")
        if not re.match(rf"^{idx}/{n_posts}\b", post):
            raise ValueError(f"X thread post #{idx} must start with '{idx}/{n_posts}'")

    combined = "\n".join([headline, subhead, substack, linkedin, *x_thread])
    m_forb = FORBIDDEN_DISPATCH_RE.search(combined)
    if m_forb:
        raise ValueError(f"Forbidden ungrounded claim '{m_forb.group(0)}' in dispatch")

    # Enforce directional truth on roster-wide DOL H-1B headline/subhead
    lca_sum = packet.get("dol_lca_roster_summary") or {}
    if (lca_sum.get("pooled_hq_share_shift_pp") or 0) > 0:
        if re.search(r"\bh-1b\s+work\s+is\s+moving\s+away\s+from\s+headquarters\b", f"{headline}\n{subhead}\n{substack}", flags=re.I):
            raise ValueError("Dispatch falsely claims H-1B work is moving away from HQ globally when pooled HQ share rose")

    if not packet.get("human_editor_notes"):
        m_fake = FAKE_EDITOR_CLAIM_RE.search(combined)
        if m_fake:
            raise ValueError(f"Dispatch claimed human editor notes/approval when 0 are saved: '{m_fake.group(0)}'")

    if (packet.get("weekly_diff") or {}).get("is_baseline"):
        m_base = BASELINE_MOVER_CLAIM_RE.search(combined)
        if m_base:
            raise ValueError(f"Baseline dispatch falsely claimed week-over-week movers: '{m_base.group(0)}'")

    # Verify every external URL cited in substack_markdown belongs to packet["verified_sources"]
    allowed_urls = {s["url"] for s in (packet.get("verified_sources") or []) if s.get("url")}
    for found_url in re.findall(r"https?://[^\s)\]>\"']+", combined):
        cleaned_u = found_url.rstrip(".,;:")
        if cleaned_u not in allowed_urls:
            raise ValueError(f"Unverified or out-of-packet URL cited in dispatch: {cleaned_u}")

    # Verify ISO dates cited in prose are valid calendar dates (reject impossible dates like 2026-02-31)
    for iso_d in re.findall(r"\b(20\d{2}-\d{2}-\d{2})\b", combined):
        try:
            datetime.strptime(iso_d, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError(f"Impossible calendar date '{iso_d}' in dispatch") from exc

    # Company-bound spot checks:
    # 1. Verify any "<N>% ... dissent" in a sentence naming a company matches that company's recorded dissent
    dissent_by_name: dict[str, float] = {}
    for ct in packet.get("top_contradictions") or []:
        if ct.get("code") == "shareholder_pay_revolt":
            m_d = re.search(r"(\d+(?:\.\d+)?)%\s+(?:shareholder\s+)?dissent", ct.get("reality_side", ""), flags=re.I)
            if m_d:
                dissent_by_name[ct["name"].lower()] = float(m_d.group(1))
    # 2. Verify HQ-share direction on negative-shift DOL highlights (reject claiming a rise when actual shift < 0)
    hq_shift_by_name = {
        h["name"].lower(): float(h["hq_share_shift_pp"])
        for h in (packet.get("dol_lca_highlights") or [])
        if h.get("hq_share_shift_pp") is not None
    }
    for sent in re.split(r"(?<=[.!?])\s+|\n+", combined):
        s_low = sent.lower()
        for cname, expected_dissent in dissent_by_name.items():
            if cname in s_low and "dissent" in s_low:
                for m_pct in re.finditer(r"(\d+(?:\.\d+)?)%(?:\s+say[- ]on[- ]pay)?\s+dissent|dissent\s+(?:reached|of|at|was)\s+(\d+(?:\.\d+)?)%", s_low):
                    found_d = float(m_pct.group(1) or m_pct.group(2))
                    if abs(found_d - expected_dissent) > 0.15:
                        raise ValueError(
                            f"Company-bound dissent mismatch for '{cname}': found {found_d}%, expected {expected_dissent}%"
                        )
        for cname, expected_shift in hq_shift_by_name.items():
            # Scope direction check strictly to the company's own subject clause (not contrast sentences like "pooled HQ share rose, while Nike fell")
            if expected_shift < 0 and re.search(
                rf"\b{re.escape(cname)}(?:'s)?\b[^.;,]{{0,35}}\b(?:hq|or|ca|ar|wa|mi|mn|ga|tx)\s+share\s+(?:rose|increased|grew|climbed|gained)\b",
                s_low,
            ):
                raise ValueError(f"Direction reversal for '{cname}': claimed HQ share rose when shift is {expected_shift:+.1f} pp")
            if expected_shift > 0 and re.search(
                rf"\b{re.escape(cname)}(?:'s)?\b[^.;,]{{0,35}}\b(?:hq|or|ca|ar|wa|mi|mn|ga|tx)\s+share\s+(?:fell|dropped|declined|shrank)\b",
                s_low,
            ):
                raise ValueError(f"Direction reversal for '{cname}': claimed HQ share fell when shift is {expected_shift:+.1f} pp")

    # Strip verified URLs & standard form tokens before tight numeric grounding check
    cleaned = re.sub(r"https?://\S+", " ", combined)
    cleaned = re.sub(
        r"\b(?:10b5-1|5\.02|2\.05|2\.06|5\.07|8-K|10-K|10-Q|14A|H-1B|Form\s+4|FY\d{2,4}|Q[1-4]|20\d{2}-\d{2}-\d{2}|per\s+1,000\s+words|\d+/\d+)\b",
        " ",
        cleaned,
        flags=re.I,
    )
    allowed = _extract_packet_numbers(packet)
    for m in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*(billion|million|thousand|B|M|K|%|pp)?\b", cleaned):
        raw_num, unit = m.group(1), (m.group(2) or "").lower()
        try:
            val = float(raw_num.replace(",", ""))
        except ValueError:
            continue
        # Only skip small un-unit'd integers <= 31 (e.g. day of month or list numbers) and years;
        # ALWAYS check percentages, pp shifts, decimals, and numbers > 31!
        if not unit and "." not in raw_num and (val <= 31 or 1990 <= val <= 2035):
            continue
        candidates = [val]
        if unit in ("m", "million"):
            candidates.append(val * 1e6)
        elif unit in ("b", "billion"):
            candidates.append(val * 1e9)
        elif unit in ("k", "thousand"):
            candidates.append(val * 1e3)
        if not any(any(abs(c - a) <= max(0.15, abs(a) * 0.006) for a in allowed) for c in candidates):
            raise ValueError(f"Ungrounded number '{m.group(0).strip()}' in weekly dispatch")

    return {
        "dispatch_date": packet.get("snapshot_date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "roster_slug": packet["roster_slug"],
        "input_hash": input_hash,
        "headline": headline,
        "subhead": subhead,
        "substack_markdown": substack,
        "linkedin_text": linkedin,
        "x_thread": x_thread,
        "sources": packet.get("verified_sources") or [],
        "model_id": f"claude-{MODEL_ALIAS}-{DISPATCH_PROMPT_VERSION}",
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def _cache_file(roster_slug: str, input_hash: str) -> Path:
    CACHE_DISPATCHES.mkdir(parents=True, exist_ok=True)
    return CACHE_DISPATCHES / f"{roster_slug}_{input_hash}.json"


def generate_dispatch_from_packet(packet: dict, input_hash: str) -> dict:
    cf = _cache_file(packet["roster_slug"], input_hash)
    if cf.exists() and cf.stat().st_size > 200:
        try:
            cached = json.loads(cf.read_text(encoding="utf-8"))
            if cached.get("input_hash") == input_hash:
                return validate_dispatch_entry(cached, packet, input_hash)
        except Exception:
            pass

    prompt = (
        f"{DISPATCH_SYSTEM_PROMPT}\n\n"
        f"Verified Atlas Dispatch Input Packet:\n"
        f"{json.dumps(packet, ensure_ascii=False)}"
    )
    last_err: Exception | None = None
    for _attempt in range(3):
        res = subprocess.run(
            ["claude", "-p", "--model", MODEL_ALIAS, "--tools", ""],
            input=prompt + (f"\n\nPrevious attempt failed validation: {last_err}. Fix strictly and return valid JSON." if last_err else ""),
            capture_output=True,
            text=True,
            timeout=180,
        )
        if res.returncode != 0:
            last_err = RuntimeError(f"claude dispatch failed (code {res.returncode}): {res.stderr[:250]}")
            continue
        raw_out = res.stdout.strip()
        m = re.search(r"\{.*\}", raw_out, flags=re.S)
        if not m:
            last_err = RuntimeError(f"Could not parse JSON object from dispatch output: {raw_out[:200]}")
            continue
        try:
            parsed = json.loads(m.group(0))
            clean = validate_dispatch_entry(parsed, packet, input_hash)
            cf.write_text(json.dumps(clean, indent=2), encoding="utf-8")
            return clean
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"Dispatch generation failed after retries: {last_err}")


def run_dispatch_generation(roster_arg: str | None = None, allow_external_dispatch: bool = False) -> dict:
    ctx = resolve_roster(roster_arg)
    if not ctx.is_flagship and not allow_external_dispatch:
        raise PermissionError(
            f"Refusing to send private client roster '{ctx.slug}' (and any editorial notes) to external LLM "
            f"without explicit --allow-external-dispatch opt-in."
        )
    atlas = json.loads(ctx.atlas_json_path.read_text(encoding="utf-8"))
    packet, ihash = build_dispatch_packet(atlas, ctx.slug)
    dispatch = generate_dispatch_from_packet(packet, ihash)

    conn = sqlite3.connect(ctx.db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.execute(
        """
        INSERT INTO editorial_dispatches (
            dispatch_date, roster_slug, input_hash, headline, subhead,
            substack_markdown, linkedin_text, x_thread_json, sources_json, model_id, generated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(dispatch_date) DO UPDATE SET
            roster_slug=excluded.roster_slug,
            input_hash=excluded.input_hash,
            headline=excluded.headline,
            subhead=excluded.subhead,
            substack_markdown=excluded.substack_markdown,
            linkedin_text=excluded.linkedin_text,
            x_thread_json=excluded.x_thread_json,
            sources_json=excluded.sources_json,
            model_id=excluded.model_id,
            generated_at=excluded.generated_at
        """,
        (
            dispatch["dispatch_date"],
            dispatch["roster_slug"],
            dispatch["input_hash"],
            dispatch["headline"],
            dispatch["subhead"],
            dispatch["substack_markdown"],
            dispatch["linkedin_text"],
            json.dumps(dispatch["x_thread"]),
            json.dumps(dispatch["sources"]),
            dispatch["model_id"],
            dispatch["generated_at"],
        ),
    )
    conn.commit()

    out_dir = ctx.dispatches_dir / dispatch["dispatch_date"]
    out_dir.mkdir(parents=True, exist_ok=True)
    body_md = dispatch["substack_markdown"].lstrip()
    if body_md.startswith("# "):
        substack_full = body_md + "\n"
    else:
        substack_full = f"# {dispatch['headline']}\n\n*{dispatch['subhead']}*\n\n{body_md}\n"
    (out_dir / "substack.md").write_text(substack_full, encoding="utf-8")
    (out_dir / "linkedin.txt").write_text(dispatch["linkedin_text"] + "\n", encoding="utf-8")
    (out_dir / "x_thread.txt").write_text("\n\n---\n\n".join(dispatch["x_thread"]) + "\n", encoding="utf-8")
    tmp_json = out_dir / f".dispatch.{os.getpid()}.json.tmp"
    tmp_json.write_text(json.dumps(dispatch, indent=2), encoding="utf-8")
    os.replace(tmp_json, out_dir / "dispatch.json")

    rebuild_atlas_json(
        conn,
        out_path=ctx.atlas_json_path,
        notes_path=ctx.notes_path,
        roster_meta={
            "slug": ctx.slug,
            "title": ctx.title,
            "subtitle": ctx.subtitle,
            "client_label": ctx.client_label,
            "is_flagship": ctx.is_flagship,
        },
        snapshots_dir=ctx.snapshots_dir,
    )
    conn.close()

    print(f"✓ Generated grounded Weekly Dispatch ({dispatch['dispatch_date']} · hash {ihash}):")
    print(f"  Headline : {dispatch['headline']}")
    print(f"  Substack : {out_dir / 'substack.md'} ({len(substack_full):,} chars)")
    print(f"  LinkedIn : {out_dir / 'linkedin.txt'} ({len(dispatch['linkedin_text']):,} chars)")
    print(f"  X Thread : {out_dir / 'x_thread.txt'} ({len(dispatch['x_thread'])} posts, max {max(len(p) for p in dispatch['x_thread'])} chars)")
    return dispatch


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate Weekly Editorial Dispatch (Substack, LinkedIn, X).")
    parser.add_argument("--roster", default=None, help="Optional client roster JSON path")
    parser.add_argument(
        "--allow-external-dispatch",
        action="store_true",
        help="Explicit opt-in required to send private client roster data/notes to external Claude CLI",
    )
    args = parser.parse_args()
    run_dispatch_generation(roster_arg=args.roster, allow_external_dispatch=args.allow_external_dispatch)
