#!/usr/bin/env python3
"""
Org-Health Atlas — Stage 3 Weekly Editorial Dispatch Engine

Synthesizes 3 publication-ready, strictly primary-source-grounded editorial formats from
the Atlas dataset, cross-signal contradictions, Bull vs. Bear verdicts, DOL H-1B/LCA shifts,
and James's ★ Editor EX Notes:
  1. Substack Long-Form Issue (`substack.md`)
  2. LinkedIn Executive Post (`linkedin.txt`)
  3. X / Twitter Thread (`x_thread.txt`, strictly <= 280 chars per post)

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

DISPATCH_PROMPT_VERSION = "dispatch_v1_grounded"
MODEL_ALIAS = "sonnet"

FORBIDDEN_DISPATCH_RE = re.compile(
    r"\b(?:glassdoor|blind\s+app|levels\.fyi|p/e\s+ratio|stock\s+price|market\s+cap|share\s+price|eps|ebitda|"
    r"below\s+sec\s+materiality|unannounced\s+warn|quiet\s+shrink|cut[- ]and[- ]reload|"
    r"only\s+primary[- ]source\s+trace|unexplained|rising\s+labor\s+friction)\b",
    flags=re.I,
)

FAKE_EDITOR_CLAIM_RE = re.compile(
    r"\b(?:my\s+editor\s+notes?|editor\s+overrides?\s+(?:flag|call|classify|show)|james'?s\s+notes?)\b",
    flags=re.I,
)

DISPATCH_SYSTEM_PROMPT = """You are the Chief Editorial Director of *The Org-Health Atlas* (Gallup / McKinsey / Financial Times executive-briefing caliber), writing for CHROs, Chief People Officers, institutional investors, and corporate boards.

Generate ONE weekly multi-channel editorial dispatch strictly from the verified primary-source facts inside the input JSON packet.

NON-NEGOTIABLE GROUNDING & EDITORIAL RULES:
1. ZERO FABRICATION: Cite ONLY numbers, company names, dates, percentages, dollar figures, and filing types present in the input packet. NEVER cite Glassdoor, Blind, stock prices, revenue, or unstated causes.
2. HONEST PROVENANCE:
   - Distinguish `human_editor_notes` (human EX overrides) from `ai_draft_verdicts` (cached AI synthesis).
   - If `human_editor_notes` is empty, NEVER claim "my editor notes" or "editor overrides" exist; attribute taxonomy tags accurately as "Atlas AI Draft" or "Atlas signals".
   - If `weekly_diff.is_baseline` is true, describe this edition as the baseline longitudinal benchmark (do NOT invent week-over-week movers that do not exist!).
3. EXACT UNITS & DATES:
   - WARN numbers are AFFECTED WORKERS across NOTICE CLUSTERS (never call workers "WARN notices").
   - DOL OFLC H-1B/LCA figures compare `FY2025 Q1` (Oct–Dec 2024) vs `FY2026 Q1` (Oct–Dec 2025) certified H-1B filings and worksite HQ-state share shifts (percentage points, `pp`).
   - Respect scheduled/pending future effective dates (e.g., Adobe's Dec 1, 2026 CEO handover is scheduled/pending, NOT completed).
   - Never claim an absence globally ("only primary-source trace", "unexplained").
4. SHARP EXECUTIVE VOICE (zero hype, zero filler, zero sycophancy):
   - `substack_markdown`: Clean Markdown issue (750–1,100 words) with:
     * `## Executive Signal` (3-sentence synthesis)
     * `## Three Primary-Source Divergences Worth Watching` (3 specific companies with exact SEC/WARN/DOL figures)
     * `## The H-1B Hub-Shift Map (DOL OFLC FY2025 Q1 → FY2026 Q1)` (real volume & HQ-share movements)
     * `## Bull vs. Bear Desk Split` (2 sharp contrasts with concrete 90-day watchpoints)
     * `## Primary Sources` (bulleted markdown links using exact URLs from `verified_sources`)
   - `linkedin_text`: Crisp executive LinkedIn post (1,050–1,650 chars), scannable short paragraphs, 4–5 concrete data bullets, grounded discussion question for People/EX leaders at the end. No hashtag spam (max 3 clean tags).
   - `x_thread`: JSON array of 5 to 7 numbered posts (`"1/6 ..."`, `"2/6 ..."`), EVERY SINGLE POST strictly `<= 270` characters so it fits X's 280-char limit with margin!

Return ONLY a valid JSON object (no markdown fences, no commentary):
{
  "headline": "Sharp FT-style issue headline (<= 110 chars)",
  "subhead": "One crisp explanatory deck line (<= 180 chars)",
  "substack_markdown": "Full Markdown issue body",
  "linkedin_text": "Plain text LinkedIn post",
  "x_thread": ["1/6 ...", "2/6 ...", "3/6 ...", "4/6 ...", "5/6 ...", "6/6 ..."]
}"""


def build_dispatch_packet(atlas: dict, roster_slug: str) -> tuple[dict, str]:
    summary = atlas.get("summary") or {}
    companies: list[dict] = atlas.get("companies") or []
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

    # Top high-severity contradictions (prioritize diversity across codes)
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
    all_contras.sort(key=lambda x: (0 if x["severity"] == "high" else 1, -(x["turbulence_index"] or 0)))

    # Top 6 companies by Turbulence Index with Bull/Bear & watchpoints
    top_debates = []
    for c in companies[:6]:
        deb = c.get("analyst_debate") or {}
        m = c.get("metrics") or {}
        top_debates.append(
            {
                "ticker": c["ticker"],
                "name": c["name"],
                "turbulence_index": m.get("turbulence_index"),
                "warn_workers_36m": m.get("warn_workers_36m"),
                "restructuring_12m": m.get("restructuring_12m"),
                "departures_12m": m.get("departures_12m"),
                "ai_draft_taxonomy": deb.get("suggested_taxonomy"),
                "bull_thesis": deb.get("bull_thesis"),
                "bear_thesis": deb.get("bear_thesis"),
                "key_watch_metric": deb.get("key_watch_metric"),
            }
        )

    # DOL H-1B/LCA highlights (strictly grounded from atlas)
    lca_entries = []
    for c in companies:
        lca = c.get("dol_lca")
        if lca and ((lca.get("prior_certified_lcas") or 0) >= 25 or (lca.get("latest_certified_lcas") or 0) >= 25):
            lca_entries.append(
                {
                    "ticker": c["ticker"],
                    "name": c["name"],
                    "prior_quarter": lca.get("prior_quarter"),
                    "latest_quarter": lca.get("latest_quarter"),
                    "prior_date_range": lca.get("prior_date_range"),
                    "latest_date_range": lca.get("latest_date_range"),
                    "prior_certified_lcas": lca.get("prior_certified_lcas"),
                    "latest_certified_lcas": lca.get("latest_certified_lcas"),
                    "lca_delta_pct": lca.get("lca_delta_pct"),
                    "median_wage_latest_usd": lca.get("median_wage_latest_usd"),
                    "hq_state": lca.get("hq_state"),
                    "hq_share_prior_pct": lca.get("hq_share_prior_pct"),
                    "hq_share_latest_pct": lca.get("hq_share_latest_pct"),
                    "hq_share_shift_pp": lca.get("hq_share_shift_pp"),
                }
            )
    lca_highlights = sorted(
        lca_entries,
        key=lambda x: -abs(float(x.get("hq_share_shift_pp") or 0.0)),
    )[:8]

    # Verified primary source URLs (SEC + DOL)
    verified_sources: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for c in companies[:8]:
        for ev in (c.get("events") or []):
            if ev.get("skeptic_status") in ("verified_turbulence", "verified_transition") and ev.get("primary_source_url"):
                u = ev["primary_source_url"]
                if u not in seen_urls and u.startswith("https://"):
                    seen_urls.add(u)
                    verified_sources.append({"label": f"{c['ticker']} ({ev['occurred_at']}): {ev['title'][:70]}", "url": u})
                    break
    for c in companies:
        lca = c.get("dol_lca") or {}
        if lca.get("latest_source_url") and lca["latest_source_url"] not in seen_urls:
            seen_urls.add(lca["latest_source_url"])
            verified_sources.append(
                {"label": f"DOL OFLC {lca.get('latest_quarter')} LCA Disclosure Data", "url": lca["latest_source_url"]}
            )
            if lca.get("prior_source_url"):
                verified_sources.append(
                    {"label": f"DOL OFLC {lca.get('prior_quarter')} LCA Disclosure Data", "url": lca["prior_source_url"]}
                )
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
        "dol_lca_highlights": lca_highlights,
        "verified_sources": verified_sources[:10],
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
    for idx, post in enumerate(x_thread, start=1):
        if len(post) > 280:
            raise ValueError(f"X thread post #{idx} exceeds 280 chars ({len(post)} chars)")

    combined = "\n".join([headline, subhead, substack, linkedin, *x_thread])
    m_forb = FORBIDDEN_DISPATCH_RE.search(combined)
    if m_forb:
        raise ValueError(f"Forbidden ungrounded claim '{m_forb.group(0)}' in dispatch")

    if not packet.get("human_editor_notes"):
        m_fake = FAKE_EDITOR_CLAIM_RE.search(combined)
        if m_fake:
            raise ValueError(f"Dispatch claimed human editor notes when 0 are saved: '{m_fake.group(0)}'")

    # Strip markdown URLs & standard SEC/form tokens before numeric grounding check
    cleaned = re.sub(r"https?://\S+", " ", combined)
    cleaned = re.sub(
        r"\b(?:10b5-1|5\.02|2\.05|2\.06|5\.07|8-K|10-K|10-Q|14A|H-1B|Form\s+4|FY\d{2,4}|Q[1-4]|20\d{2}-\d{2}-\d{2}|per\s+1,000\s+words)\b",
        " ",
        cleaned,
        flags=re.I,
    )
    allowed = _extract_packet_numbers(packet)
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
        if not any(any(abs(c - a) <= max(1.0, abs(a) * 0.03) for a in allowed) for c in candidates):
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
    for attempt in range(2):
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


def run_dispatch_generation(roster_arg: str | None = None) -> dict:
    ctx = resolve_roster(roster_arg)
    atlas = json.loads(ctx.atlas_json_path.read_text(encoding="utf-8"))
    packet, ihash = build_dispatch_packet(atlas, ctx.slug)
    dispatch = generate_dispatch_from_packet(packet, ihash)

    # Persist to SQLite editorial_dispatches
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

    # Write ready-to-paste editorial files under dispatches/<YYYY-MM-DD>/
    out_dir = ctx.dispatches_dir / dispatch["dispatch_date"]
    out_dir.mkdir(parents=True, exist_ok=True)
    substack_full = f"# {dispatch['headline']}\n\n*{dispatch['subhead']}*\n\n{dispatch['substack_markdown']}\n"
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
    args = parser.parse_args()
    run_dispatch_generation(roster_arg=args.roster)
