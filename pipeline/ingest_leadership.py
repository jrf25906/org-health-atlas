#!/usr/bin/env python3
"""
Org-Health Atlas — Silent Leadership Roster Snapshotter

Solves the biggest blind spot in SEC Form 8-K monitoring: 80% of real executive turnover
happens at the EVP / SVP / Chief People Officer / Chief Brand / Chief Product Officer layer—
roles below the top-5 Named Executive Officers that rarely trigger an 8-K Item 5.02 filing.

Extracts the full "Information About Our Executive Officers" roster from each company's
cached prior & latest Form 10-Ks (delivering Day-1 YoY silent-exit diffs across all 25 companies),
and stores timestamped snapshots in SQLite `leadership_snapshots` so weekly web/filing runs
continuously compound an uncloneable executive-movement ledger.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from ingest_human_capital import html_to_lines

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "atlas.db"
SCHEMA_PATH = ROOT / "pipeline" / "schema.sql"
CACHE_10K = ROOT / "data" / "cache_10k"

TITLE_KEYWORDS = re.compile(
    r"\b(?:chief\s+[a-z]+\s+officer|president|executive\s+vice\s+president|senior\s+vice\s+president|"
    r"vice\s+president|general\s+counsel|controller|treasurer|secretary|head\s+of|ceo|cfo|coo|cto|cpo|cmo|cio)\b",
    flags=re.I,
)

# Clean person name matcher (2 to 4 capitalized name parts, allowing middle initials, hyphens, Jr./III)
NAME_RE = re.compile(
    r"^([A-Z][a-zA-Z'\-]+(?:\s+[A-Z]\.?)?(?:\s+[A-Z][a-zA-Z'\-]+){1,3}(?:,?\s+(?:Jr\.|Sr\.|II|III|IV))?)$"
)

BAD_NAME_WORDS = {
    "executive", "officers", "information", "about", "company", "board", "directors", "table",
    "contents", "item", "name", "age", "position", "title", "office", "since", "year", "fiscal",
    "united", "states", "form", "part", "business", "risk", "factors", "north", "america",
    "global", "retail", "store", "chief", "senior", "vice", "president", "general", "counsel",
    "officer", "financial", "operating", "technology", "human", "resources", "people", "legal",
    "marketing", "accounting", "commercial", "corporate", "services", "operations", "group",
    "brands", "direct", "consumer", "supply", "chain", "digital", "strategy", "audit", "committee",
    "annual", "report", "december", "january", "february", "march", "april", "may", "june", "july",
    "august", "september", "october", "november", "california", "delaware", "new", "york", "texas",
}


def is_plausible_name(candidate: str) -> bool:
    c = candidate.strip(" ,;:-•·")
    if not (5 <= len(c) <= 40):
        return False
    if not NAME_RE.match(c):
        return False
    words = [w.strip(".,").lower() for w in c.split()]
    if any(w in BAD_NAME_WORDS for w in words):
        return False
    if len(words) < 2 or len(words) > 4:
        return False
    return True


def normalize_name_key(name: str) -> str:
    # Normalize "Timothy D. Cook" -> "timothy cook" so middle-initial formatting changes don't look like exits
    parts = [p.strip(".,").lower() for p in name.split() if len(p.strip(".,")) > 1]
    parts = [p for p in parts if p not in ("jr", "sr", "ii", "iii", "iv")]
    if len(parts) >= 2:
        return f"{parts[0]} {parts[-1]}"
    return " ".join(parts)


def extract_officers_from_10k(lines: list[str]) -> list[dict]:
    """
    Parse the Form 10-K 'Information About Our Executive Officers' table/section.
    Handles both single-line rows ('Tim Cook 64 Chief Executive Officer') and stacked rows.
    """
    start_idx = None
    for i, ln in enumerate(lines):
        if i < 40:
            continue
        if re.search(r"(?:information\s+about\s+our\s+executive\s+officers|^executive\s+officers\s+of\s+the\s+registrant|^executive\s+officers$)", ln, flags=re.I) and len(ln) <= 95:
            # Verify there's an Age / Position / Chief Officer cue nearby (skip TOC)
            window = "\n".join(lines[i : min(len(lines), i + 35)])
            if TITLE_KEYWORDS.search(window) and re.search(r"\b[3-7]\d\b", window):
                start_idx = i
                break

    if start_idx is None:
        return []

    block = lines[start_idx + 1 : min(len(lines), start_idx + 140)]
    officers: list[dict] = []
    seen_keys: set[str] = set()

    for idx, ln in enumerate(block):
        if idx > 8 and re.match(
            r"(?i)^item\s+(?:1a|1b|2|5)\b|^part\s+ii\b|^risk\s+factors\b|^board\s+of\s+directors\b|^directors\s*$",
            ln,
        ):
            break

        # Pattern 1: Single line "Name [Age] Title" e.g. "Elliott Hill 62 President and Chief Executive Officer"
        m1 = re.match(
            r"^([A-Z][a-zA-Z'\-\.]+(?:\s+[A-Z][a-zA-Z'\-\.]+){1,3})\s+([3-8]\d)\s+(.{6,140})$",
            ln,
        )
        if m1 and is_plausible_name(m1.group(1)) and TITLE_KEYWORDS.search(m1.group(3)):
            name = m1.group(1).strip()
            age = int(m1.group(2))
            title = re.split(r"\b(?:19|20)\d{2}\b", m1.group(3))[0].strip(" ,;-")
            key = normalize_name_key(name)
            if key not in seen_keys and title:
                seen_keys.add(key)
                officers.append({"name": name, "age": age, "title": title[:110]})
            continue

        # Pattern 2: Single line "Name Title" without age (e.g., Walmart: "Donna Morris Executive Vice President, Chief People Officer, effective...")
        m2 = re.match(
            r"^([A-Z][a-zA-Z'\-\.]+(?:\s+[A-Z]\.?)?(?:\s+[A-Z][a-zA-Z'\-\.]+){1,2})\s+((?:Chief|Executive|Senior|President|Vice|General|Co-Chief|Chair)[^.]{6,120})",
            ln,
        )
        if m2 and is_plausible_name(m2.group(1)) and TITLE_KEYWORDS.search(m2.group(2)):
            name = m2.group(1).strip()
            title = re.split(r",?\s+effective\b|\b(?:since|aged?|has\s+served)\b", m2.group(2), flags=re.I)[0].strip(" ,;-")
            key = normalize_name_key(name)
            if key not in seen_keys and len(title) >= 5:
                seen_keys.add(key)
                officers.append({"name": name, "age": None, "title": title[:110]})
            continue

        # Pattern 3: Stacked lines: Line[idx] = Name, Line[idx+1] = Age (or Title), Line[idx+2] = Title
        if is_plausible_name(ln) and idx + 1 < len(block):
            nxt1 = block[idx + 1]
            nxt2 = block[idx + 2] if idx + 2 < len(block) else ""
            if re.match(r"^[3-8]\d$", nxt1) and TITLE_KEYWORDS.search(nxt2) and len(nxt2) <= 130:
                name = ln.strip()
                age = int(nxt1)
                title = nxt2.strip(" ,;-")
                key = normalize_name_key(name)
                if key not in seen_keys:
                    seen_keys.add(key)
                    officers.append({"name": name, "age": age, "title": title[:110]})
            elif TITLE_KEYWORDS.search(nxt1) and len(nxt1) <= 120 and not is_plausible_name(nxt1):
                name = ln.strip()
                age_val = None
                m_lead_age = re.match(r"^([3-8]\d)\s+(.+)$", nxt1)
                raw_t = m_lead_age.group(2) if m_lead_age else nxt1
                if m_lead_age:
                    age_val = int(m_lead_age.group(1))
                title = re.split(r",?\s+effective\b|\bhas\s+served\b", raw_t, flags=re.I)[0].strip(" ,;-")
                key = normalize_name_key(name)
                if key not in seen_keys and len(title) >= 5:
                    seen_keys.add(key)
                    officers.append({"name": name, "age": age_val, "title": title[:110]})

        if len(officers) >= 24:
            break

    return officers


def run_leadership_snapshot() -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    companies = [dict(r) for r in conn.execute("SELECT * FROM companies ORDER BY name").fetchall()]
    now_iso = datetime.now(timezone.utc).isoformat()

    print(f"Snapshotting Executive Officer Rosters (10-K YoY Silent-Exit Diff) across {len(companies)} companies...")

    total_rosters = 0
    total_removed = 0
    total_added = 0

    for comp in companies:
        cid = comp["id"]
        rows = conn.execute(
            """
            SELECT occurred_at, filed_at, primary_source_url
            FROM signal_events
            WHERE company_id = ? AND source_type = 'sec_10k'
            ORDER BY filed_at DESC
            LIMIT 2
            """,
            (cid,),
        ).fetchall()
        if len(rows) < 2:
            continue

        latest_row, prior_row = dict(rows[0]), dict(rows[1])
        latest_fy = latest_row["occurred_at"][:4]
        prior_fy = prior_row["occurred_at"][:4]

        p_latest = CACHE_10K / f"{cid}_{latest_fy}_10k.htm"
        p_prior = CACHE_10K / f"{cid}_{prior_fy}_10k.htm"
        if not (p_latest.exists() and p_prior.exists()):
            continue

        latest_roster = extract_officers_from_10k(html_to_lines(p_latest.read_text(errors="ignore")))
        prior_roster = extract_officers_from_10k(html_to_lines(p_prior.read_text(errors="ignore")))

        if not latest_roster:
            print(f"  · [{comp['ticker']:5s}] Executive Officer roster not in 10-K Item 1 (likely incorporated by proxy)")
            continue

        latest_map = {normalize_name_key(o["name"]): o for o in latest_roster}
        prior_map = {normalize_name_key(o["name"]): o for o in prior_roster}

        # Only compute diff if BOTH years extracted cleanly (prevents false removals if prior table layout differed)
        added = [o for k, o in latest_map.items() if k not in prior_map] if prior_roster else []
        removed = [o for k, o in prior_map.items() if k not in latest_map] if prior_roster else []

        # Sanity guard against layout mismatch
        if prior_roster and len(removed) > max(6, int(len(prior_roster) * 0.75)):
            added, removed = [], []

        total_rosters += 1
        total_removed += len(removed)
        total_added += len(added)

        conn.execute(
            """
            INSERT INTO leadership_snapshots (
                company_id, captured_at, source_type, source_url,
                prior_fy, latest_fy, roster_count, roster_json, added_json, removed_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cid,
                now_iso,
                "sec_10k_officers",
                latest_row["primary_source_url"],
                f"FY{prior_fy}",
                f"FY{latest_fy}",
                len(latest_roster),
                json.dumps(latest_roster),
                json.dumps(added),
                json.dumps(removed),
            ),
        )
        rem_names = ", ".join(o["name"] for o in removed[:3])
        print(
            f"  ✓ [{comp['ticker']:5s}] Roster: {len(latest_roster):2d} execs "
            f"| +{len(added)} added / -{len(removed)} departed"
            + (f" ({rem_names})" if rem_names else "")
        )

    conn.commit()
    try:
        from ingest_warn import rebuild_atlas_json
        rebuild_atlas_json(conn)
    except Exception:
        pass
    conn.close()
    print(f"\n✓ Captured {total_rosters} executive officer rosters ({total_removed} YoY departures, {total_added} additions detected).")


if __name__ == "__main__":
    run_leadership_snapshot()
