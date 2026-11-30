#!/usr/bin/env python3
"""
Org-Health Atlas — 90/180-Day Prediction & Retro-Calibration Ledger (v1)

Zero-LLM, 100% deterministic forward watch locking and primary-source grading:
  1. Locks falsifiable 90-day and 180-day filing watches into SQLite (`calibration_watches`)
     AND an append-only tamper-evident JSONL ledger (`data/calibration_ledger.jsonl`) with
     a SHA-256 `record_hash` over the immutable locked claim.
  2. Grades open watches strictly against primary filings dated AFTER `locked_at` and ON OR
     BEFORE `due_at` (`filed_at` strictly in `(locked_at, due_at]`) into three honest states:
       - `confirmed` (with exact SEC/WARN/DOL primary URL & date)
       - `resolved_calm` (window expired with zero matching filings)
       - `inconclusive_coverage` (window expired without filing coverage for that trigger)
  3. Runs a strictly separated, look-ahead-free Historical Filing Replay (back-test across
     four semi-annual 2024–2026 cutoffs) so buyers see both calibrated historical signal lift
     and live forward-locked watches without ever blurring the two.

Usage:
  python3 pipeline/grade_calibration.py                     # Lock/grade flagship watches + export atlas.json
  python3 pipeline/grade_calibration.py --as-of 2026-11-30  # Explicit UTC date (for deterministic tests)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from roster_config import RosterContext, resolve_roster

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "pipeline" / "schema.sql"

WARN_TRACKED_STATES = {"CA", "WA", "TX", "NY", "MD", "OR"}

VALID_TRIGGERS = (
    "item_205_restructuring",
    "item_502_exec_exit",
    "item_502_succession_fill",
    "state_warn_cluster",
    "headcount_or_lca_drop",
)

TRIGGER_LABELS = {
    "item_205_restructuring": "SEC Item 2.05 Restructuring",
    "item_502_exec_exit": "SEC Item 5.02 Officer/Board Exit",
    "item_502_succession_fill": "SEC Item 5.02 Permanent Succession Fill",
    "state_warn_cluster": "6-State WARN Cluster (≥100 Workers)",
    "headcount_or_lca_drop": "10-K Headcount (≤-5%) or DOL LCA (≤-25%)",
}

# Strict historical replay cutoffs (each has a complete 180-day follow-up before 2026-11-30)
REPLAY_CUTOFFS = ("2024-06-30", "2025-01-01", "2025-07-01", "2026-01-01")


def _parse_iso_date(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def _event_date(row: dict) -> str:
    """Canonical filing date for strict look-ahead-free ordering."""
    filed = str(row.get("filed_at") or "").strip()[:10]
    occ = str(row.get("occurred_at") or "").strip()[:10]
    if _parse_iso_date(filed):
        return filed
    return occ


def _warn_workers(row: dict) -> int:
    try:
        meta = json.loads(row.get("metadata_json") or "{}")
        if isinstance(meta, dict):
            w = meta.get("workers_affected") or meta.get("affected_workers") or meta.get("workers")
            if w is not None:
                return int(float(w))
    except Exception:
        pass
    m = re.search(r"(\d[\d,]*)\s+(?:affected\s+)?workers?", f"{row.get('title', '')} {row.get('summary', '')}", re.I)
    return int(m.group(1).replace(",", "")) if m else 0


def _hq_state_code(hq_location: str | None) -> str:
    if not hq_location:
        return ""
    m = re.search(r",\s*([A-Z]{2})\b", hq_location)
    return m.group(1) if m else ""


def compute_watch_hash(watch: dict) -> str:
    """Tamper-evident SHA-256 over immutable locked-watch fields."""
    canonical = {
        "watch_id": watch["watch_id"],
        "roster_slug": watch["roster_slug"],
        "company_id": watch["company_id"],
        "locked_at": watch["locked_at"],
        "horizon_days": int(watch["horizon_days"]),
        "due_at": watch["due_at"],
        "trigger_type": watch["trigger_type"],
        "watch_text": watch["watch_text"],
        "baseline_json": watch["baseline_json"],
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def _append_jsonl(ledger_path: Path, entry: dict) -> None:
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


def _extract_succession_target(watch_metric: str) -> tuple[str, list[str]] | None:
    """Deterministically detect an explicit open/interim executive seat from verified debate watch metrics."""
    low = (watch_metric or "").lower()
    patterns: list[tuple[str, str, list[str]]] = [
        (r"permanent\s+cfo|succeed\s+interim\s+cfo", "Permanent CFO appointment", ["cfo", "chief financial"]),
        (r"chief\s+people\s+officer", "Chief People Officer backfill", ["chief people", "human resources", "chro"]),
        (r"chief\s+accounting\s+officer", "Chief Accounting Officer successor", ["chief accounting", "principal accounting"]),
        (r"old\s+navy.*president|old\s+navy.*ceo", "Old Navy President/CEO appointment", ["old navy", "president", "chief executive"]),
        (r"successor.*engineering|tallapragada", "Engineering/Product executive successor", ["engineering", "product", "technology", "president"]),
        (r"naming\s+(?:a\s+)?successor|naming\s+successors", "Named executive successor (Item 5.02)", ["president", "chief", "executive vice president"]),
    ]
    for pat, label, kws in patterns:
        if re.search(pat, low):
            return label, kws
    return None


def lock_forward_watches(
    conn: sqlite3.Connection,
    roster_slug: str,
    ledger_path: Path,
    as_of_date: str | None = None,
    max_per_company: int = 2,
) -> list[dict]:
    """Deterministically lock new 90d/180d forward watches without duplicating existing open watches."""
    today_str = as_of_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    today_dt = date.fromisoformat(today_str)
    due_90 = (today_dt + timedelta(days=90)).isoformat()
    due_180 = (today_dt + timedelta(days=180)).isoformat()

    existing_open = {
        (r["company_id"], r["trigger_type"])
        for r in conn.execute(
            "SELECT company_id, trigger_type FROM calibration_watches WHERE roster_slug = ? AND status = 'open'",
            (roster_slug,),
        ).fetchall()
    }

    companies = [dict(r) for r in conn.execute("SELECT * FROM companies ORDER BY name").fetchall()]
    debates = {
        r["company_id"]: dict(r)
        for r in conn.execute("SELECT * FROM company_debates").fetchall()
    }
    hc_diffs = {
        r["company_id"]: dict(r)
        for r in conn.execute("SELECT * FROM human_capital_diffs").fetchall()
    }
    lcas = {
        r["company_id"]: dict(r)
        for r in conn.execute("SELECT * FROM dol_lca_metrics").fetchall()
    }
    contras_by_co: dict[str, set[str]] = {}
    for r in conn.execute("SELECT company_id, code FROM company_contradictions").fetchall():
        contras_by_co.setdefault(r["company_id"], set()).add(r["code"])

    cutoff_12m = (today_dt - timedelta(days=365)).isoformat()
    cutoff_36m = (today_dt - timedelta(days=365 * 3)).isoformat()

    locked_new: list[dict] = []

    for co in companies:
        cid = co["id"]
        ticker = co["ticker"]
        name = co["name"]
        hq_state = _hq_state_code(co.get("hq_location"))
        codes = contras_by_co.get(cid, set())
        deb = debates.get(cid) or {}
        hc = hc_diffs.get(cid) or {}
        lca = lcas.get(cid) or {}

        evs = [
            dict(r)
            for r in conn.execute(
                """
                SELECT signal_category, skeptic_status, occurred_at, filed_at, title, summary, metadata_json
                FROM signal_events
                WHERE company_id = ?
                  AND skeptic_status IN ('verified_turbulence', 'verified_transition')
                """,
                (cid,),
            ).fetchall()
        ]
        recent_12m = [e for e in evs if cutoff_12m <= _event_date(e) <= today_str]
        recent_36m = [e for e in evs if cutoff_36m <= _event_date(e) <= today_str]

        restruct_12m = sum(1 for e in recent_12m if e["signal_category"] == "restructuring_exit")
        restruct_36m = sum(1 for e in recent_36m if e["signal_category"] == "restructuring_exit")
        dep_12m = sum(1 for e in recent_12m if e["signal_category"] == "exec_departure")
        warn_36m_events = [e for e in recent_36m if e["signal_category"] == "layoff_warn"]
        warn_36m_workers = sum(_warn_workers(e) for e in warn_36m_events)
        hc_delta = hc.get("headcount_delta_pct")

        candidates: list[tuple[int, str, int, str, dict]] = []

        # Priority 1: Explicit open/interim executive seat succession fill (90d)
        succ = _extract_succession_target(deb.get("key_watch_metric") or "")
        if succ:
            seat_label, role_kws = succ
            candidates.append((
                1,
                "item_502_succession_fill",
                90,
                f"SEC Item 5.02 filing naming {seat_label} within 90 days.",
                {
                    "role_keywords": role_kws,
                    "seat_label": seat_label,
                    "departures_12m": dep_12m,
                },
            ))

        # Priority 2: Follow-on or formal Item 2.05 restructuring (90d)
        if restruct_12m >= 1 or ("silent_shrink" in codes and hc_delta is not None and hc_delta <= -3.0):
            reason = (
                f"{restruct_12m} Item 2.05 filing(s) in trailing 12m"
                if restruct_12m >= 1
                else f"{warn_36m_workers:,} WARN workers + {hc_delta:+.1f}% headcount contraction with 0 Item 2.05 filings"
            )
            candidates.append((
                2,
                "item_205_restructuring",
                90,
                f"New SEC 8-K Item 2.05 restructuring charge filed within 90 days (baseline: {reason}).",
                {
                    "restructuring_12m": restruct_12m,
                    "restructuring_36m": restruct_36m,
                    "warn_workers_36m": warn_36m_workers,
                },
            ))

        # Priority 3: Elevated C-suite/officer churn persistence (90d)
        if dep_12m >= 3 or "quiet_bench_drain" in codes:
            candidates.append((
                3,
                "item_502_exec_exit",
                90,
                f"Additional verified SEC Item 5.02 officer/board departure within 90 days (baseline: {dep_12m} exits in trailing 12m).",
                {
                    "departures_12m": dep_12m,
                    "quiet_bench_drain": "quiet_bench_drain" in codes,
                },
            ))

        # Priority 4: 6-State WARN cluster persistence (90d) — only where company has active 6-state coverage
        if len(warn_36m_events) >= 2 and warn_36m_workers >= 500:
            candidates.append((
                4,
                "state_warn_cluster",
                90,
                f"New 6-state WARN notice cluster (≥100 workers) within 90 days (baseline: {warn_36m_workers:,} workers across {len(warn_36m_events)} notices).",
                {
                    "warn_events_36m": len(warn_36m_events),
                    "warn_workers_36m": warn_36m_workers,
                    "hq_state": hq_state,
                    "has_6state_warn_history": True,
                },
            ))

        # Priority 5: 180-day DOL LCA / 10-K headcount contraction follow-through
        lca_delta = lca.get("lca_delta_pct")
        lca_prior = int(lca.get("prior_certified_lcas") or 0)
        if ("lca_hub_shift" in codes) or (lca_delta is not None and lca_delta <= -35.0 and lca_prior >= 50):
            candidates.append((
                5,
                "headcount_or_lca_drop",
                180,
                f"Next annual 10-K headcount drop ≥5% YoY or next DOL LCA quarter drop ≥25% YoY (baseline: {lca.get('latest_quarter', 'latest')} LCA {lca_delta:+.1f}% YoY)." if lca_delta is not None else "Next annual 10-K headcount drop ≥5% YoY or next DOL LCA quarter drop ≥25% YoY.",
                {
                    "latest_ten_k_filed_at": hc.get("latest_filed_at") or "",
                    "latest_lca_quarter": lca.get("latest_quarter") or "",
                    "baseline_lca_delta_pct": lca_delta,
                    "baseline_hc_delta_pct": hc_delta,
                },
            ))

        candidates.sort(key=lambda x: x[0])
        existing_for_co = sum(1 for (c_id, _) in existing_open if c_id == cid)
        added_for_co = 0
        for _, trig, horizon, wtext, baseline in candidates:
            if existing_for_co + added_for_co >= max_per_company:
                break
            if (cid, trig) in existing_open:
                continue
            due_str = due_90 if horizon == 90 else due_180
            watch_id = f"{cid}:{trig}:{today_str}:{horizon}d"
            # Avoid duplicate primary key if already locked & graded same day
            if conn.execute("SELECT 1 FROM calibration_watches WHERE watch_id = ?", (watch_id,)).fetchone():
                continue
            baseline_json = json.dumps(baseline, sort_keys=True)
            row = {
                "watch_id": watch_id,
                "roster_slug": roster_slug,
                "company_id": cid,
                "ticker": ticker,
                "company_name": name,
                "locked_at": today_str,
                "horizon_days": horizon,
                "due_at": due_str,
                "trigger_type": trig,
                "watch_text": wtext,
                "baseline_json": baseline_json,
                "status": "open",
            }
            row["record_hash"] = compute_watch_hash(row)
            conn.execute(
                """
                INSERT INTO calibration_watches (
                    watch_id, roster_slug, company_id, ticker, company_name,
                    locked_at, horizon_days, due_at, trigger_type, watch_text,
                    baseline_json, record_hash, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open')
                """,
                (
                    row["watch_id"],
                    row["roster_slug"],
                    row["company_id"],
                    row["ticker"],
                    row["company_name"],
                    row["locked_at"],
                    row["horizon_days"],
                    row["due_at"],
                    row["trigger_type"],
                    row["watch_text"],
                    row["baseline_json"],
                    row["record_hash"],
                ),
            )
            _append_jsonl(
                ledger_path,
                {
                    "event": "locked",
                    "logged_at": datetime.now(timezone.utc).isoformat(),
                    **row,
                },
            )
            existing_open.add((cid, trig))
            locked_new.append(row)
            added_for_co += 1

    conn.commit()
    return locked_new


def grade_open_watches(
    conn: sqlite3.Connection,
    roster_slug: str,
    ledger_path: Path,
    as_of_date: str | None = None,
) -> list[dict]:
    """Deterministically grade open watches strictly on primary filings dated in (locked_at, due_at]."""
    today_str = as_of_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    open_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM calibration_watches WHERE roster_slug = ? AND status = 'open' ORDER BY due_at, ticker",
            (roster_slug,),
        ).fetchall()
    ]

    graded_results: list[dict] = []

    for w in open_rows:
        cid = w["company_id"]
        locked_at = w["locked_at"]
        due_at = w["due_at"]
        trig = w["trigger_type"]
        baseline = json.loads(w.get("baseline_json") or "{}")
        window_end = min(today_str, due_at)

        # Strict post-lock window: filing date MUST be > locked_at and <= min(today, due_at)
        evs = [
            dict(r)
            for r in conn.execute(
                """
                SELECT signal_category, skeptic_status, occurred_at, filed_at, title, summary, primary_source_url, metadata_json
                FROM signal_events
                WHERE company_id = ?
                  AND skeptic_status IN ('verified_turbulence', 'verified_transition')
                ORDER BY COALESCE(NULLIF(filed_at, ''), occurred_at) ASC
                """,
                (cid,),
            ).fetchall()
        ]
        post_evs = [e for e in evs if locked_at < _event_date(e) <= window_end]

        new_status: str | None = None
        ev_date: str | None = None
        ev_url: str | None = None
        ev_summary: str | None = None

        if trig == "item_205_restructuring":
            hit = next((e for e in post_evs if e["signal_category"] == "restructuring_exit"), None)
            if hit:
                new_status = "confirmed"
                ev_date = _event_date(hit)
                ev_url = hit.get("primary_source_url")
                ev_summary = hit.get("title")
        elif trig == "item_502_exec_exit":
            hit = next((e for e in post_evs if e["signal_category"] == "exec_departure"), None)
            if hit:
                new_status = "confirmed"
                ev_date = _event_date(hit)
                ev_url = hit.get("primary_source_url")
                ev_summary = hit.get("title")
        elif trig == "item_502_succession_fill":
            kws = [str(k).lower() for k in (baseline.get("role_keywords") or [])]
            for e in post_evs:
                if e["signal_category"] != "exec_appointment":
                    continue
                blob = f"{e.get('title', '')} {e.get('summary', '')}".lower()
                if not kws or any(k in blob for k in kws):
                    new_status = "confirmed"
                    ev_date = _event_date(e)
                    ev_url = e.get("primary_source_url")
                    ev_summary = e.get("title")
                    break
        elif trig == "state_warn_cluster":
            hit = next(
                (e for e in post_evs if e["signal_category"] == "layoff_warn" and _warn_workers(e) >= 100),
                None,
            )
            if hit:
                new_status = "confirmed"
                ev_date = _event_date(hit)
                ev_url = hit.get("primary_source_url")
                ev_summary = f"{hit.get('title')} ({_warn_workers(hit):,} workers)"
        elif trig == "headcount_or_lca_drop":
            hc_row = conn.execute(
                "SELECT latest_filed_at, headcount_delta_pct, latest_url, latest_fy FROM human_capital_diffs WHERE company_id = ?",
                (cid,),
            ).fetchone()
            lca_row = conn.execute(
                "SELECT latest_quarter, lca_delta_pct, latest_source_url, updated_at FROM dol_lca_metrics WHERE company_id = ?",
                (cid,),
            ).fetchone()
            hc_new = (
                hc_row is not None
                and str(hc_row["latest_filed_at"] or "")[:10] > locked_at
                and str(hc_row["latest_filed_at"] or "")[:10] <= window_end
            )
            lca_new = (
                lca_row is not None
                and str(lca_row["latest_quarter"] or "") != str(baseline.get("latest_lca_quarter") or "")
                and str(lca_row["latest_quarter"] or "") != ""
            )
            if hc_new and hc_row["headcount_delta_pct"] is not None and float(hc_row["headcount_delta_pct"]) <= -5.0:
                new_status = "confirmed"
                ev_date = str(hc_row["latest_filed_at"])[:10]
                ev_url = hc_row["latest_url"]
                ev_summary = f"{hc_row['latest_fy']} 10-K headcount {float(hc_row['headcount_delta_pct']):+.1f}% YoY"
            elif lca_new and lca_row["lca_delta_pct"] is not None and float(lca_row["lca_delta_pct"]) <= -25.0:
                new_status = "confirmed"
                ev_date = str(lca_row["updated_at"] or today_str)[:10]
                ev_url = lca_row["latest_source_url"]
                ev_summary = f"DOL {lca_row['latest_quarter']} certified LCAs {float(lca_row['lca_delta_pct']):+.1f}% YoY"
            elif today_str > due_at and not (hc_new or lca_new):
                new_status = "inconclusive_coverage"
                ev_date = due_at
                ev_summary = "No new annual 10-K or DOL LCA quarter released within the watch window."

        # If not confirmed and horizon has fully expired, close honestly
        if new_status is None and today_str > due_at:
            if trig == "state_warn_cluster":
                hq_state = str(baseline.get("hq_state") or "")
                has_hist = bool(baseline.get("has_6state_warn_history"))
                if hq_state not in WARN_TRACKED_STATES and not has_hist:
                    new_status = "inconclusive_coverage"
                    ev_date = due_at
                    ev_summary = f"HQ state ({hq_state or 'n/a'}) outside 6-state WARN network with no prior 6-state baseline."
                else:
                    new_status = "resolved_calm"
                    ev_date = due_at
                    ev_summary = "No qualifying ≥100-worker 6-state WARN cluster filed during watch window."
            else:
                new_status = "resolved_calm"
                ev_date = due_at
                ev_summary = "No matching primary filing recorded before watch horizon expired."

        if new_status:
            conn.execute(
                """
                UPDATE calibration_watches
                SET status = ?, graded_at = ?, evidence_date = ?, evidence_url = ?, evidence_summary = ?
                WHERE watch_id = ?
                """,
                (new_status, today_str, ev_date, ev_url, ev_summary, w["watch_id"]),
            )
            graded_entry = {
                "event": "graded",
                "logged_at": datetime.now(timezone.utc).isoformat(),
                "watch_id": w["watch_id"],
                "record_hash": w["record_hash"],
                "status": new_status,
                "graded_at": today_str,
                "evidence_date": ev_date,
                "evidence_url": ev_url,
                "evidence_summary": ev_summary,
            }
            _append_jsonl(ledger_path, graded_entry)
            graded_results.append(graded_entry)

    conn.commit()
    return graded_results


def compute_historical_replay(conn: sqlite3.Connection) -> dict:
    """
    Strictly look-ahead-free Historical Filing Replay (back-test) on existing SEC 8-K + 6-state WARN archive.
    NEVER blended with forward-locked watches.
    """
    companies = [dict(r) for r in conn.execute("SELECT id, ticker, name FROM companies ORDER BY id").fetchall()]
    all_evs_by_co: dict[str, list[dict]] = {c["id"]: [] for c in companies}
    for r in conn.execute(
        """
        SELECT company_id, signal_category, skeptic_status, occurred_at, filed_at, title, summary, metadata_json
        FROM signal_events
        WHERE skeptic_status IN ('verified_turbulence', 'verified_transition')
        """
    ).fetchall():
        d = dict(r)
        if d["company_id"] in all_evs_by_co:
            d["_d"] = _event_date(d)
            d["_w"] = _warn_workers(d) if d["signal_category"] == "layoff_warn" else 0
            all_evs_by_co[d["company_id"]].append(d)

    r1_flag_tot = r1_flag_hit = r1_base_tot = r1_base_hit = 0
    r2_flag_tot = r2_flag_hit = r2_base_tot = r2_base_hit = 0

    for cutoff in REPLAY_CUTOFFS:
        c_dt = date.fromisoformat(cutoff)
        t_start = (c_dt - timedelta(days=365)).isoformat()
        f_end = (c_dt + timedelta(days=180)).isoformat()

        for co in companies:
            evs = all_evs_by_co[co["id"]]
            # Strictly past/observable at cutoff T
            past = [e for e in evs if t_start <= e["_d"] <= cutoff]
            # Strictly future outcome in (T, T + 180d]
            future = [e for e in evs if cutoff < e["_d"] <= f_end]

            # Rule 1: Prior 12m Item 2.05 OR >=250 WARN workers -> predicts Item 2.05 OR >=100 WARN within 180d
            past_r1 = any(e["signal_category"] == "restructuring_exit" for e in past) or (
                sum(e["_w"] for e in past if e["signal_category"] == "layoff_warn") >= 250
            )
            hit_r1 = any(
                e["signal_category"] == "restructuring_exit"
                or (e["signal_category"] == "layoff_warn" and e["_w"] >= 100)
                for e in future
            )
            if past_r1:
                r1_flag_tot += 1
                if hit_r1:
                    r1_flag_hit += 1
            else:
                r1_base_tot += 1
                if hit_r1:
                    r1_base_hit += 1

            # Rule 2: Prior 12m >=2 verified Item 5.02 exits -> predicts another verified Item 5.02 exit within 180d
            past_r2 = sum(1 for e in past if e["signal_category"] == "exec_departure") >= 2
            hit_r2 = any(e["signal_category"] == "exec_departure" for e in future)
            if past_r2:
                r2_flag_tot += 1
                if hit_r2:
                    r2_flag_hit += 1
            else:
                r2_base_tot += 1
                if hit_r2:
                    r2_base_hit += 1

    def _pct(num: int, den: int) -> float | None:
        return round((num / den) * 100.0, 1) if den > 0 else None

    return {
        "mode": "historical_replay_backtest",
        "disclaimer": (
            "Out-of-sample historical filing replay across 4 semi-annual cutoffs (2024-06-30 to 2026-01-01) "
            "using trailing 12m SEC 8-K & 6-state WARN filings to test 180-day follow-on filings. "
            "Strictly separated from live forward-locked watches (T0 = 2026-11-30)."
        ),
        "cutoffs": list(REPLAY_CUTOFFS),
        "horizon_days": 180,
        "rules": [
            {
                "id": "restructuring_warn_persistence",
                "label": "Restructuring / WARN Strain → 180d Follow-On Item 2.05 or ≥100-Worker WARN",
                "flagged_hits": r1_flag_hit,
                "flagged_total": r1_flag_tot,
                "flagged_hit_rate_pct": _pct(r1_flag_hit, r1_flag_tot),
                "unflagged_hits": r1_base_hit,
                "unflagged_total": r1_base_tot,
                "unflagged_base_rate_pct": _pct(r1_base_hit, r1_base_tot),
            },
            {
                "id": "exec_churn_persistence",
                "label": "Elevated Executive Churn (≥2 Exits / 12m) → 180d Follow-On Item 5.02 Exit",
                "flagged_hits": r2_flag_hit,
                "flagged_total": r2_flag_tot,
                "flagged_hit_rate_pct": _pct(r2_flag_hit, r2_flag_tot),
                "unflagged_hits": r2_base_hit,
                "unflagged_total": r2_base_tot,
                "unflagged_base_rate_pct": _pct(r2_base_hit, r2_base_tot),
            },
        ],
    }


def build_calibration_bundle(conn: sqlite3.Connection, roster_slug: str = "flagship") -> dict:
    """Build the JSON payload embedded inside `atlas.json`."""
    rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT * FROM calibration_watches
            WHERE roster_slug = ?
            ORDER BY CASE status WHEN 'confirmed' THEN 0 WHEN 'open' THEN 1 WHEN 'resolved_calm' THEN 2 ELSE 3 END,
                     due_at ASC, ticker ASC
            """,
            (roster_slug,),
        ).fetchall()
    ]
    open_w = [r for r in rows if r["status"] == "open"]
    confirmed_w = [r for r in rows if r["status"] == "confirmed"]
    calm_w = [r for r in rows if r["status"] == "resolved_calm"]
    inconclusive_w = [r for r in rows if r["status"] == "inconclusive_coverage"]
    decisive_graded = len(confirmed_w) + len(calm_w)

    def _clean(r: dict) -> dict:
        return {
            "watch_id": r["watch_id"],
            "company_id": r["company_id"],
            "ticker": r["ticker"],
            "company_name": r["company_name"],
            "locked_at": r["locked_at"],
            "horizon_days": r["horizon_days"],
            "due_at": r["due_at"],
            "trigger_type": r["trigger_type"],
            "trigger_label": TRIGGER_LABELS.get(r["trigger_type"], r["trigger_type"]),
            "watch_text": r["watch_text"],
            "record_hash": r["record_hash"],
            "status": r["status"],
            "graded_at": r["graded_at"],
            "evidence_date": r["evidence_date"],
            "evidence_url": r["evidence_url"],
            "evidence_summary": r["evidence_summary"],
        }

    earliest_lock = min((r["locked_at"] for r in rows), default=None)
    next_due = min((r["due_at"] for r in open_w), default=None)

    return {
        "forward_summary": {
            "mode": "forward_locked_live",
            "t0_locked_at": earliest_lock,
            "next_due_at": next_due,
            "total_locked": len(rows),
            "open_count": len(open_w),
            "graded_count": len(confirmed_w) + len(calm_w) + len(inconclusive_w),
            "confirmed_count": len(confirmed_w),
            "resolved_calm_count": len(calm_w),
            "inconclusive_count": len(inconclusive_w),
            "confirmed_rate_pct": round((len(confirmed_w) / decisive_graded) * 100.0, 1) if decisive_graded > 0 else None,
        },
        "open_watches": [_clean(r) for r in open_w],
        "graded_watches": [_clean(r) for r in (confirmed_w + calm_w + inconclusive_w)],
        "historical_replay": compute_historical_replay(conn),
    }


def run_calibration_cycle(
    ctx: RosterContext | None = None,
    roster_arg: str | None = None,
    as_of_date: str | None = None,
    export: bool = True,
) -> dict:
    ctx = ctx or resolve_roster(roster_arg)
    ledger_path = (
        ROOT / "data" / "calibration_ledger.jsonl"
        if ctx.is_flagship
        else ctx.db_path.parent / "calibration_ledger.jsonl"
    )
    conn = sqlite3.connect(ctx.db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    graded = grade_open_watches(conn, ctx.slug, ledger_path, as_of_date=as_of_date)
    locked = lock_forward_watches(conn, ctx.slug, ledger_path, as_of_date=as_of_date)
    bundle = build_calibration_bundle(conn, ctx.slug)

    if export:
        from ingest_warn import rebuild_atlas_json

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

    fs = bundle["forward_summary"]
    print(
        f"✓ Calibration Ledger ({ctx.slug}): locked +{len(locked)} new watches, graded {len(graded)} "
        f"| {fs['open_count']} open · {fs['graded_count']} graded · T0={fs['t0_locked_at']}"
    )
    for r in bundle["historical_replay"]["rules"]:
        print(
            f"  ↳ Replay [{r['id']}]: flagged {r['flagged_hits']}/{r['flagged_total']} ({r['flagged_hit_rate_pct']}%) "
            f"vs unflagged base rate {r['unflagged_hits']}/{r['unflagged_total']} ({r['unflagged_base_rate_pct']}%)"
        )
    return bundle


def main() -> None:
    parser = argparse.ArgumentParser(description="Lock and deterministically grade 90/180-day calibration watches.")
    parser.add_argument("--roster", default=None, help="Optional client roster JSON path")
    parser.add_argument("--as-of", default=None, help="Override UTC date YYYY-MM-DD")
    parser.add_argument("--no-export", action="store_true", help="Skip rebuilding atlas.json")
    args = parser.parse_args()
    run_calibration_cycle(roster_arg=args.roster, as_of_date=args.as_of, export=not args.no_export)


if __name__ == "__main__":
    main()
