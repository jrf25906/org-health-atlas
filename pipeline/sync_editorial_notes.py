#!/usr/bin/env python3
"""
Syncs `data/editorial_notes.json` (James's EX Taxonomy & Executive Notes) into
SQLite `editorial_notes` and refreshes `web/public/data/atlas.json`.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from ingest_warn import DB_PATH, SCHEMA_PATH, rebuild_atlas_json

ROOT = Path(__file__).resolve().parent.parent
NOTES_PATH = ROOT / "data" / "editorial_notes.json"
ALLOWED_TAXONOMIES = {"Healthy Reset", "Managed Transition", "Acute Strain", "Structural Rot"}
ALLOWED_CONVICTIONS = {"high", "medium", "watch"}


def sync_editorial_notes(conn: sqlite3.Connection) -> int:
    """Upsert `data/editorial_notes.json` into SQLite `editorial_notes` (deleting removed entries)."""
    if not NOTES_PATH.exists():
        return 0
    try:
        raw = json.loads(NOTES_PATH.read_text(encoding="utf-8") or "{}")
    except json.JSONDecodeError:
        return 0

    valid_cids = {r[0] for r in conn.execute("SELECT id FROM companies").fetchall()}
    keep_ids: set[str] = set()
    now_iso = datetime.now(timezone.utc).isoformat()

    for cid, note in raw.items():
        if cid not in valid_cids or not isinstance(note, dict):
            continue
        tax = note.get("taxonomy")
        if tax is not None and tax not in ALLOWED_TAXONOMIES:
            tax = None
        conv = str(note.get("conviction") or "medium").lower()
        if conv not in ALLOWED_CONVICTIONS:
            conv = "medium"
        headline = str(note.get("headline") or "").strip()[:180]
        body = str(note.get("note_body") or "").strip()[:4000]
        updated = str(note.get("updated_at") or now_iso)
        if not tax and not headline and not body:
            continue
        keep_ids.add(cid)
        conn.execute(
            """
            INSERT INTO editorial_notes (company_id, taxonomy, conviction, headline, note_body, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id) DO UPDATE SET
                taxonomy=excluded.taxonomy,
                conviction=excluded.conviction,
                headline=excluded.headline,
                note_body=excluded.note_body,
                updated_at=excluded.updated_at
            """,
            (cid, tax, conv, headline, body, updated),
        )

    existing = {r[0] for r in conn.execute("SELECT company_id FROM editorial_notes").fetchall()}
    for removed_id in existing - keep_ids:
        conn.execute("DELETE FROM editorial_notes WHERE company_id = ?", (removed_id,))
    return len(keep_ids)


def main() -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    cnt = sync_editorial_notes(conn)
    conn.commit()
    rebuild_atlas_json(conn)
    conn.close()
    print(f"✓ Synced {cnt} editorial EX notes into SQLite & atlas.json.")


if __name__ == "__main__":
    main()
