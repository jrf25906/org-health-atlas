#!/usr/bin/env python3
"""
Org-Health Atlas — Cached Structured-LLM Item 5.02 Extractor

Replaces brittle regex classification on unstructured SEC Form 8-K Item 5.02 legal prose
with a grounded, cached structured-JSON extractor (using `claude -p --model sonnet`,
batched 15 filings per call and cached permanently per SEC accession number in
`data/cache_8k_llm/{accession}.json`).

Handles dual-event filings cleanly (e.g., Starbucks firing Laxman Narasimhan AND hiring
Brian Niccol in the same 8-K; Lucid CEO Peter Rawlinson resigning AND Marc Winterhoff
appointed Interim CEO), excludes offer-letter hypotheticals and division-only titles, and
grounds every extracted person against the actual primary filing text.
"""

from __future__ import annotations

import json
import re
import subprocess
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE_LLM = ROOT / "data" / "cache_8k_llm"

SYSTEM_PROMPT = """You are a meticulous SEC Form 8-K Item 5.02 auditor.
For each filing in the JSON input array, extract ONLY explicitly asserted executive/director departures and appointments from the Item 5.02 text.

CRITICAL RULES:
1. DUAL-EVENT FILINGS: If one filing discloses BOTH a departure (e.g., CEO terminated or resigning) AND a new hire/appointment (e.g., new CEO appointed), output BOTH in `departures` and `appointments`.
2. IGNORE HYPOTHETICALS & BOILERPLATE: Do NOT treat severance clauses ("if terminated without cause", "resigns for good reason"), director election boilerplate ("subject to earlier resignation or removal"), equity award vesting terms ("termination of waiting period"), or 401(k)/retirement plan amendments as actual departures.
3. DISTINGUISH COMPANY CEO vs DIVISION CEO: Set `is_company_ceo: true` ONLY for the parent/registrant company's Chief Executive Officer—NOT a division/brand CEO (e.g., Old Navy CEO) and NOT an advisor to the CEO.
4. DISTINGUISH BOARD-ONLY vs OFFICER: Set `is_board_only: true` if the person is ONLY a non-executive Board Director (not an officer like CEO/CFO/COO/EVP/SVP/CAO/GC/President).
5. DISTINGUISH INVOLUNTARY vs RETIREMENT & STEP-DOWNS: Set `is_involuntary: true` if terminated, removed, separated without cause, or stepping down immediately under pressure. Set `is_retirement_only: true` for planned retirements or choosing not to stand for re-election to the Board. If an executive steps down from a C-suite role (e.g., CFO transitioning to a non-C-suite/advisory role, or COO retiring), DO record that as a departure from their executive role. Set `is_disagreement: true` ONLY if the filing explicitly discloses a disagreement with the company on operations, policies, or practices (NEVER if it says "not the result of any disagreement").
6. VERBATIM GROUNDING: Every `person` must be explicitly named in the text, and `verbatim_quote` must be an exact short sentence (<= 300 chars) copied from the filing text proving the event.
7. ROUTINE COMP / EQUITY ONLY: If there are NO actual departures and NO officer/director appointments (pure equity plan amendment, bonus plan, salary adjustment, or shareholder vote), leave `departures: []`, `appointments: []`, and set `is_routine_comp_only: true`.
8. INTERIM HANDOFFS & BOARD TITLE ROTATIONS ARE NOT DEPARTURES: Do NOT record an Interim or Acting officer (e.g., Interim CEO / Interim CFO) as a departure when they simply conclude interim service upon the permanent hire starting and return to a regular role or promotion. Similarly, do NOT record a Board Chair rotating to Lead Independent Director while remaining on the Board as a departure.

Return ONLY a valid JSON array (no markdown fences, no commentary) with one object per input filing:
[
  {
    "accession": "string",
    "departures": [
      {
        "person": "Full Name",
        "role": "Exact Title",
        "is_company_ceo": false,
        "is_c_suite": false,
        "is_board_only": false,
        "is_involuntary": false,
        "is_retirement_only": false,
        "is_disagreement": false,
        "verbatim_quote": "Exact sentence from filing"
      }
    ],
    "appointments": [
      {
        "person": "Full Name",
        "role": "Exact Title",
        "is_c_suite": false,
        "verbatim_quote": "Exact sentence from filing"
      }
    ],
    "is_routine_comp_only": false,
    "rationale": "One short sentence explaining the classification."
  }
]"""


def cache_path(accession: str) -> Path:
    CACHE_LLM.mkdir(parents=True, exist_ok=True)
    return CACHE_LLM / f"{accession.replace('-', '')}.json"


def load_cached_classification(accession: str) -> dict | None:
    p = cache_path(accession)
    if p.exists() and p.stat().st_size > 10:
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return None
    return None


def normalize_for_grounding(s: str) -> str:
    """Normalize curly apostrophes, quotes, and Unicode accents so O’Neill / Nuñez match cleanly."""
    s = s.replace("\u2019", "'").replace("\u2018", "'").replace("\u02bc", "'").replace("`", "'")
    s = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def ground_person_in_text(person: str, text: str) -> bool:
    """Deterministic anti-hallucination check: person's surname must literally appear in the 8-K text."""
    norm_person = normalize_for_grounding(person)
    norm_text = normalize_for_grounding(text)
    parts = [re.sub(r"[^a-zA-Z\-']", "", w) for w in norm_person.split()]
    parts = [w for w in parts if len(w) >= 2 and w.lower() not in ("jr", "sr", "ii", "iii", "dr", "mr", "ms")]
    if not parts:
        return False
    surname = parts[-1]
    return bool(re.search(rf"\b{re.escape(surname)}\b", norm_text, flags=re.I))


def pick_grounded_sentence(person: str, llm_quote: str, text: str) -> str:
    """Ensure the displayed quote is clean, concise, and grounded in the primary filing."""
    norm_text_low = normalize_for_grounding(text).lower()
    if llm_quote and len(llm_quote.strip()) >= 35:
        q = re.sub(r"\s+", " ", llm_quote).strip()
        # Verify at least 60% of content words appear in the actual filing text
        words = [w.lower() for w in re.findall(r"[a-zA-Z]{4,}", normalize_for_grounding(q))]
        if words:
            overlap = sum(1 for w in words if w in norm_text_low) / len(words)
            if overlap >= 0.6:
                return q[:419].rsplit(" ", 1)[0] + "…" if len(q) > 420 else q

    # Fallback: extract actual sentence mentioning person's surname from filing
    parts = [re.sub(r"[^a-zA-Z\-']", "", w) for w in normalize_for_grounding(person).split() if len(w) >= 3]
    surname = parts[-1] if parts else ""
    if surname:
        for sent in re.split(r"(?<=[.!?])\s+|\n+", text):
            s = re.sub(r"\s+", " ", sent).strip()
            if 40 <= len(s) <= 440 and re.search(rf"\b{re.escape(surname)}\b", normalize_for_grounding(s), flags=re.I):
                return s
    return re.sub(r"\s+", " ", text[:320]).strip()


def classify_batch_with_llm(batch: list[dict]) -> dict[str, dict]:
    """
    Classify a batch of Item 5.02 filings (up to 15) in one structured call to `claude -p --model sonnet`.
    Returns mapping accession -> validated classification dict.
    """
    payload = [
        {
            "accession": b["accession"],
            "company": b["company_name"],
            "report_date": b["report_date"],
            "text": b["section_text"][:14000],
        }
        for b in batch
    ]
    user_prompt = (
        f"{SYSTEM_PROMPT}\n\n"
        f"Classify these {len(payload)} SEC Form 8-K Item 5.02 filings:\n"
        f"{json.dumps(payload, ensure_ascii=False)}"
    )
    res = subprocess.run(
        ["claude", "-p", "--model", "sonnet", "--tools", ""],
        input=user_prompt,
        capture_output=True,
        text=True,
        timeout=150,
    )
    if res.returncode != 0:
        raise RuntimeError(f"claude batch failed (code {res.returncode}): {res.stderr[:250]}")

    raw_out = res.stdout.strip()
    # Extract JSON array even if wrapped in code fences
    m = re.search(r"\[\s*\{.*\}\s*\]", raw_out, flags=re.S)
    if not m:
        raise RuntimeError(f"Could not parse JSON array from LLM output: {raw_out[:250]}")
    parsed = json.loads(m.group(0))

    text_by_acc = {b["accession"]: b["section_text"] for b in batch}
    results: dict[str, dict] = {}
    for entry in parsed:
        acc = str(entry.get("accession", "")).strip()
        if acc not in text_by_acc:
            continue
        sec_text = text_by_acc[acc]

        valid_deps = []
        for d in entry.get("departures") or []:
            person = str(d.get("person", "")).strip()
            if not person or not ground_person_in_text(person, sec_text):
                continue
            valid_deps.append(
                {
                    "person": person,
                    "role": str(d.get("role", "Executive / Director")).strip()[:90],
                    "is_company_ceo": bool(d.get("is_company_ceo")),
                    "is_c_suite": bool(d.get("is_c_suite")),
                    "is_board_only": bool(d.get("is_board_only")),
                    "is_involuntary": bool(d.get("is_involuntary")),
                    "is_retirement_only": bool(d.get("is_retirement_only")),
                    "is_disagreement": bool(d.get("is_disagreement")),
                    "verbatim_quote": pick_grounded_sentence(person, str(d.get("verbatim_quote", "")), sec_text),
                }
            )

        valid_apps = []
        for a in entry.get("appointments") or []:
            person = str(a.get("person", "")).strip()
            if not person or not ground_person_in_text(person, sec_text):
                continue
            valid_apps.append(
                {
                    "person": person,
                    "role": str(a.get("role", "Officer / Director")).strip()[:90],
                    "is_c_suite": bool(a.get("is_c_suite")),
                    "verbatim_quote": pick_grounded_sentence(person, str(a.get("verbatim_quote", "")), sec_text),
                }
            )

        clean_obj = {
            "accession": acc,
            "departures": valid_deps,
            "appointments": valid_apps,
            "is_routine_comp_only": bool(entry.get("is_routine_comp_only")) and not valid_deps and not valid_apps,
            "rationale": str(entry.get("rationale", "")).strip()[:280],
            "classifier": "llm_sonnet_grounded_v1",
        }
        cache_path(acc).write_text(json.dumps(clean_obj, indent=2), encoding="utf-8")
        results[acc] = clean_obj

    return results


def ensure_all_502_classified(pending: list[dict], batch_size: int = 14) -> dict[str, dict]:
    """Load cached classifications and batch-classify only uncached Item 5.02 filings."""
    resolved: dict[str, dict] = {}
    missing: list[dict] = []

    for item in pending:
        cached = load_cached_classification(item["accession"])
        if cached is not None:
            resolved[item["accession"]] = cached
        else:
            missing.append(item)

    if not missing:
        return resolved

    print(f"  → Classifying {len(missing)} uncached Item 5.02 filings in batches of {batch_size} (cached permanently by accession)...")
    for i in range(0, len(missing), batch_size):
        chunk = missing[i : i + batch_size]
        bnum = (i // batch_size) + 1
        btot = (len(missing) + batch_size - 1) // batch_size
        print(f"     Batch {bnum}/{btot} ({len(chunk)} filings)...")
        try:
            batch_res = classify_batch_with_llm(chunk)
            resolved.update(batch_res)
        except Exception as exc:
            print(f"     [WARN] Batch {bnum} failed ({exc}); retrying in halves...")
            mid = max(1, len(chunk) // 2)
            for sub in (chunk[:mid], chunk[mid:]):
                if not sub:
                    continue
                try:
                    resolved.update(classify_batch_with_llm(sub))
                except Exception as exc2:
                    print(f"     [ERR] Sub-batch failed: {exc2}")
    return resolved
