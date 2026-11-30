#!/usr/bin/env python3
"""
Org-Health Atlas — Unified Compounding Pipeline Orchestrator

Runs all 4 verified data layers in sequence and rebuilds `web/public/data/atlas.json`:
  1. Layer 1A: SEC EDGAR 8-K (Items 2.05, 2.06, 5.02) + 10-K/Proxy anchors + Skeptic pass
  2. Layer 1B: 10-K Human Capital "Say vs. Do" Rhetoric & Headcount Diffs
  3. Layer 2A: State WARN Act Layoff Notices (CA EDD, TX TWC, OR HECC)
  4. Layer 2B: Live Open-ATS Hiring Velocity & Workplace Mode Mix (14 live public APIs)

Safe to run nightly via cron / launchd / `/schedule`. All filings are cached locally so
subsequent runs only fetch newly filed SEC documents and append fresh ATS snapshots.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ingest_ats import run_ats_ingestion
from ingest_human_capital import run_human_capital_diff
from ingest_sec import run_ingestion as run_sec_ingestion
from ingest_warn import run_warn_ingestion


def main() -> None:
    t0 = time.time()
    print("=" * 68)
    print("ORG-HEALTH ATLAS — FULL LIVE PIPELINE RUN")
    print("=" * 68)

    print("\n[1/4] Layer 1A · SEC EDGAR 8-Ks + Skeptic Verifier")
    run_sec_ingestion()

    print("\n[2/4] Layer 1B · 10-K Human Capital 'Say vs. Do' Rhetoric Diffs")
    run_human_capital_diff()

    print("\n[3/4] Layer 2A · Official State WARN Act Layoffs (CA · TX · OR)")
    run_warn_ingestion()

    print("\n[4/4] Layer 2B · Live ATS Hiring Velocity & RTO Snapshots (14 Feeds)")
    run_ats_ingestion()

    elapsed = time.time() - t0
    print("\n" + "=" * 68)
    print(f"✓ FULL PIPELINE COMPLETE in {elapsed:.1f}s")
    print("=" * 68)


if __name__ == "__main__":
    main()
