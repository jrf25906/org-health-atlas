#!/usr/bin/env python3
"""
Org-Health Atlas — Stage 3 Layer 2E: Time-Locked Weekly Corporate `/leadership` Page Snapshots

Fetches official corporate leadership pages via polite standard HTTP (no anti-bot bypass),
extracts strictly validated internal executive (name, title) pairs (filtering out navigation
links, bio sentences, and outside board-of-directors entries), stores append-only timestamped
snapshots in SQLite `leadership_page_snapshots`, and computes deterministic snapshot-to-snapshot
diffs (`added`, `removed`, `title_changed`).

Honest status reporting:
  - live: >= 3 validated internal executive (name, title) pairs extracted
  - unparsed_or_js: HTTP 200 returned, but < 3 clean internal executive entries found in HTML
  - partial_parse: Drop > 60% vs prior live snapshot (>= 8 execs); suppresses false mass removals
  - blocked_bot: HTTP 401/403/429 or explicit interstitial bot-challenge page (no bypass)
  - http_error: network/TLS/404/5xx error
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
    "nke": "https://about.nike.com/en/company/leadership",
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

# Supports bare "Executive Chair", multi-word "Chief People and Culture Officer", EVP/SVP/VP, etc.
TITLE_KEYWORD_RE = re.compile(
    r"\b(?:chief\s+[a-z]+(?:\s+(?:and|&)\s+[a-z]+)?\s+officer|ceo|cfo|coo|cto|cio|cmo|cpo|chro|"
    r"executive\s+chair(?:man|person)?|vice\s+chair(?:man|person)?|president|"
    r"executive\s+vice\s+president|senior\s+vice\s+president|vice\s+president|"
    r"general\s+counsel|corporate\s+secretary|co-founder|founder|evp|svp|"
    r"head\s+of\s+[a-z]+|principal\s+accounting\s+officer|treasurer|controller)\b",
    flags=re.I,
)

# Reject outside board directors, retired/former titles, and prose bio sentences masquerading as titles
OUTSIDE_DIRECTOR_OR_BIO_RE = re.compile(
    r"\b(?:former\b|retired\b|lead\s+independent|independent\s+director|chair(?:man)?\s+emeritus|"
    r"director\s+since|member\s+of\s+the\s+board|board\s+of\s+directors|trustee|financial\s+expert|"
    r"ms\.|mr\.|mrs\.|dr\.|she\s+is|he\s+is|serves\s+as|has\s+served|joined\s+in|"
    r"previously\s+served|prior\s+to\s+joining|holds\s+a\s+|graduated\s+from|"
    r"revlon|aegon|grameen|axel\s+springer|johnson\s*&\s*johnson|walt\s+disney|disney\b|"
    r"walmart\b|ey\b|ernst\s*&\s*young|deloitte|goldman\s+sachs|morgan\s+stanley|"
    r"jpmorgan|blackrock|sequoia|benchmark|general\s+atlantic|kleiner\s+perkins|"
    r"engie|wells\s+fargo|trilogy\s+partnerships|psp\s+partners|\bciti\b|"
    r"stanford\s+university|harvard\s+university|columbia\s+university|"
    r"chief\s+executive\s+officer\s+of\s+(?!the\s+company)|"
    r"chief\s+financial\s+officer\s+of\s+(?!the\s+company)|"
    r"chairman\s+of\s+(?!the\s+board)|president\s+and\s+ceo\s+of\b|"
    r"president,\s+ceo\s+and\s+director\s+of\b)\b",
    flags=re.I,
)

# Section heading marker where investor/leadership pages transition from Executive Officers -> Board of Directors
BOARD_SECTION_MARKER_RE = re.compile(
    r"^(?:board\s+of\s+directors|our\s+board|independent\s+directors|non-employee\s+directors|directors|board\s+members)$",
    flags=re.I,
)

PERSON_NAME_RE = re.compile(
    r"^[A-ZÀ-Ý][A-Za-zÀ-ÿ'’.\-]{1,24}(?:\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ'’.\-]{0,24}){1,3}$"
)

NON_PERSON_TOKENS = {
    "about", "leadership", "executive", "executives", "board", "directors", "governance",
    "investors", "investor", "company", "team", "our", "learn", "more", "read", "view",
    "bio", "biography", "press", "newsroom", "careers", "privacy", "policy", "terms",
    "contact", "search", "menu", "home", "close", "skip", "main", "content", "cookie",
    "cookies", "annual", "report", "committee", "corporate", "senior", "management",
    "officer", "officers", "president", "chief", "vice", "general", "counsel", "chair",
    "independent", "lead", "director", "member", "audit", "compensation", "download",
    "pdf", "video", "image", "photo", "headshot", "gallery", "global", "united", "states",
    "north", "america", "europe", "asia", "pacific", "retail", "sustainability", "impact",
    "diversity", "equity", "inclusion", "belonging", "linkedin", "profile", "quick",
    "links", "email", "alerts", "san", "francisco", "new", "york", "los", "angeles",
    "seattle", "supply", "chain", "share", "follow", "back", "next", "previous",
    "overview", "news", "media", "resources", "archive", "explore", "discover",
    "twitter", "facebook", "instagram", "youtube", "click", "here", "open", "modal",
    "capital", "partners", "ventures", "holdings", "investments", "management",
}

# Only trigger bot-challenge classification on explicit interstitial challenge pages (not ordinary HTML mentioning 'captcha' in JS)
BOT_INTERSTITIAL_RE = re.compile(
    r"<title>[^<]*(?:just\s+a\s+moment|access\s+denied|attention\s+required|robot\s+or\s+human)[^<]*</title>|"
    r"cf-browser-verification|perimeterx|enable\s+javascript\s+and\s+cookies\s+to\s+continue",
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
    if not clean or len(clean) < 5 or len(clean) > 42:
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


def _is_plausible_internal_exec_title(text: str) -> bool:
    clean = re.sub(r"\s+", " ", text).strip(" ,|•—–-")
    if len(clean) < 3 or len(clean) > 95:
        return False
    if not TITLE_KEYWORD_RE.search(clean):
        return False
    if OUTSIDE_DIRECTOR_OR_BIO_RE.search(clean):
        return False
    # Reject full prose sentences (periods mid-string or > 12 words)
    if re.search(r"[.!?]\s+[A-Z]", clean) or len(clean.split()) > 13:
        return False
    if clean.endswith("?") or "http://" in clean.lower() or "https://" in clean.lower():
        return False
    return True


def normalize_exec_key(name: str) -> str:
    return re.sub(r"[^a-z]+", " ", name.lower()).strip()


def _looks_like_outside_employer_block(
    next_tag: str,
    next_text: str,
    company_name: str | None,
) -> bool:
    """
    Structural outside-director detector: if a leadership card has an immediate 3rd affiliation
    block right after the title (e.g., <h3>Laura Alber</h3><div>President & CEO</div><div>Williams-Sonoma, Inc.</div>)
    that names a different organization, classify the card as an outside board director.
    """
    t = next_text.strip()
    if not t or len(t) > 70 or next_tag in ("h1", "h2", "h3", "h4", "a", "button"):
        return False
    low = t.lower()
    if low in ("view bio", "read bio", "learn more", "see bio", "bio", "biography", "more", "linkedin"):
        return False
    # Check external corporate affiliation FIRST before person-name heuristic (catches "ValueAct Capital", "Mastercard", etc.)
    if company_name:
        base_tokens = {
            w for w in re.findall(r"[a-z]{3,}", company_name.lower())
            if w not in ("inc", "corp", "corporation", "company", "group", "holdings", "technologies", "platforms", "motor", "the")
        }
        if base_tokens and any(tok in low for tok in base_tokens):
            return False
        if re.search(
            r"\b(?:inc\.?|corp\.?|corporation|llc|l\.p\.|lp|ltd\.?|s\.a\.|capital|partners|ventures|"
            r"holdings|foundation|university|institute|bank|financial|group|enterprises|industries|"
            r"sonoma|valueact|mastercard)\b",
            low,
        ):
            return True
    if _is_plausible_person_name(t) or _is_plausible_internal_exec_title(t):
        return False
    return False


def extract_executives_from_html(raw_html: str, company_name: str | None = None) -> list[dict[str, str]]:
    """
    Extract deduplicated internal executive (name, title) entries from corporate leadership HTML.
    Uses structural Board-section cutoffs and external-employer card detection so outside board
    directors do not pollute the internal executive baseline.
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
                    if _is_plausible_person_name(nm) and _is_plausible_internal_exec_title(jt):
                        k = normalize_exec_key(nm)
                        found.setdefault(k, {"name": nm, "title": jt[:95]})
                for v in cur.values():
                    if isinstance(v, (dict, list)):
                        stack.append(v)

    # 2. Strict immediately-adjacent HTML block pairing (lookahead == 1 ONLY)
    parser = _TextBlockExtractor()
    parser.feed(raw_html)
    blocks = parser.blocks
    in_board_section = False
    for i, (tag, txt) in enumerate(blocks):
        if BOARD_SECTION_MARKER_RE.match(txt.strip()):
            if tag in ("h1", "h2", "h3", "h4") or len(found) >= 3:
                in_board_section = True
            continue
        if in_board_section:
            if tag in ("h1", "h2", "h3") and re.search(
                r"^(?:executive\s+leadership|senior\s+leadership|executive\s+officers|management\s+team|our\s+executives|leadership)$",
                txt.strip(),
                flags=re.I,
            ):
                in_board_section = False
            else:
                # Inside Board of Directors, only retain an internal Executive Chair (e.g., Tim Cook at Apple)
                if _is_plausible_person_name(txt) and i + 1 < len(blocks):
                    nxt_board = blocks[i + 1][1].strip()
                    if re.fullmatch(r"executive\s+chair(?:man|person)?", nxt_board, flags=re.I):
                        k = normalize_exec_key(txt)
                        found.setdefault(k, {"name": txt.strip(), "title": nxt_board})
                continue

        if not _is_plausible_person_name(txt):
            continue
        if i + 1 >= len(blocks):
            break
        nxt = blocks[i + 1][1]
        if nxt.strip().lower() == "founder":
            continue
        if not _is_plausible_internal_exec_title(nxt):
            continue
        # Structural check: drop outside directors whose card carries a separate external employer block
        if i + 2 < len(blocks) and _looks_like_outside_employer_block(blocks[i + 2][0], blocks[i + 2][1], company_name):
            continue
        k = normalize_exec_key(txt)
        found.setdefault(k, {"name": txt.strip(), "title": nxt.strip()[:95]})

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


def fetch_leadership_page(
    url: str,
    company_name: str | None = None,
) -> tuple[str, int | None, list[dict[str, str]], str | None]:
    """Fetch a corporate leadership URL politely and classify HTTP/parse status honestly."""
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
        # Report HTTP 401/403/429 honestly as access_denied (do not assume bot-block on plain 403)
        status = "access_denied" if code in (401, 403, 429) else "http_error"
        return status, code, [], None
    except Exception:
        return "http_error", None, [], None

    if BOT_INTERSTITIAL_RE.search(body[:12000]):
        return "bot_challenge", http_status, [], None

    execs = extract_executives_from_html(body, company_name=company_name)
    if len(execs) < 3:
        return "unparsed_or_js", http_status, [], None

    canonical = json.dumps(execs, sort_keys=True, ensure_ascii=False)
    chash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return "live", http_status, execs, chash


def run_leadership_page_snapshots(
    roster_arg: str | None = None,
    export: bool = True,
    force_overwrite_today: bool = False,
) -> None:
    ctx = resolve_roster(roster_arg)
    conn = sqlite3.connect(ctx.db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    today_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    now_iso = datetime.now(timezone.utc).isoformat()
    counts = {
        "live": 0,
        "unparsed_or_js": 0,
        "partial_parse": 0,
        "access_denied": 0,
        "bot_challenge": 0,
        "http_error": 0,
        "kept_existing": 0,
    }

    print(f"Snapshotting corporate /leadership pages for {len(ctx.companies)} companies ({today_iso})...")
    for comp in ctx.companies:
        cid = comp["id"]
        url = LEADERSHIP_PAGE_URLS.get(cid)
        if not url:
            continue

        # Append-only guard: never silently overwrite an existing locked snapshot for today unless explicitly forced
        existing_today = conn.execute(
            "SELECT id, status, executive_count FROM leadership_page_snapshots WHERE company_id = ? AND snapshot_date = ?",
            (cid, today_iso),
        ).fetchone()
        if existing_today is not None and not force_overwrite_today:
            counts["kept_existing"] += 1
            print(f"  → [{comp['ticker']:5s}] LOCKED ({existing_today['status']}, {existing_today['executive_count']} execs) | {today_iso} already stored")
            continue

        status, http_code, execs, chash = fetch_leadership_page(url, company_name=comp.get("name"))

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
            # Partial-load mass-drop guard: suppress false mass removals if >= 60% of a >= 8 roster vanished at once (e.g. 8 -> 3)
            if len(prior_execs) >= 8 and (len(execs) / len(prior_execs)) <= 0.4:
                status = "partial_parse"
                execs = []
                chash = None
            else:
                added, removed, title_changed = diff_leadership_snapshots(prior_execs, execs)

        counts[status] = counts.get(status, 0) + 1

        if existing_today is not None and force_overwrite_today:
            conn.execute(
                """
                UPDATE leadership_page_snapshots SET
                    source_url=?, status=?, http_status=?, content_hash=?,
                    executive_count=?, executives_json=?, added_json=?, removed_json=?,
                    title_changed_json=?, prior_snapshot_date=?, fetched_at=?
                WHERE id=?
                """,
                (
                    url, status, http_code, chash, len(execs), json.dumps(execs),
                    json.dumps(added), json.dumps(removed), json.dumps(title_changed),
                    prior_date, now_iso, existing_today["id"],
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO leadership_page_snapshots (
                    company_id, snapshot_date, source_url, status, http_status, content_hash,
                    executive_count, executives_json, added_json, removed_json, title_changed_json,
                    prior_snapshot_date, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid, today_iso, url, status, http_code, chash,
                    len(execs), json.dumps(execs), json.dumps(added), json.dumps(removed),
                    json.dumps(title_changed), prior_date, now_iso,
                ),
            )
        tag = f"LIVE ({len(execs):2d} execs)" if status == "live" else f"{status.upper()} (HTTP {http_code or 'err'})"
        diff_txt = f" | +{len(added)}/-{len(removed)} vs {prior_date}" if prior_date else " | T0 baseline"
        print(f"  → [{comp['ticker']:5s}] {tag:22s}{diff_txt if status=='live' else ''} | {url}")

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
        f"live={counts['live']}, unparsed_or_js={counts['unparsed_or_js']}, "
        f"partial_parse={counts['partial_parse']}, access_denied={counts['access_denied']}, "
        f"bot_challenge={counts['bot_challenge']}, http_error={counts['http_error']}."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Capture append-only weekly corporate /leadership page snapshots.")
    parser.add_argument("--roster", default=None, help="Optional client roster JSON path")
    parser.add_argument("--force-overwrite-today", action="store_true", help="Explicitly refresh today's baseline snapshot")
    args = parser.parse_args()
    run_leadership_page_snapshots(roster_arg=args.roster, force_overwrite_today=args.force_overwrite_today)
