#!/usr/bin/env python3
"""
Org-Health Atlas — Stage 3 Multi-Roster Configuration & Isolation Layer

Enables private 5–10 company client board packs (`--roster rosters/<pack>.json`)
alongside the 25-company public flagship Atlas without ever polluting flagship
SQLite data, editorial notes, or the public static web bundle.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FLAGSHIP_COMPANIES_PATH = ROOT / "pipeline" / "companies.json"
FLAGSHIP_DB_PATH = ROOT / "data" / "atlas.db"
FLAGSHIP_NOTES_PATH = ROOT / "data" / "editorial_notes.json"
FLAGSHIP_ATLAS_JSON = ROOT / "web" / "public" / "data" / "atlas.json"
SCHEMA_PATH = ROOT / "pipeline" / "schema.sql"

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
REQUIRED_COMPANY_FIELDS = ("id", "ticker", "name", "sector", "subsector", "hq_location")


@dataclass(frozen=True)
class RosterContext:
    slug: str
    title: str
    subtitle: str
    client_label: str
    is_flagship: bool
    roster_file: Path
    companies: list[dict]
    db_path: Path
    notes_path: Path
    atlas_json_path: Path
    snapshots_dir: Path
    dispatches_dir: Path
    exports_dir: Path


def _validate_companies(raw_companies: object, source: Path) -> list[dict]:
    if not isinstance(raw_companies, list) or not raw_companies:
        raise ValueError(f"Roster {source} must contain a non-empty list of companies")
    seen_ids: set[str] = set()
    seen_tickers: set[str] = set()
    clean: list[dict] = []
    for idx, item in enumerate(raw_companies):
        if not isinstance(item, dict):
            raise ValueError(f"Roster {source} entry #{idx} must be a JSON object")
        for field in REQUIRED_COMPANY_FIELDS:
            val = item.get(field)
            if not isinstance(val, str) or not val.strip():
                raise ValueError(f"Roster {source} entry #{idx} missing required string field '{field}'")
        cid = item["id"].strip().lower()
        ticker = item["ticker"].strip().upper()
        if not SLUG_RE.match(cid):
            raise ValueError(f"Invalid company id '{cid}' in {source}")
        if cid in seen_ids or ticker in seen_tickers:
            raise ValueError(f"Duplicate company id '{cid}' or ticker '{ticker}' in {source}")
        seen_ids.add(cid)
        seen_tickers.add(ticker)
        clean.append(
            {
                "id": cid,
                "ticker": ticker,
                "name": item["name"].strip(),
                "sector": item["sector"].strip(),
                "subsector": item["subsector"].strip(),
                "hq_location": item["hq_location"].strip(),
                "ats_provider": item.get("ats_provider"),
                "ats_slug": item.get("ats_slug"),
            }
        )
    return clean


def resolve_roster(roster_arg: str | Path | None = None) -> RosterContext:
    """
    Resolve either the 25-company flagship roster (when `roster_arg` is None / 'flagship')
    or an isolated client roster pack under `data/rosters/<slug>/`.
    """
    raw_arg = roster_arg or os.environ.get("ATLAS_ROSTER")
    if not raw_arg or str(raw_arg).strip().lower() in ("flagship", "default"):
        companies = _validate_companies(
            json.loads(FLAGSHIP_COMPANIES_PATH.read_text(encoding="utf-8")),
            FLAGSHIP_COMPANIES_PATH,
        )
        return RosterContext(
            slug="flagship",
            title="The Org-Health Atlas",
            subtitle="The Corporate Turbulence Seismograph · 25 Bellwether Companies",
            client_label="Public Flagship Edition",
            is_flagship=True,
            roster_file=FLAGSHIP_COMPANIES_PATH,
            companies=companies,
            db_path=FLAGSHIP_DB_PATH,
            notes_path=FLAGSHIP_NOTES_PATH,
            atlas_json_path=FLAGSHIP_ATLAS_JSON,
            snapshots_dir=ROOT / "data" / "snapshots",
            dispatches_dir=ROOT / "dispatches",
            exports_dir=ROOT / "exports" / "flagship",
        )

    roster_path = Path(raw_arg).expanduser()
    if not roster_path.is_absolute():
        roster_path = (ROOT / roster_path).resolve()
    if not roster_path.exists():
        raise FileNotFoundError(f"Roster file not found: {roster_path}")

    parsed = json.loads(roster_path.read_text(encoding="utf-8"))
    if isinstance(parsed, list):
        slug = re.sub(r"[^a-z0-9_-]+", "-", roster_path.stem.lower()).strip("-_")
        title = f"Org-Health Board Pack — {roster_path.stem.replace('_', ' ').replace('-', ' ').title()}"
        subtitle = f"Private Executive Intelligence Pack · {len(parsed)} Tracked Companies"
        client_label = "Private Advisory Edition"
        companies = _validate_companies(parsed, roster_path)
    elif isinstance(parsed, dict):
        slug = str(parsed.get("slug") or roster_path.stem).strip().lower()
        companies = _validate_companies(parsed.get("companies"), roster_path)
        title = str(parsed.get("title") or f"Org-Health Board Pack — {slug}").strip()
        subtitle = str(
            parsed.get("subtitle") or f"Private Executive Intelligence Pack · {len(companies)} Tracked Companies"
        ).strip()
        client_label = str(parsed.get("client_label") or "Private Advisory Edition · Confidential").strip()
    else:
        raise ValueError(f"Roster {roster_path} must be a JSON object or company list")

    if slug in ("flagship", "default", ".", "..") or not SLUG_RE.match(slug):
        raise ValueError(f"Invalid isolated roster slug '{slug}' (must match {SLUG_RE.pattern} and not be 'flagship')")

    base_dir = (ROOT / "data" / "rosters" / slug).resolve()
    rosters_root = (ROOT / "data" / "rosters").resolve()
    exports_dir = (ROOT / "exports" / slug).resolve()
    exports_root = (ROOT / "exports").resolve()
    if rosters_root not in base_dir.parents or exports_root not in exports_dir.parents:
        raise ValueError(f"Unsafe roster directory path: {base_dir} / {exports_dir}")

    return RosterContext(
        slug=slug,
        title=title,
        subtitle=subtitle,
        client_label=client_label,
        is_flagship=False,
        roster_file=roster_path,
        companies=companies,
        db_path=base_dir / "atlas.db",
        notes_path=base_dir / "editorial_notes.json",
        atlas_json_path=base_dir / "atlas.json",
        snapshots_dir=base_dir / "snapshots",
        dispatches_dir=base_dir / "dispatches",
        exports_dir=exports_dir,
    )


def slice_roster_from_flagship(
    ctx: RosterContext,
    flagship_db: Path = FLAGSHIP_DB_PATH,
    copy_editorial_notes: bool = False,
) -> dict:
    """
    Create an isolated client SQLite DB (`ctx.db_path`) and `ctx.atlas_json_path` by copying
    only the requested company IDs from the verified flagship SQLite DB.
    Never modifies the flagship DB, flagship notes, or public `web/public/data/atlas.json`.
    """
    if ctx.is_flagship:
        raise ValueError("Refusing to slice into the flagship roster context")
    if not flagship_db.exists():
        raise FileNotFoundError(f"Flagship SQLite DB not found: {flagship_db}")

    ctx.db_path.parent.mkdir(parents=True, exist_ok=True)
    ctx.snapshots_dir.mkdir(parents=True, exist_ok=True)
    ctx.dispatches_dir.mkdir(parents=True, exist_ok=True)
    ctx.exports_dir.mkdir(parents=True, exist_ok=True)

    target_ids = [c["id"] for c in ctx.companies]
    placeholders = ",".join("?" for _ in target_ids)

    src = sqlite3.connect(flagship_db)
    src.row_factory = sqlite3.Row
    available = {
        r["id"]
        for r in src.execute(f"SELECT id FROM companies WHERE id IN ({placeholders})", target_ids).fetchall()
    }
    missing = [cid for cid in target_ids if cid not in available]
    if missing:
        src.close()
        raise ValueError(
            f"Companies {missing} are not in flagship DB ({flagship_db}). "
            f"Run full ingestion with --roster {ctx.roster_file} instead of --from-flagship."
        )

    # Preserve existing client-owned history; if companies were removed from the roster under this slug,
    # drop stale editorial_dispatches so removed companies' commentary cannot leak into the revised pack.
    preserved_client_rows: dict[str, list[dict]] = {}
    prior_company_ids: set[str] = set()
    if ctx.db_path.exists():
        old_conn = sqlite3.connect(ctx.db_path)
        old_conn.row_factory = sqlite3.Row
        old_tables = {r[0] for r in old_conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "companies" in old_tables:
            prior_company_ids = {r["id"] for r in old_conn.execute("SELECT id FROM companies").fetchall()}
        for tbl in ("editorial_notes", "editorial_dispatches", "leadership_page_snapshots"):
            if tbl in old_tables:
                preserved_client_rows[tbl] = [dict(r) for r in old_conn.execute(f"SELECT * FROM {tbl}").fetchall()]
        old_conn.close()
    removed_companies = prior_company_ids - set(target_ids)
    if removed_companies:
        preserved_client_rows.pop("editorial_dispatches", None)

    # Rebuild isolated client DB cleanly via temp file + atomic rename
    tmp_db = ctx.db_path.with_name(f".{ctx.db_path.name}.{os.getpid()}.tmp")
    if tmp_db.exists():
        tmp_db.unlink()
    dst = sqlite3.connect(tmp_db)
    dst.row_factory = sqlite3.Row
    dst.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    src_tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    company_scoped_tables = [
        ("companies", "id"),
        ("signal_events", "company_id"),
        ("human_capital_diffs", "company_id"),
        ("ats_snapshots", "company_id"),
        ("proxy_governance", "company_id"),
        ("leadership_snapshots", "company_id"),
        ("form4_insider_summary", "company_id"),
        ("form4_transactions", "company_id"),
        ("nlrb_labor_summary", "company_id"),
        ("nlrb_cases", "company_id"),
        ("company_contradictions", "company_id"),
        ("company_debates", "company_id"),
        ("leadership_page_snapshots", "company_id"),
        ("dol_lca_metrics", "company_id"),
    ]
    if copy_editorial_notes:
        company_scoped_tables.append(("editorial_notes", "company_id"))

    copied_counts: dict[str, int] = {}
    for table, col in company_scoped_tables:
        if table not in src_tables:
            continue
        rows = src.execute(f"SELECT * FROM {table} WHERE {col} IN ({placeholders})", target_ids).fetchall()
        if not rows:
            copied_counts[table] = 0
            continue
        cols = rows[0].keys()
        col_list = ", ".join(cols)
        q_marks = ", ".join("?" for _ in cols)
        dst.executemany(
            f"INSERT OR REPLACE INTO {table} ({col_list}) VALUES ({q_marks})",
            [tuple(r[c] for c in cols) for r in rows],
        )
        copied_counts[table] = len(rows)

    # Restore client-owned history on top of flagship seed (strictly scoped to target_ids where applicable).
    # For leadership_page_snapshots, NEVER overwrite a fresher same-date flagship snapshot with stale client cache!
    target_set = set(target_ids)
    flagship_lp_keys = {
        (r["company_id"], r["snapshot_date"])
        for r in dst.execute("SELECT company_id, snapshot_date FROM leadership_page_snapshots").fetchall()
    }
    for tbl, rows in preserved_client_rows.items():
        if not rows:
            continue
        for row_dict in rows:
            if "company_id" in row_dict and row_dict["company_id"] not in target_set:
                continue
            if tbl == "leadership_page_snapshots" and (row_dict.get("company_id"), row_dict.get("snapshot_date")) in flagship_lp_keys:
                continue
            cols = [c for c in row_dict.keys() if not (tbl == "leadership_page_snapshots" and c == "id")]
            col_list = ", ".join(cols)
            q_marks = ", ".join("?" for _ in cols)
            dst.execute(
                f"INSERT OR REPLACE INTO {tbl} ({col_list}) VALUES ({q_marks})",
                tuple(row_dict[c] for c in cols),
            )

    dst.commit()
    src.close()
    dst.close()
    tmp_db.replace(ctx.db_path)

    # Export isolated atlas.json strictly into ctx.atlas_json_path with isolated snapshots_dir!
    from ingest_warn import rebuild_atlas_json

    conn = sqlite3.connect(ctx.db_path)
    conn.row_factory = sqlite3.Row
    atlas = rebuild_atlas_json(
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
    return {
        "slug": ctx.slug,
        "companies": len(target_ids),
        "db_path": str(ctx.db_path),
        "atlas_json_path": str(ctx.atlas_json_path),
        "copied_counts": copied_counts,
        "summary": atlas.get("summary", {}),
    }
