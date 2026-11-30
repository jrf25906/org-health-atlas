#!/usr/bin/env python3
"""
Org-Health Atlas — Unified Compounding Pipeline Orchestrator (10 Live Primary-Source Layers)

Runs all verified primary-source data layers in sequence and rebuilds `atlas.json`:
  1. Layer 1A: SEC EDGAR 8-K (Items 2.05, 2.06, 5.02) + 10-K/Proxy anchors + Skeptic pass
  2. Layer 1B: 10-K Human Capital "Say vs. Do" Rhetoric & Headcount Diffs (25/25)
  3. Layer 1C: Proxy "Skin in the Game" Audit (DEF 14A Pay Ratio, Bonus Modifiers & 8-K 5.07 Say-on-Pay)
  4. Layer 1D: Executive Officer Roster Snapshotter (Silent EVP/SVP/CPO Exits below 8-K threshold)
  5. Layer 2A: Official State WARN Act Layoffs (6 States: CA, WA, TX, NY to Mar 2025, MD, OR)
  6. Layer 2B: Live Open-ATS Hiring Velocity & Workplace Mode Mix (14 live public APIs)
  7. Layer 2C: SEC Form 4 Discretionary C-Suite Selling vs. Scheduled 10b5-1 Filter
  8. Layer 2D: Federal NLRB Frontline Labor Activity (ULP charges & Union Election Petitions)
  9. Layer 2E: Time-Locked Corporate `/leadership` Page Snapshots (Append-Only Weekly Diff)
 10. Layer 2F: Quarterly DOL OFLC H-1B/LCA Wage & Hub-Shift Tracker (FY2025 Q1 vs FY2026 Q1)
 11. Stage 2/3: Cross-Signal Contradictions, Cached Bull vs. Bear Debates, Weekly Diff & Editorial Dispatch

Supports `--roster rosters/<pack>.json --from-flagship` for isolated private client packs.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from detect_contradictions import run_contradiction_detection
from generate_debates import run_debate_generation
from generate_dispatch import run_dispatch_generation
from ingest_ats import run_ats_ingestion
from ingest_dol_lca import run_dol_lca_ingestion
from ingest_form4 import run_form4_ingestion
from ingest_human_capital import run_human_capital_diff
from ingest_leadership import run_leadership_snapshot
from ingest_leadership_pages import run_leadership_page_snapshots
from ingest_nlrb import run_nlrb_ingestion
from ingest_proxy import run_proxy_audit
from ingest_sec import run_ingestion as run_sec_ingestion
from ingest_warn import rebuild_atlas_json, run_warn_ingestion
from roster_config import resolve_roster, slice_roster_from_flagship
from run_weekly_refresh import lock_snapshot_and_diff


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Org-Health Atlas compounding pipeline.")
    parser.add_argument("--roster", default=None, help="Optional isolated client roster JSON path")
    parser.add_argument("--from-flagship", action="store_true", help="Slice client roster from verified flagship SQLite DB")
    parser.add_argument("--skip-dispatch", action="store_true", help="Skip Weekly Editorial Dispatch generation (flagship)")
    parser.add_argument(
        "--allow-external-dispatch",
        action="store_true",
        help="Explicit opt-in required to send private client roster data/notes to external LLM dispatch generator",
    )
    args = parser.parse_args()

    t0 = time.time()
    ctx = resolve_roster(args.roster)

    if not ctx.is_flagship:
        if not args.from_flagship:
            raise SystemExit("For isolated client packs, pass --from-flagship to slice from verified flagship SQLite.")
        info = slice_roster_from_flagship(ctx)
        print(f"✓ Sliced isolated client pack '{ctx.slug}' ({info['companies']} companies) -> {info['atlas_json_path']}")
        lock_snapshot_and_diff(ctx)
        if args.allow_external_dispatch and not args.skip_dispatch:
            run_dispatch_generation(roster_arg=args.roster, allow_external_dispatch=True)
        else:
            print("  (Skipped external LLM dispatch for private client pack; pass --allow-external-dispatch to opt in.)")
        print(f"\n✓ Client roster pipeline complete in {time.time() - t0:.1f}s")
        return

    print("=" * 68)
    print("ORG-HEALTH ATLAS — FULL 10-LAYER LIVE PIPELINE RUN")
    print("=" * 68)

    print("\n[1/12] Layer 1A · SEC EDGAR 8-Ks + Skeptic Verifier")
    run_sec_ingestion()

    print("\n[2/12] Layer 1B · 10-K Human Capital 'Say vs. Do' Rhetoric Diffs")
    run_human_capital_diff()

    print("\n[3/12] Layer 1C · Proxy Audit (DEF 14A Pay Ratio, Modifiers & Say-on-Pay)")
    run_proxy_audit()

    print("\n[4/12] Layer 1D · Executive Officer Roster Snapshotter (Silent Exits)")
    run_leadership_snapshot()

    print("\n[5/12] Layer 2A · Official 6-State WARN Act Layoffs (CA · WA · TX · NY · MD · OR)")
    run_warn_ingestion()

    print("\n[6/12] Layer 2B · Live ATS Hiring Velocity & RTO Snapshots (14 Feeds)")
    run_ats_ingestion()

    print("\n[7/12] Layer 2C · SEC Form 4 Discretionary vs. 10b5-1 Insider Selling")
    run_form4_ingestion()

    print("\n[8/12] Layer 2D · Federal NLRB Frontline Labor & Union Petitions")
    run_nlrb_ingestion()

    print("\n[9/12] Layer 2E · Time-Locked Corporate /leadership Page Snapshots")
    run_leadership_page_snapshots(roster_arg=None, export=False)

    print("\n[10/12] Layer 2F · Quarterly DOL OFLC H-1B/LCA Wage & Hub-Shift Tracker")
    run_dol_lca_ingestion(roster_arg=None, export=True)

    print("\n[11/12] Stage 2 · Cross-Signal Contradictions & Cached Bull vs. Bear Debates")
    run_contradiction_detection()
    run_debate_generation(db_path=ctx.db_path, atlas_json_path=ctx.atlas_json_path)

    conn = sqlite3.connect(ctx.db_path)
    conn.row_factory = sqlite3.Row
    rebuild_atlas_json(conn, out_path=ctx.atlas_json_path, notes_path=ctx.notes_path, snapshots_dir=ctx.snapshots_dir)
    conn.close()

    print("\n[12/12] Stage 3 · Time-Locked Weekly Snapshot Diff & Editorial Dispatch")
    lock_snapshot_and_diff(ctx)
    if not args.skip_dispatch:
        run_dispatch_generation(roster_arg=None)

    elapsed = time.time() - t0
    print("\n" + "=" * 68)
    print(f"✓ FULL 10-LAYER PIPELINE COMPLETE in {elapsed:.1f}s")
    print("=" * 68)


if __name__ == "__main__":
    main()
