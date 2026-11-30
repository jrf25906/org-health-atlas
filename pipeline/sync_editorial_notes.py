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


ALLOWED_NOTE_KEYS = {"company_id", "taxonomy", "conviction", "headline", "note_body", "updated_at"}


def sync_editorial_notes(conn: sqlite3.Connection, notes_path: Path = NOTES_PATH) -> int:
    """
    Two-phase atomic upsert of `editorial_notes.json` into SQLite `editorial_notes`:
      Phase 1: Validate EVERY company ID, key name, taxonomy, and conviction in memory.
      Phase 2: Only after 100% validation succeeds, mutate SQLite inside a transaction.
    Raises ValueError on 0-byte, malformed JSON, unknown keys (e.g. typos like 'headlien'),
    or invalid values so corrupted files never delete or partially update SQLite notes.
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
    now_iso = datetime.now(timezone.utc).isoformat()

    # Phase 1: Full in-memory validation (zero DB writes until every entry passes)
    validated_rows: list[tuple[str, str | None, str, str, str, str]] = []
    keep_ids: set[str] = set()
    for cid, note in raw.items():
        if cid not in valid_cids:
            raise ValueError(f"Unknown company_id '{cid}' in {notes_path}")
        if not isinstance(note, dict):
            raise ValueError(f"Malformed note entry for '{cid}' in {notes_path} (expected JSON object)")
        unknown_keys = set(note.keys()) - ALLOWED_NOTE_KEYS
        if unknown_keys:
            raise ValueError(f"Unknown note field(s) {sorted(unknown_keys)} for '{cid}' in {notes_path}")
        if "company_id" in note and note["company_id"] is not None:
            if not isinstance(note["company_id"], str) or note["company_id"].strip() != cid:
                raise ValueError(f"Mismatched or non-string company_id for '{cid}' in {notes_path}")

        tax = note.get("taxonomy")
        if tax is not None:
            if not isinstance(tax, str) or tax not in ALLOWED_TAXONOMIES:
                raise ValueError(f"Invalid taxonomy '{tax}' for {cid}")

        raw_conv = note.get("conviction")
        if raw_conv is None:
            conv = "medium"
        else:
            if not isinstance(raw_conv, str):
                raise ValueError(f"Non-string conviction '{raw_conv}' for {cid}")
            conv = raw_conv.strip().lower()
            if conv not in ALLOWED_CONVICTIONS:
                raise ValueError(f"Invalid conviction '{conv}' for {cid}")

        raw_headline = note.get("headline")
        if raw_headline is None:
            headline = ""
        else:
            if not isinstance(raw_headline, str):
                raise ValueError(f"Non-string headline '{raw_headline}' for {cid}")
            headline = raw_headline.strip()

        raw_body = note.get("note_body")
        if raw_body is None:
            body = ""
        else:
            if not isinstance(raw_body, str):
                raise ValueError(f"Non-string note_body '{raw_body}' for {cid}")
            body = raw_body.strip()

        if len(headline) > 180 or len(body) > 4000:
            raise ValueError(f"Note length exceeded for '{cid}'")

        raw_updated = note.get("updated_at")
        if raw_updated is None:
            updated = now_iso
        else:
            if not isinstance(raw_updated, str) or not raw_updated.strip():
                raise ValueError(f"Invalid updated_at '{raw_updated}' for {cid}")
            updated = raw_updated.strip()

        if not tax and not headline and not body:
            continue
        keep_ids.add(cid)
        validated_rows.append((cid, tax, conv, headline, body, updated))

    # Phase 2: All entries validated — apply mutations atomically
    for row in validated_rows:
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
            row,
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
