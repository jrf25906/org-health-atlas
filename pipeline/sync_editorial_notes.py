#!/usr/bin/env python3
"""
Syncs `data/editorial_notes.json` (James's EX Taxonomy & Executive Notes) into
SQLite `editorial_notes` and atomically refreshes `web/public/data/atlas.json`.

Safety guarantee: refuses to wipe SQLite `editorial_notes` if the source JSON file
is empty (0 bytes), malformed, or not a JSON object.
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


def sync_editorial_notes(conn: sqlite3.Connection, notes_path: Path = NOTES_PATH) -> int:
    """
    Upsert `editorial_notes.json` into SQLite `editorial_notes` (deleting explicitly removed entries).
    Raises ValueError on 0-byte, unreadable, or malformed JSON so corrupted files never wipe notes.
    """
    if not notes_path.exists():
        return 0
    raw_text = notes_path.read_text(encoding="utf-8")
    if not raw_text.strip():
        raise ValueError(f"Refusing to sync empty editorial notes file: {notes_path}")
    try:
        raw = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Refusing to sync malformed JSON in {notes_path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"Refusing to sync non-object editorial notes JSON in {notes_path}")

    valid_cids = {r[0] for r in conn.execute("SELECT id FROM companies").fetchall()}
    keep_ids: set[str] = set()
    now_iso = datetime.now(timezone.utc).isoformat()

    for cid, note in raw.items():
        if cid not in valid_cids:
            raise ValueError(f"Unknown company_id '{cid}' in {notes_path}")
        if not isinstance(note, dict):
            raise ValueError(f"Malformed note entry for '{cid}' in {notes_path} (expected JSON object)")
        tax = note.get("taxonomy")
        if tax is not None and tax not in ALLOWED_TAXONOMIES:
            raise ValueError(f"Invalid taxonomy '{tax}' for {cid}")
        conv = str(note.get("conviction") or "medium").lower()
        if conv not in ALLOWED_CONVICTIONS:
            raise ValueError(f"Invalid conviction '{conv}' for {cid}")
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
