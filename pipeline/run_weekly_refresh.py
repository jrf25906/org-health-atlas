#!/usr/bin/env python3
"""
Org-Health Atlas — Stage 3 Automated Weekly Refresh & Longitudinal Diff Alert Engine

Runs the compounding pipeline, archives a time-locked weekly snapshot (`data/snapshots/atlas_YYYY-MM-DD.json`),
diffs against the prior week's snapshot, and writes machine + markdown Weekly Diff Alerts
(`diff_YYYY-MM-DD.json` & `diff_YYYY-MM-DD.md`).

Usage:
  python3 pipeline/run_weekly_refresh.py                       # Full weekly refresh + diff + dispatch
  python3 pipeline/run_weekly_refresh.py --snapshot-only       # Lock T0/current snapshot & compute diff without re-scraping
  python3 pipeline/run_weekly_refresh.py --roster rosters/consumer_board_pack.json --snapshot-only
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ingest_warn import rebuild_atlas_json
from roster_config import RosterContext, resolve_roster

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "pipeline" / "schema.sql"


def compute_atlas_diff(prev_atlas: dict | None, curr_atlas: dict, current_date: str, prior_date: str | None) -> dict:
    """Deterministic week-over-week longitudinal diff between two time-locked Atlas snapshots."""
    if prev_atlas is None:
        return {
            "current_date": current_date,
            "prior_date": None,
            "is_baseline": True,
            "summary_line": f"Baseline snapshot locked ({current_date}). Next scheduled run will emit week-over-week deltas.",
            "turbulence_movers": [],
            "new_verified_events": [],
            "new_contradictions": [],
            "resolved_contradictions": [],
            "leadership_page_changes": [],
            "dol_lca_updates": [],
            "alert_count": 0,
        }

    prev_by_id = {c["id"]: c for c in (prev_atlas.get("companies") or [])}
    curr_by_id = {c["id"]: c for c in (curr_atlas.get("companies") or [])}

    movers: list[dict] = []
    new_events: list[dict] = []
    new_contras: list[dict] = []
    resolved_contras: list[dict] = []
    lp_changes: list[dict] = []
    lca_updates: list[dict] = []

    for cid, curr in curr_by_id.items():
        prev = prev_by_id.get(cid)
        if not prev:
            continue

        # 1. Turbulence Index movers (>= 3 pts)
        p_idx = int((prev.get("metrics") or {}).get("turbulence_index") or 0)
        c_idx = int((curr.get("metrics") or {}).get("turbulence_index") or 0)
        if abs(c_idx - p_idx) >= 3:
            movers.append(
                {
                    "company_id": cid,
                    "ticker": curr["ticker"],
                    "name": curr["name"],
                    "prior_score": p_idx,
                    "current_score": c_idx,
                    "delta": c_idx - p_idx,
                }
            )

        # 2. Newly discovered OR newly promoted verified SEC 8-K / WARN events
        prev_verified_ids = {
            e["id"]
            for e in (prev.get("events") or [])
            if e.get("skeptic_status") in ("verified_turbulence", "verified_transition")
        }
        for ev in curr.get("events") or []:
            if ev["id"] not in prev_verified_ids and ev.get("skeptic_status") in ("verified_turbulence", "verified_transition"):
                new_events.append(
                    {
                        "company_id": cid,
                        "ticker": curr["ticker"],
                        "name": curr["name"],
                        "event_id": ev["id"],
                        "occurred_at": ev.get("occurred_at"),
                        "category": ev.get("signal_category"),
                        "title": ev.get("title"),
                        "source_url": ev.get("primary_source_url"),
                    }
                )

        # 3. New & resolved cross-signal contradictions
        prev_c_map = {x["id"]: x for x in (prev.get("contradictions") or [])}
        curr_c_map = {x["id"]: x for x in (curr.get("contradictions") or [])}
        for xid in sorted(curr_c_map.keys() - prev_c_map.keys()):
            x = curr_c_map[xid]
            new_contras.append(
                {
                    "company_id": cid,
                    "ticker": curr["ticker"],
                    "name": curr["name"],
                    "code": x["code"],
                    "title": x["title"],
                    "severity": x["severity"],
                }
            )
        for xid in sorted(prev_c_map.keys() - curr_c_map.keys()):
            x = prev_c_map[xid]
            resolved_contras.append(
                {
                    "company_id": cid,
                    "ticker": curr["ticker"],
                    "name": curr["name"],
                    "code": x["code"],
                    "title": x["title"],
                }
            )

        # 4. /leadership page executive additions/removals/title shifts (ONLY when snapshot_date advanced!)
        prev_lp = prev.get("leadership_page_snapshot") or {}
        lp = curr.get("leadership_page_snapshot") or {}
        if (
            lp.get("status") == "live"
            and lp.get("snapshot_date") != prev_lp.get("snapshot_date")
            and (lp.get("added") or lp.get("removed") or lp.get("title_changed"))
        ):
            lp_changes.append(
                {
                    "company_id": cid,
                    "ticker": curr["ticker"],
                    "name": curr["name"],
                    "snapshot_date": lp.get("snapshot_date"),
                    "added": lp.get("added") or [],
                    "removed": lp.get("removed") or [],
                    "title_changed": lp.get("title_changed") or [],
                }
            )

        # 5. DOL H-1B/LCA quarterly update
        p_lca = prev.get("dol_lca") or {}
        c_lca = curr.get("dol_lca") or {}
        if c_lca and c_lca.get("latest_quarter") != p_lca.get("latest_quarter"):
            lca_updates.append(
                {
                    "company_id": cid,
                    "ticker": curr["ticker"],
                    "name": curr["name"],
                    "latest_quarter": c_lca.get("latest_quarter"),
                    "latest_certified_lcas": c_lca.get("latest_certified_lcas"),
                    "lca_delta_pct": c_lca.get("lca_delta_pct"),
                }
            )

    movers.sort(key=lambda x: (-abs(x["delta"]), x["ticker"]))
    alert_count = (
        len(movers)
        + len(new_events)
        + len(new_contras)
        + len(resolved_contras)
        + len(lp_changes)
        + len(lca_updates)
    )
    summary_line = (
        f"Diff vs {prior_date}: {len(movers)} turbulence mover(s), {len(new_events)} new verified filing(s), "
        f"{len(new_contras)} new / {len(resolved_contras)} resolved contradiction(s), "
        f"{len(lp_changes)} leadership-page change(s), {len(lca_updates)} DOL LCA quarter update(s)."
        if alert_count > 0
        else f"Diff vs {prior_date}: No material index, filing, contradiction, DOL LCA, or leadership-page changes."
    )
    return {
        "current_date": current_date,
        "prior_date": prior_date,
        "is_baseline": False,
        "summary_line": summary_line,
        "turbulence_movers": movers,
        "new_verified_events": new_events[:25],
        "new_contradictions": new_contras,
        "resolved_contradictions": resolved_contras,
        "leadership_page_changes": lp_changes,
        "dol_lca_updates": lca_updates,
        "alert_count": alert_count,
    }


def render_diff_markdown(diff: dict, roster_title: str) -> str:
    lines = [
        f"# Weekly Longitudinal Diff Alert — {roster_title}",
        f"**Snapshot Date:** {diff['current_date']} · **Compared Against:** {diff.get('prior_date') or 'Baseline (T0)'}",
        "",
        f"> {diff['summary_line']}",
        "",
    ]
    if diff["turbulence_movers"]:
        lines.append("## Turbulence Index Movers (≥ 3 pts)")
        for m in diff["turbulence_movers"]:
            lines.append(f"- **{m['name']} ({m['ticker']})**: {m['prior_score']} → {m['current_score']} ({m['delta']:+d} pts)")
        lines.append("")
    if diff["new_verified_events"]:
        lines.append("## New Verified Primary Signals")
        for ev in diff["new_verified_events"]:
            lines.append(f"- **{ev['ticker']}** ({ev['occurred_at']} · `{ev['category']}`): {ev['title']}")
        lines.append("")
    if diff["new_contradictions"]:
        lines.append("## New Cross-Signal Contradictions")
        for c in diff["new_contradictions"]:
            lines.append(f"- **[{c['severity'].upper()}] {c['ticker']}** — {c['title']}")
        lines.append("")
    if diff["leadership_page_changes"]:
        lines.append("## Corporate `/leadership` Page Changes")
        for lp in diff["leadership_page_changes"]:
            lines.append(
                f"- **{lp['ticker']}** ({lp['snapshot_date']}): +{len(lp['added'])} added, -{len(lp['removed'])} removed, {len(lp['title_changed'])} title shifts"
            )
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def lock_snapshot_and_diff(
    ctx: RosterContext,
    snapshot_date: str | None = None,
    force_overwrite_today: bool = False,
) -> dict:
    today = snapshot_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    ctx.snapshots_dir.mkdir(parents=True, exist_ok=True)
    curr_atlas = json.loads(ctx.atlas_json_path.read_text(encoding="utf-8"))

    prior_snaps = sorted(
        p for p in ctx.snapshots_dir.glob("atlas_*.json") if p.stem.replace("atlas_", "") < today
    )
    prev_atlas: dict | None = None
    prior_date: str | None = None
    if prior_snaps:
        prior_path = prior_snaps[-1]
        prior_date = prior_path.stem.replace("atlas_", "")
        prev_atlas = json.loads(prior_path.read_text(encoding="utf-8"))

    # Append-only archival write: preserve existing locked snapshot for today unless explicitly forced
    snap_path = ctx.snapshots_dir / f"atlas_{today}.json"
    if force_overwrite_today or not snap_path.exists():
        tmp_snap = ctx.snapshots_dir / f".atlas_{today}.{os.getpid()}.tmp"
        tmp_snap.write_text(json.dumps(curr_atlas, indent=2), encoding="utf-8")
        os.replace(tmp_snap, snap_path)

    diff = compute_atlas_diff(prev_atlas, curr_atlas, today, prior_date)
    diff_json_path = ctx.snapshots_dir / f"diff_{today}.json"
    diff_md_path = ctx.snapshots_dir / f"diff_{today}.md"
    diff_json_path.write_text(json.dumps(diff, indent=2), encoding="utf-8")
    diff_md_path.write_text(render_diff_markdown(diff, ctx.title), encoding="utf-8")

    # Run deterministic 90/180-day calibration cycle (grade open watches + lock new watches) before exporting
    from grade_calibration import run_calibration_cycle

    run_calibration_cycle(ctx=ctx, as_of_date=today, export=False)

    # Re-export atlas.json so `weekly_diff` and `calibration_ledger` are embedded cleanly
    conn = sqlite3.connect(ctx.db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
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
    print(f"✓ Locked longitudinal snapshot: {snap_path}")
    print(f"✓ Wrote Weekly Diff Alert: {diff_md_path} ({diff['summary_line']})")
    return diff


def main() -> None:
    parser = argparse.ArgumentParser(description="Run weekly longitudinal refresh, snapshot archival, and diff alerts.")
    parser.add_argument("--roster", default=None, help="Optional client roster JSON path")
    parser.add_argument("--snapshot-only", action="store_true", help="Archive current atlas.json & emit diff without re-running scrapers")
    parser.add_argument("--skip-dispatch", action="store_true", help="Skip Weekly Editorial Dispatch generation")
    parser.add_argument("--force-overwrite-today", action="store_true", help="Overwrite today's locked archival snapshot")
    args = parser.parse_args()

    ctx = resolve_roster(args.roster)
    if not args.snapshot_only:
        if not ctx.is_flagship:
            raise SystemExit("Full multi-layer live refresh currently targets flagship; use --snapshot-only or --from-flagship for client packs.")
        from ingest_ats import run_ats_ingestion
        from ingest_dol_lca import run_dol_lca_ingestion
        from ingest_form4 import run_form4_ingestion
        from ingest_human_capital import run_human_capital_diff
        from ingest_leadership import run_leadership_snapshot
        from ingest_leadership_pages import run_leadership_page_snapshots
        from ingest_nlrb import run_nlrb_ingestion
        from ingest_proxy import run_proxy_audit
        from ingest_sec import run_ingestion as run_sec_ingestion
        from ingest_warn import run_warn_ingestion
        from generate_debates import run_debate_generation

        run_sec_ingestion()
        run_human_capital_diff()
        run_proxy_audit()
        run_leadership_snapshot()
        run_warn_ingestion()
        run_ats_ingestion()
        run_form4_ingestion()
        run_nlrb_ingestion()
        run_leadership_page_snapshots(roster_arg=args.roster, export=False)
        run_dol_lca_ingestion(roster_arg=args.roster, export=True)
        run_debate_generation(db_path=ctx.db_path, atlas_json_path=ctx.atlas_json_path)

    lock_snapshot_and_diff(ctx, force_overwrite_today=args.force_overwrite_today)

    if not args.snapshot_only and not args.skip_dispatch and ctx.is_flagship:
        from generate_dispatch import run_dispatch_generation
        run_dispatch_generation(roster_arg=args.roster)


if __name__ == "__main__":
    main()
