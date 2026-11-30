#!/usr/bin/env python3
"""
Org-Health Atlas — Unified Compounding Pipeline Orchestrator (8 Live Primary-Source Layers)

Runs all 8 verified primary-source data layers in sequence and rebuilds `web/public/data/atlas.json`:
  1. Layer 1A: SEC EDGAR 8-K (Items 2.05, 2.06, 5.02) + 10-K/Proxy anchors + Skeptic pass
  2. Layer 1B: 10-K Human Capital "Say vs. Do" Rhetoric & Headcount Diffs (25/25)
  3. Layer 1C: Proxy "Skin in the Game" Audit (DEF 14A Pay Ratio, Bonus Modifiers & 8-K 5.07 Say-on-Pay)
  4. Layer 1D: Executive Officer Roster Snapshotter (Silent EVP/SVP/CPO Exits below 8-K threshold)
  5. Layer 2A: Official State WARN Act Layoffs (6 States: CA, WA, TX, NY to Mar 2025, MD, OR)
  6. Layer 2B: Live Open-ATS Hiring Velocity & Workplace Mode Mix (14 live public APIs)
  7. Layer 2C: SEC Form 4 Discretionary C-Suite Selling vs. Scheduled 10b5-1 Filter
  8. Layer 2D: Federal NLRB Frontline Labor Activity (ULP charges & Union Election Petitions)
"""

from __future__ import annotations

import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from detect_contradictions import run_contradiction_detection
from generate_debates import run_debate_generation
from ingest_ats import run_ats_ingestion
from ingest_form4 import run_form4_ingestion
from ingest_human_capital import run_human_capital_diff
from ingest_leadership import run_leadership_snapshot
from ingest_nlrb import run_nlrb_ingestion
from ingest_proxy import run_proxy_audit
from ingest_sec import run_ingestion as run_sec_ingestion
from ingest_warn import DB_PATH, rebuild_atlas_json, run_warn_ingestion


def main() -> None:
    t0 = time.time()
    print("=" * 68)
    print("ORG-HEALTH ATLAS — FULL 8-LAYER LIVE PIPELINE RUN")
    print("=" * 68)

    print("\n[1/8] Layer 1A · SEC EDGAR 8-Ks + Skeptic Verifier")
    run_sec_ingestion()

    print("\n[2/8] Layer 1B · 10-K Human Capital 'Say vs. Do' Rhetoric Diffs")
    run_human_capital_diff()

    print("\n[3/8] Layer 1C · Proxy Audit (DEF 14A Pay Ratio, Modifiers & Say-on-Pay)")
    run_proxy_audit()

    print("\n[4/8] Layer 1D · Executive Officer Roster Snapshotter (Silent Exits)")
    run_leadership_snapshot()

    print("\n[5/8] Layer 2A · Official 6-State WARN Act Layoffs (CA · WA · TX · NY · MD · OR)")
    run_warn_ingestion()

    print("\n[6/8] Layer 2B · Live ATS Hiring Velocity & RTO Snapshots (14 Feeds)")
    run_ats_ingestion()

    print("\n[7/8] Layer 2C · SEC Form 4 Discretionary vs. 10b5-1 Insider Selling")
    run_form4_ingestion()

    print("\n[8/10] Layer 2D · Federal NLRB Frontline Labor & Union Petitions")
    run_nlrb_ingestion()

    # Rebuild snapshot first so contradictions & debates read freshly reconciled 8-layer data
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rebuild_atlas_json(conn)
    conn.close()

    print("\n[9/10] Stage 2A · Cross-Signal Contradiction Detector")
    run_contradiction_detection()

    print("\n[10/10] Stage 2B · Rival Bull vs. Bear Analyst Debate Synthesis (Cached)")
    run_debate_generation()

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rebuild_atlas_json(conn)
    conn.close()

    elapsed = time.time() - t0
    print("\n" + "=" * 68)
    print(f"✓ FULL 8-LAYER PIPELINE COMPLETE in {elapsed:.1f}s")
    print("=" * 68)


if __name__ == "__main__":
    main()
