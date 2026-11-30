#!/usr/bin/env python3
"""
Org-Health Atlas — Phase B (Layer 2): Live ATS Hiring Velocity & RTO Mix Collector

Connects to verified public company career JSON endpoints (Workday CXS, Eightfold PCSX,
Amazon Jobs, Oracle Recruiting Cloud, Jibe) to capture timestamped hiring snapshots:
  - Total live open requisitions
  - Remote / Hybrid / On-Site % mix (RTO leading indicator)
  - AI / ML role share %
  - Sample active postings with direct URLs

Stores every snapshot in SQLite `ats_snapshots` (compounding day-over-day velocity)
and updates `web/public/data/atlas.json` cleanly via `rebuild_atlas_json`.
"""

from __future__ import annotations

import json
import re
import sqlite3
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from ingest_warn import rebuild_atlas_json

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "atlas.db"
SCHEMA_PATH = ROOT / "pipeline" / "schema.sql"

USER_AGENT = "OrgHealthAtlas/0.1 (research@orghealthatlas.local)"

AI_ROLE_RE = re.compile(
    r"\b(?:artificial\s+intelligence|machine\s+learning|\bai\b|\bml\b|\bllm\b|genai|generative\s+ai|"
    r"data\s+scien\w*|applied\s+scien\w*|deep\s+learning|computer\s+vision|autonomy|autonomous)\b",
    flags=re.I,
)


def http_json(url: str, body: dict | None = None, timeout: int = 15) -> dict:
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    data = None
    method = "GET"
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
        method = "POST"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


def classify_mode(text: str) -> str:
    """
    Honest workplace-mode classifier: only labels 'onsite' when the ATS explicitly tags
    on-site/in-office/store/plant work—otherwise marks 'untagged' so missing API tags
    are never misrepresented as '100% on-site'.
    """
    low = text.lower()
    if any(k in low for k in ["remote", "virtual", "work from home", "telecommute", "anywhere"]):
        if "hybrid" in low:
            return "hybrid"
        return "remote"
    if any(k in low for k in ["hybrid", "flexible", "flex"]):
        return "hybrid"
    if any(k in low for k in ["on-site", "onsite", "in-office", "in office", "in-person", "store manager", "barista", "warehouse", "fulfillment", "technician", "manufacturing", "plant", "retail", "distribution"]):
        return "onsite"
    return "untagged"


def summarize_jobs(
    company_id: str,
    provider: str,
    source_url: str,
    total_open: int,
    jobs: list[dict],
) -> dict:
    sampled = len(jobs)
    modes = {"remote": 0, "hybrid": 0, "onsite": 0, "untagged": 0}
    ai_count = 0
    for j in jobs:
        mode = j.get("mode") or classify_mode(f"{j.get('title','')} {j.get('location','')} {j.get('work_mode','')}")
        modes[mode if mode in modes else "untagged"] += 1
        if AI_ROLE_RE.search(j.get("title", "")):
            ai_count += 1

    denom = max(1, sampled)
    return {
        "company_id": company_id,
        "ats_provider": provider,
        "source_url": source_url,
        "total_open_roles": int(total_open),
        "sampled_roles": sampled,
        "remote_pct": round((modes["remote"] / denom) * 100.0, 1),
        "hybrid_pct": round((modes["hybrid"] / denom) * 100.0, 1),
        "onsite_pct": round((modes["onsite"] / denom) * 100.0, 1),
        "ai_role_pct": round((ai_count / denom) * 100.0, 1),
        "sample_titles": [
            {"title": j["title"], "location": j.get("location", ""), "mode": j.get("mode", "untagged")}
            for j in jobs[:6]
        ],
        "status": "live",
    }


def fetch_workday(company_id: str, tenant: str, host: str, site: str, public_url: str) -> dict:
    endpoint = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    jobs: list[dict] = []
    total = 0
    for offset in (0, 20, 40):
        data = http_json(endpoint, {"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": ""})
        if offset == 0:
            total = int(data.get("total", 0))
        postings = data.get("jobPostings") or []
        for p in postings:
            title = p.get("title", "")
            loc = p.get("locationsText", "")
            rtype = p.get("remoteType", "") or ""
            mode = classify_mode(f"{rtype} {loc} {title}")
            jobs.append({"title": title, "location": loc, "work_mode": rtype, "mode": mode})
        if len(postings) < 20:
            break
    return summarize_jobs(company_id, "Workday CXS", public_url, total, jobs)


def fetch_eightfold(company_id: str, domain: str, base_host: str, public_url: str) -> dict:
    jobs: list[dict] = []
    total = 0
    for start in (0, 10, 20, 30, 40):
        url = f"https://{base_host}/api/pcsx/search?domain={domain}&query=&location=&start={start}"
        data = http_json(url)
        inner = data.get("data") or {}
        if start == 0:
            total = int(inner.get("count", 0))
        positions = inner.get("positions") or []
        for p in positions:
            title = p.get("name", "")
            locs = p.get("locations") or []
            loc_str = locs[0] if locs else ""
            wlo = str(p.get("workLocationOption", "") or "")
            mode = classify_mode(f"{wlo} {loc_str} {title}")
            jobs.append({"title": title, "location": loc_str, "work_mode": wlo, "mode": mode})
        if len(positions) < 10:
            break
    return summarize_jobs(company_id, "Eightfold PCSX", public_url, total, jobs)


def fetch_amazon() -> dict:
    url = "https://www.amazon.jobs/en/search.json?result_limit=50&offset=0"
    data = http_json(url)
    total = int(data.get("hits", 0))
    jobs = []
    for p in data.get("jobs") or []:
        title = p.get("title", "")
        loc = p.get("normalized_location") or p.get("location") or ""
        # Amazon tags remote jobs in location or optional fields
        mode = classify_mode(f"{loc} {title}")
        jobs.append({"title": title, "location": loc, "mode": mode})
    return summarize_jobs("amzn", "Amazon Jobs API", "https://www.amazon.jobs/en/", total, jobs)


def fetch_ford() -> dict:
    url = (
        "https://efds.fa.em5.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
        "?onlyData=true&expand=requisitionList.secondaryLocations"
        "&finder=findReqs;siteNumber=CX_1,limit=50,offset=0"
    )
    data = http_json(url)
    item0 = (data.get("items") or [{}])[0]
    total = int(item0.get("TotalJobsCount", 0))
    reqs = item0.get("requisitionList") or []
    jobs = []
    for r in reqs:
        title = r.get("Title", "")
        loc = r.get("PrimaryLocation", "") or ""
        wtype = str(r.get("WorkplaceType", "") or "")
        mode = classify_mode(f"{wtype} {loc} {title}")
        jobs.append({"title": title, "location": loc, "work_mode": wtype, "mode": mode})
    return summarize_jobs("f", "Oracle Recruiting", "https://efds.fa.em5.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/requisitions", total, jobs)


def fetch_rivian() -> dict:
    jobs = []
    total = 0
    for page in (1, 2, 3):
        data = http_json(f"https://careers.rivian.com/api/jobs?page={page}&limit=20")
        if page == 1:
            total = int(data.get("totalCount") or data.get("count") or 0)
        batch = data.get("jobs") or []
        for entry in batch:
            d = entry.get("data") or entry
            title = d.get("title", "")
            loc = d.get("full_location") or d.get("short_location") or d.get("city") or ""
            loc_type = str(d.get("location_type") or "")
            mode = classify_mode(f"{loc_type} {loc} {title}")
            jobs.append({"title": title, "location": loc, "work_mode": loc_type, "mode": mode})
        if len(batch) < 20:
            break
    if total == 0:
        total = len(jobs)
    return summarize_jobs("rivn", "Rivian Jibe API", "https://careers.rivian.com/careers-home/jobs", total, jobs)


def fetch_greenhouse(company_id: str, board_token: str, public_url: str) -> dict:
    data = http_json(f"https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs")
    raw_jobs = data.get("jobs") or []
    total = len(raw_jobs)
    jobs = []
    for j in raw_jobs[:60]:
        title = j.get("title", "")
        loc = (j.get("location") or {}).get("name", "")
        mode = classify_mode(f"{loc} {title}")
        jobs.append({"title": title, "location": loc, "mode": mode})
    return summarize_jobs(company_id, "Greenhouse API", public_url, total, jobs)


def fetch_netflix() -> dict:
    jobs = []
    total = 0
    for start in (0, 20, 40):
        data = http_json(f"https://explore.jobs.netflix.net/api/apply/v2/jobs?domain=netflix.com&start={start}&num=20")
        if start == 0:
            total = int(data.get("count", 0))
        positions = data.get("positions") or []
        for p in positions:
            title = p.get("name", "")
            loc = p.get("location") or ""
            wlo = str(p.get("work_location_option") or "")
            mode = classify_mode(f"{wlo} {loc} {title}")
            jobs.append({"title": title, "location": loc, "work_mode": wlo, "mode": mode})
        if len(positions) < 20:
            break
    return summarize_jobs("nflx", "Netflix Eightfold", "https://explore.jobs.netflix.net/careers", total, jobs)


CONNECTORS = [
    ("amzn", fetch_amazon),
    ("msft", lambda: fetch_eightfold("msft", "microsoft.com", "apply.careers.microsoft.com", "https://apply.careers.microsoft.com/careers")),
    ("nvda", lambda: fetch_workday("nvda", "nvidia", "nvidia.wd5.myworkdayjobs.com", "NVIDIAExternalCareerSite", "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite")),
    ("crm", lambda: fetch_workday("crm", "salesforce", "salesforce.wd12.myworkdayjobs.com", "External_Career_Site", "https://salesforce.wd12.myworkdayjobs.com/External_Career_Site")),
    ("adbe", lambda: fetch_workday("adbe", "adobe", "adobe.wd5.myworkdayjobs.com", "external_experienced", "https://adobe.wd5.myworkdayjobs.com/external_experienced")),
    ("nflx", fetch_netflix),
    ("sbux", lambda: fetch_eightfold("sbux", "starbucks.com", "apply.starbucks.com", "https://apply.starbucks.com/careers")),
    ("nke", lambda: fetch_workday("nke", "nike", "nike.wd1.myworkdayjobs.com", "nke", "https://nike.wd1.myworkdayjobs.com/nke")),
    ("tgt", lambda: fetch_workday("tgt", "target", "target.wd5.myworkdayjobs.com", "targetcareers", "https://target.wd5.myworkdayjobs.com/targetcareers")),
    ("vfc", lambda: fetch_workday("vfc", "vfc", "vfc.wd5.myworkdayjobs.com", "vfc_careers", "https://vfc.wd5.myworkdayjobs.com/vfc_careers")),
    ("gm", lambda: fetch_workday("gm", "generalmotors", "generalmotors.wd5.myworkdayjobs.com", "Careers_GM", "https://generalmotors.wd5.myworkdayjobs.com/Careers_GM")),
    ("f", fetch_ford),
    ("rivn", fetch_rivian),
    ("lcid", lambda: fetch_greenhouse("lcid", "lucidmotors", "https://lucidmotors.com/careers")),
]


def run_ats_ingestion() -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    now_iso = datetime.now(timezone.utc).isoformat()
    # Ensure classifier_version column exists on legacy DBs and purge pre-v2 snapshots lacking 'untagged' tracking
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(ats_snapshots)").fetchall()}
    if "classifier_version" not in cols:
        conn.execute("ALTER TABLE ats_snapshots ADD COLUMN classifier_version INTEGER NOT NULL DEFAULT 1")
    conn.execute("DELETE FROM ats_snapshots WHERE classifier_version < 2")
    print(f"Pulling live ATS Hiring & RTO snapshots across {len(CONNECTORS)} verified public career endpoints...")

    ok = 0
    for cid, fn in CONNECTORS:
        try:
            snap = fn()
            conn.execute(
                """
                INSERT INTO ats_snapshots (
                    company_id, captured_at, ats_provider, source_url,
                    total_open_roles, sampled_roles, remote_pct, hybrid_pct, onsite_pct,
                    ai_role_pct, sample_titles_json, status, classifier_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 2)
                """,
                (
                    cid,
                    now_iso,
                    snap["ats_provider"],
                    snap["source_url"],
                    snap["total_open_roles"],
                    snap["sampled_roles"],
                    snap["remote_pct"],
                    snap["hybrid_pct"],
                    snap["onsite_pct"],
                    snap["ai_role_pct"],
                    json.dumps(snap["sample_titles"]),
                    snap["status"],
                ),
            )
            conn.execute(
                "UPDATE companies SET ats_provider = ?, ats_slug = ? WHERE id = ?",
                (snap["ats_provider"], snap["source_url"], cid),
            )
            ok += 1
            print(
                f"  ✓ [{cid.upper():4s}] {snap['ats_provider']:18s} | Open: {snap['total_open_roles']:6,d} "
                f"| On-site: {snap['onsite_pct']:5.1f}% | Hybrid: {snap['hybrid_pct']:4.1f}% | Remote: {snap['remote_pct']:4.1f}% "
                f"| AI Roles: {snap['ai_role_pct']:4.1f}%"
            )
        except Exception as exc:
            print(f"  [WARN] [{cid.upper():4s}] ATS fetch failed: {exc}")

    conn.commit()
    rebuild_atlas_json(conn)
    conn.close()
    print(f"\n✓ Captured {ok} live ATS hiring/RTO snapshots and refreshed atlas.json.")


if __name__ == "__main__":
    run_ats_ingestion()
