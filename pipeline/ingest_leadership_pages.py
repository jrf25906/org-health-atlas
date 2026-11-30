#!/usr/bin/env python3
"""
Org-Health Atlas — Stage 3 Layer 2E: Time-Locked Weekly Corporate `/leadership` Page Snapshots

Fetches official corporate leadership pages via polite standard HTTP (no anti-bot bypass),
extracts verified (name, title) executive pairs, stores append-only timestamped snapshots in
SQLite `leadership_page_snapshots`, and computes deterministic snapshot-to-snapshot diffs
(added, removed, title_changed) to catch silent executive removals before any 8-K or 10-K.

Honest status reporting:
  - live: >= 3 validated executive (name, title) entries extracted from official page HTML
  - js_rendered: HTTP 200 returned, but executive roster is client-side JS-only (< 3 entries in HTML)
  - blocked_bot: HTTP 403/429/503 or bot-challenge wall (respects access control; zero bypass)
  - http_error: network/TLS/404 error
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sqlite3
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ingest_warn import rebuild_atlas_json
from roster_config import resolve_roster

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "pipeline" / "schema.sql"
USER_AGENT = "OrgHealthAtlas/1.0 (+https://github.com/jrf25906/org-health-atlas; research@orghealthatlas.local)"

LEADERSHIP_PAGE_URLS: dict[str, str] = {
    "amzn": "https://ir.aboutamazon.com/officers-and-directors/default.aspx",
    "meta": "https://investor.atmeta.com/leadership-and-governance/default.aspx",
    "msft": "https://news.microsoft.com/leadership/",
    "aapl": "https://www.apple.com/leadership/",
    "googl": "https://abc.xyz/investor/",
    "nvda": "https://nvidianews.nvidia.com/bios",
    "crm": "https://www.salesforce.com/company/leadership/",
    "adbe": "https://www.adobe.com/about-adobe/leaders.html",
    "nflx": "https://ir.netflix.net/governance/Leadership-and-directors/default.aspx",
    "nke": "https://investors.nike.com/investors/corporate-governance/default.aspx",
    "sbux": "https://about.starbucks.com/leadership/",
    "lulu": "https://corporate.lululemon.com/about-us/leadership",
    "tgt": "https://corporate.target.com/about/purpose-history/leadership",
    "wmt": "https://corporate.walmart.com/about/leadership",
    "cost": "https://investor.costco.com/governance/executive-officers/default.aspx",
    "hd": "https://corporate.homedepot.com/page/leadership",
    "gap": "https://www.gapinc.com/en-us/about/leadership/executive-leadership-team",
    "uaa": "https://about.underarmour.com/en/who-we-are/leadership.html",
    "vfc": "https://www.vfc.com/our-company/leadership",
    "gm": "https://www.gm.com/company/leadership",
    "f": "https://corporate.ford.com/about/leadership.html",
    "tsla": "https://ir.tesla.com/corporate",
    "rivn": "https://rivian.com/about",
    "lcid": "https://ir.lucidmotors.com/corporate-governance/management",
    "uber": "https://www.uber.com/newsroom/leadership/",
}

TITLE_KEYWORD_RE = re.compile(
    r"\b(?:chief\s+[a-z]+\s+officer|ceo|cfo|coo|cto|cio|cmo|cpo|chro|president|"
    r"executive\s+vice\s+president|senior\s+vice\s+president|vice\s+president|"
    r"general\s+counsel|corporate\s+secretary|chairman|chair\s+of\s+the\s+board|"
    r"co-founder|founder|managing\s+director|evp|svp|head\s+of|principal\s+accounting|"
    r"treasurer|controller)\b",
    flags=re.I,
)

# Strict person name: 2-4 capitalized tokens (allowing initials like J., hyphens, apostrophes, accents)
PERSON_NAME_RE = re.compile(
    r"^[A-ZÀ-Ý][A-Za-zÀ-ÿ'’.\-]{1,24}(?:\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ'’.\-]{0,24}){1,4}$"
)

NON_PERSON_TOKENS = {
    "about", "leadership", "executive", "executives", "board", "directors", "governance",
    "investors", "investor", "company", "team", "our", "learn", "more", "read", "view",
    "bio", "biography", "press", "newsroom", "careers", "privacy", "policy", "terms",
    "contact", "search", "menu", "home", "close", "skip", "main", "content", "cookie",
    "cookies", "annual", "report", "committee", "corporate", "senior", "management",
    "officer", "officers", "president", "chief", "vice", "general", "counsel", "chair",
    "independent", "lead", "director", "member", "committee", "audit", "compensation",
    "download", "pdf", "video", "image", "photo", "headshot", "gallery", "global",
    "united", "states", "north", "america", "europe", "asia", "pacific", "retail",
    "sustainability", "impact", "diversity", "equity", "inclusion", "belonging",
}

BOT_WALL_RE = re.compile(
    r"cf-browser-verification|captcha|access\s+denied|perimeterx|akamai\s+bot|"
    r"enable\s+javascript\s+and\s+cookies\s+to\s+continue|just\s+a\s+moment\.\.\.",
    flags=re.I,
)


class _TextBlockExtractor(HTMLParser):
    """Lightweight stdlib HTML block extractor ignoring script/style/nav/footer/svg."""

    SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "header"}
    BLOCK_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "div", "li", "span", "a", "dt", "dd", "td", "th"}

    def __init__(self) -> None:
        super().__init__()
        self.skip_depth = 0
        self.blocks: list[tuple[str, str]] = []
        self._cur_tag = ""
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth == 0 and t == "br":
            self._buf.append(" ")
            return
        if self.skip_depth == 0 and t in self.BLOCK_TAGS:
            self._flush()
            self._cur_tag = t

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if self.skip_depth == 0 and t in self.BLOCK_TAGS:
            self._flush()
            self._cur_tag = ""

    def handle_data(self, data: str) -> None:
        if self.skip_depth == 0:
            self._buf.append(data)

    def _flush(self) -> None:
        if not self._buf:
            return
        txt = re.sub(r"\s+", " ", html.unescape("".join(self._buf))).strip()
        self._buf = []
        if 2 <= len(txt) <= 220:
            self.blocks.append((self._cur_tag or "text", txt))


def _is_plausible_person_name(text: str) -> bool:
    clean = text.strip(" ,|•—–-")
    if not clean or len(clean) < 5 or len(clean) > 48:
        return False
    if any(ch.isdigit() for ch in clean):
        return False
    if not PERSON_NAME_RE.match(clean):
        return False
    if TITLE_KEYWORD_RE.search(clean):
        return False
    words = [w.strip(".").lower() for w in clean.split()]
    if any(w in NON_PERSON_TOKENS for w in words):
        return False
    if sum(1 for w in words if len(w) >= 2) < 2:
        return False
    return True


def _is_plausible_title(text: str) -> bool:
    clean = text.strip(" ,|•—–-")
    if len(clean) < 3 or len(clean) > 140:
        return False
    if not TITLE_KEYWORD_RE.search(clean):
        return False
    if clean.endswith("?") or "http://" in clean.lower() or "https://" in clean.lower():
        return False
    return True


def normalize_exec_key(name: str) -> str:
    return re.sub(r"[^a-z]+", " ", name.lower()).strip()


def extract_executives_from_html(raw_html: str) -> list[dict[str, str]]:
    """
    Extract deduplicated (name, title) executive entries from corporate leadership page HTML.
    Uses JSON-LD Person objects first, then clean adjacent block-text pairing.
    """
    found: dict[str, dict[str, str]] = {}

    # 1. JSON-LD structured Person entries (highest precision)
    for m in re.finditer(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        raw_html,
        flags=re.I | re.S,
    ):
        try:
            obj = json.loads(m.group(1).strip())
        except json.JSONDecodeError:
            continue
        stack = [obj]
        while stack:
            cur = stack.pop()
            if isinstance(cur, list):
                stack.extend(cur)
            elif isinstance(cur, dict):
                if cur.get("@type") == "Person":
                    nm = str(cur.get("name") or "").strip()
                    jt = str(cur.get("jobTitle") or "").strip()
                    if _is_plausible_person_name(nm) and _is_plausible_title(jt):
                        k = normalize_exec_key(nm)
                        found.setdefault(k, {"name": nm, "title": jt[:140]})
                for v in cur.values():
                    if isinstance(v, (dict, list)):
                        stack.append(v)

    # 2. Adjacent HTML block pairing (Name block followed immediately by Title block)
    parser = _TextBlockExtractor()
    parser.feed(raw_html)
    blocks = parser.blocks
    for i, (_tag, txt) in enumerate(blocks):
        if not _is_plausible_person_name(txt):
            continue
        for lookahead in (1, 2):
            if i + lookahead >= len(blocks):
                break
            nxt = blocks[i + lookahead][1]
            if _is_plausible_title(nxt):
                k = normalize_exec_key(txt)
                found.setdefault(k, {"name": txt.strip(), "title": nxt.strip()[:140]})
                break

    return sorted(found.values(), key=lambda x: x["name"])


def diff_leadership_snapshots(
    prior_execs: list[dict[str, str]],
    current_execs: list[dict[str, str]],
) -> tuple[list[dict[str, str]], list[dict[str, str]], list[dict[str, str]]]:
    """Deterministic snapshot diff returning (added, removed, title_changed)."""
    p_map = {normalize_exec_key(e["name"]): e for e in prior_execs if e.get("name")}
    c_map = {normalize_exec_key(e["name"]): e for e in current_execs if e.get("name")}

    added = [c_map[k] for k in sorted(c_map.keys() - p_map.keys())]
    removed = [p_map[k] for k in sorted(p_map.keys() - c_map.keys())]
    title_changed = []
    for k in sorted(p_map.keys() & c_map.keys()):
        pt = re.sub(r"\s+", " ", p_map[k].get("title", "")).strip()
        ct = re.sub(r"\s+", " ", c_map[k].get("title", "")).strip()
        if pt.lower() != ct.lower():
            title_changed.append({"name": c_map[k]["name"], "prior_title": pt, "latest_title": ct})
    return added, removed, title_changed


def fetch_leadership_page(url: str) -> tuple[str, int | None, list[dict[str, str]], str | None]:
    """Fetch a corporate leadership URL politely and classify status honestly."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            http_status = int(resp.status)
            raw_bytes = resp.read(2_500_000)
            body = raw_bytes.decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as exc:
        code = int(exc.code)
        status = "blocked_bot" if code in (401, 403, 429, 503) else "http_error"
        return status, code, [], None
    except Exception:
        return "http_error", None, [], None

    if BOT_WALL_RE.search(body[:8000]):
        return "blocked_bot", http_status, [], None

    execs = extract_executives_from_html(body)
    if len(execs) < 3:
        return "js_rendered", http_status, [], None

    canonical = json.dumps(execs, sort_keys=True, ensure_ascii=False)
    chash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return "live", http_status, execs, chash


def run_leadership_page_snapshots(roster_arg: str | None = None, export: bool = True) -> None:
    ctx = resolve_roster(roster_arg)
    conn = sqlite3.connect(ctx.db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    today_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    now_iso = datetime.now(timezone.utc).isoformat()
    counts = {"live": 0, "js_rendered": 0, "blocked_bot": 0, "http_error": 0}

    print(f"Snapshotting corporate /leadership pages for {len(ctx.companies)} companies ({today_iso})...")
    for comp in ctx.companies:
        cid = comp["id"]
        url = LEADERSHIP_PAGE_URLS.get(cid)
        if not url:
            continue

        status, http_code, execs, chash = fetch_leadership_page(url)
        counts[status] = counts.get(status, 0) + 1

        prior_row = conn.execute(
            """
            SELECT snapshot_date, executives_json FROM leadership_page_snapshots
            WHERE company_id = ? AND status = 'live' AND snapshot_date < ?
            ORDER BY snapshot_date DESC LIMIT 1
            """,
            (cid, today_iso),
        ).fetchone()

        prior_date: str | None = None
        added: list[dict] = []
        removed: list[dict] = []
        title_changed: list[dict] = []
        if status == "live" and prior_row is not None:
            prior_date = prior_row["snapshot_date"]
            prior_execs = json.loads(prior_row["executives_json"] or "[]")
            added, removed, title_changed = diff_leadership_snapshots(prior_execs, execs)

        conn.execute(
            """
            INSERT INTO leadership_page_snapshots (
                company_id, snapshot_date, source_url, status, http_status, content_hash,
                executive_count, executives_json, added_json, removed_json, title_changed_json,
                prior_snapshot_date, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id, snapshot_date) DO UPDATE SET
                source_url=excluded.source_url,
                status=excluded.status,
                http_status=excluded.http_status,
                content_hash=excluded.content_hash,
                executive_count=excluded.executive_count,
                executives_json=excluded.executives_json,
                added_json=excluded.added_json,
                removed_json=excluded.removed_json,
                title_changed_json=excluded.title_changed_json,
                prior_snapshot_date=excluded.prior_snapshot_date,
                fetched_at=excluded.fetched_at
            """,
            (
                cid,
                today_iso,
                url,
                status,
                http_code,
                chash,
                len(execs),
                json.dumps(execs),
                json.dumps(added),
                json.dumps(removed),
                json.dumps(title_changed),
                prior_date,
                now_iso,
            ),
        )
        tag = f"LIVE ({len(execs):2d} execs)" if status == "live" else f"{status.upper()} (HTTP {http_code or 'err'})"
        diff_txt = f" | +{len(added)}/-{len(removed)} vs {prior_date}" if prior_date else " | T0 baseline"
        print(f"  → [{comp['ticker']:5s}] {tag:18s}{diff_txt if status=='live' else ''} | {url}")

    conn.commit()
    if export:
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
    print(
        f"\n✓ Locked /leadership snapshots ({today_iso}): "
        f"live={counts['live']}, js_rendered={counts['js_rendered']}, "
        f"blocked_bot={counts['blocked_bot']}, http_error={counts['http_error']}."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Capture append-only weekly corporate /leadership page snapshots.")
    parser.add_argument("--roster", default=None, help="Optional client roster JSON path")
    args = parser.parse_args()
    run_leadership_page_snapshots(roster_arg=args.roster)
