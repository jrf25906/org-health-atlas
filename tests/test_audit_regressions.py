#!/usr/bin/env python3
"""
Regression test suite locking every P0/P1 finding from the Fable 5.2 & GPT 6.2 Astra
adversarial reviews—both unit parser guards and live exported `atlas.json` invariants.
"""

from __future__ import annotations

from datetime import date
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))

from classify_8k_llm import ground_person_in_text
from detect_contradictions import detect_company_contradictions
from generate_debates import (
    ALLOWED_TAXONOMIES,
    FORBIDDEN_UNGROUNDED_RE,
    WARN_UNIT_CONFUSION_RE,
    build_fact_dossier,
    check_numeric_grounding,
    persist_debates_safely,
    validate_debate_entry,
)
from ingest_ats import classify_mode
from sync_editorial_notes import sync_editorial_notes
from ingest_form4 import is_issuer_or_entity_owner, parse_form4_xml
from ingest_human_capital import build_rhetoric_headline, count_themes
from ingest_nlrb import parse_nlrb_cases
from ingest_proxy import audit_bonus_modifiers, extract_pay_ratio_section
from ingest_sec import (
    compute_company_metrics,
    events_from_llm_502,
    extract_role_hints,
    normalize_person_key,
    skeptic_classify_8k,
)
from ingest_warn import dedupe_raw_notices, match_company
from export_board_dossier import render_board_dossier_html, safe_url
from generate_dispatch import build_dispatch_packet, run_dispatch_generation, validate_dispatch_entry
from ingest_dol_lca import annualize_wage, match_dol_employer
from ingest_leadership_pages import diff_leadership_snapshots, extract_executives_from_html
from roster_config import resolve_roster
from run_weekly_refresh import compute_atlas_diff


class ParserRegressionTests(unittest.TestCase):
    def test_tesla_multi_million_pay_ratio_not_truncated(self) -> None:
        lines = [
            "Header " * 3,
        ] * 65 + [
            "CEO Pay Ratio",
            "For 2025, the median of the annual total compensation of all employees was $45,811.",
            "The annual total compensation of our CEO was $115,544,619,614.",
            "Based on this information, the ratio of the annual total compensation of our CEO to the median employee was 2,522,203:1.",
        ]
        res = extract_pay_ratio_section(lines)
        self.assertEqual(res["ratio"], 2522203)
        self.assertEqual(res["median_pay"], 45811)

    def test_ceo_pay_never_back_computed_or_equal_to_median(self) -> None:
        lines = ["Pad"] * 65 + [
            "CEO Pay Ratio",
            "The median employee annual total compensation was $145,582. The ratio was 102 to 1.",
        ]
        res = extract_pay_ratio_section(lines)
        self.assertEqual(res["ratio"], 102)
        self.assertEqual(res["median_pay"], 145582)
        self.assertIsNone(res["ceo_pay"])

    def test_bonus_modifier_rejects_generic_inclusion_and_inclusive(self) -> None:
        false_positives = [
            "Our median hourly employee pay was $22.79, inclusive of salary and non-equity incentive plan compensation.",
            "The Compensation Committee reviewed and approved this report for inclusion in this Proxy Statement.",
        ]
        status, excerpt = audit_bonus_modifiers(false_positives)
        self.assertEqual(status, "none")
        self.assertIsNone(excerpt)

    def test_lucid_item_507_boilerplate_not_classified_as_departure(self) -> None:
        doc = (
            "Item 5.02 Departure of Directors or Certain Officers; Compensatory Arrangements\n"
            "On June 5, 2026, stockholders approved an amendment to the 2021 Equity Incentive Plan.\n"
            "Item 5.07 Submission of Matters to a Vote of Security Holders\n"
            "Each director nominee was elected to serve until the next annual meeting, subject to earlier resignation or removal.\n"
        )
        evs = skeptic_classify_8k("Lucid Group", ["5.02", "5.07"], doc)
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0]["signal_category"], "comp_governance")
        self.assertEqual(evs[0]["skeptic_status"], "downgraded_routine")

    def test_equity_award_waiting_period_and_retirement_plan_not_departures(self) -> None:
        tsla_award = (
            "Item 5.02 Compensatory Arrangements\n"
            "On August 3, 2025, the Board approved a performance stock option award to the Chief Executive Officer, "
            "vesting upon termination of the waiting period under the HSR Act.\n"
        )
        evs1 = skeptic_classify_8k("Tesla", ["5.02"], tsla_award)
        self.assertEqual(evs1[0]["skeptic_status"], "downgraded_routine")

        ford_plan = (
            "Item 5.02 Compensatory Arrangements\n"
            "The Compensation Committee approved amendments to the Savings and Retirement Plan increasing matching contributions.\n"
        )
        evs2 = skeptic_classify_8k("Ford Motor Co.", ["5.02"], ford_plan)
        self.assertEqual(evs2[0]["skeptic_status"], "downgraded_routine")

    def test_division_ceo_not_tagged_as_parent_ceo(self) -> None:
        roles = extract_role_hints("Richard Dickson announced the departure of the Chief Executive Officer, Old Navy.")
        self.assertNotIn("CEO", roles)

    def test_strict_36m_window_excludes_older_warn_events(self) -> None:
        monthly = [{"month": "2023-12", "turbulence": 0}, {"month": "2026-11", "turbulence": 0}]
        events = [
            {
                "occurred_at": "2023-03-31",
                "signal_category": "layoff_warn",
                "skeptic_status": "verified_turbulence",
                "severity": 88,
                "title": "Old 2023 WARN",
            }
        ]
        m = compute_company_metrics(events, monthly)
        self.assertEqual(m["turbulence_index"], 0)
        self.assertEqual(m["verified_signals_36m"], 0)

    def test_form4_excludes_issuer_and_flags_non_officer_directors(self) -> None:
        self.assertTrue(is_issuer_or_entity_owner("Uber Technologies, Inc.", "Uber Technologies"))
        xml = """<ownershipDocument>
          <aff10b5One>0</aff10b5One>
          <reportingOwner>
            <reportingOwnerId><rptOwnerName>STEVENS MARK A</rptOwnerName></reportingOwnerId>
            <reportingOwnerRelationship><isDirector>1</isDirector><isOfficer>0</isOfficer></reportingOwnerRelationship>
          </reportingOwner>
          <nonDerivativeTable><nonDerivativeTransaction>
            <transactionDate><value>2026-10-01</value></transactionDate>
            <transactionCoding><transactionCode>S</transactionCode></transactionCoding>
            <transactionAmounts>
              <transactionShares><value>100000</value></transactionShares>
              <transactionPricePerShare><value>120.00</value></transactionPricePerShare>
            </transactionAmounts>
          </nonDerivativeTransaction></nonDerivativeTable>
        </ownershipDocument>"""
        txs = parse_form4_xml(xml, "https://sec.gov/test.xml", "2026-10-02", "0001-26-000001", "NVIDIA")
        self.assertEqual(len(txs), 1)
        self.assertFalse(txs[0]["is_officer"])
        self.assertEqual(txs[0]["plan_status"], "discretionary")

    def test_nlrb_location_allows_capital_r_cities(self) -> None:
        sample_html = (
            '<div class="wrapper-div"><h2><a href="/case/05-CA-399001">Starbucks Corporation</a></h2>'
            'Case Number: 05-CA-399001 Date Filed: November 10, 2026 Status: Open '
            'Location: Richmond, VA Region Assigned: Region 05</div>'
        )
        cases = parse_nlrb_cases("sbux", sample_html, set())
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]["location"], "Richmond, VA")

    def test_10k_rhetoric_ignores_stock_equity_and_headcount_drop(self) -> None:
        prior = "We grant equity awards to employees."
        latest = "We grant equity awards to employees."
        themes = count_themes(prior, latest, 100, 100)
        dei = next(t for t in themes if t["key"] == "dei_belonging")
        self.assertEqual(dei["prior"], 0)
        self.assertEqual(dei["latest"], 0)
        score, _ = build_rhetoric_headline("TestCo", themes, hc_delta_pct=-20.0, word_delta_pct=0, dropped_count=4, added_count=4)
        self.assertEqual(score, 0)

    def test_ats_untagged_not_defaulted_to_onsite(self) -> None:
        self.assertEqual(classify_mode("Senior Software Engineer Seattle WA"), "untagged")
        self.assertEqual(classify_mode("Staff ML Engineer Hybrid San Francisco"), "hybrid")
        self.assertEqual(classify_mode("Store Manager Cary NC"), "onsite")

    def test_positive_real_departures_caught(self) -> None:
        cases = [
            ("Microsoft", "Item 5.02\nOn January 22, 2025, Christopher D. Young informed Microsoft Corporation of his decision to resign from the Company. He will cease to serve as Executive Vice President."),
            ("Ford Motor Co.", "Item 5.02\nOn November 17, 2026, Ford Motor Company was notified that John Lawler, Vice Chair, has elected to retire effective January 1, 2027."),
            ("Ford Motor Co.", "Item 5.02\nOn April 15, 2026, Ford Motor Company was notified that J. Douglas Field, Chief EV Officer, has elected to leave the Company next month."),
            ("Netflix", "Item 5.02\nOn April 10, 2026, Reed Hastings informed the Company of his decision to not stand for re-election as a director at the annual meeting."),
        ]
        for co, doc in cases:
            evs = skeptic_classify_8k(co, ["5.02"], doc)
            self.assertEqual(evs[0]["signal_category"], "exec_departure", f"Missed real departure for {co}")

    def test_negative_offer_letter_and_advisor_to_ceo(self) -> None:
        niccol = (
            "Item 5.02\nOn August 13, 2024, Starbucks announced that the Board approved the appointment of Brian Niccol as Chief Executive Officer.\n"
            "If Mr. Niccol's employment is terminated without cause or he resigns for good reason, he will receive severance benefits.\n"
        )
        evs = skeptic_classify_8k("Starbucks", ["5.02"], niccol)
        self.assertNotEqual(evs[0]["signal_category"], "exec_departure")

        roles = extract_role_hints("Srini Tallapragada decided to step down as President and will transition to Special Advisor to the Chief Executive Officer.")
        self.assertNotIn("CEO", roles)
        self.assertIn("President", roles)

    def test_form4_excludes_mandatory_tax_withholding_sell_to_cover(self) -> None:
        xml = """<ownershipDocument>
          <aff10b5One>0</aff10b5One>
          <reportingOwner>
            <reportingOwnerId><rptOwnerName>TANEJA VAIBHAV</rptOwnerName></reportingOwnerId>
            <reportingOwnerRelationship><isOfficer>1</isOfficer><officerTitle>Chief Financial Officer</officerTitle></reportingOwnerRelationship>
          </reportingOwner>
          <nonDerivativeTable><nonDerivativeTransaction>
            <transactionDate><value>2026-09-05</value></transactionDate>
            <transactionCoding><transactionCode>S</transactionCode></transactionCoding>
            <transactionAmounts>
              <transactionShares><value>5000</value></transactionShares>
              <transactionPricePerShare><value>250.00</value></transactionPricePerShare>
            </transactionAmounts>
            <footnoteId id="F1"/>
          </nonDerivativeTransaction></nonDerivativeTable>
          <footnotes><footnote id="F1">Shares automatically sold by the issuer to satisfy tax withholding obligations upon RSU vesting.</footnote></footnotes>
        </ownershipDocument>"""
        txs = parse_form4_xml(xml, "https://sec.gov/f4.xml", "2026-09-07", "0001-26-000002", "Tesla")
        self.assertEqual(txs[0]["plan_status"], "tax_withholding")

    def test_warn_entity_matching_and_contractor_exclusion(self) -> None:
        self.assertIsNone(match_company("ABM General Services, Inc. at FAT 1 Amazon"))
        self.assertIsNone(match_company("Command Security Service LP at Google/Bayview"))
        self.assertIsNone(match_company("TRIGO (Tesla)"))
        self.assertIsNone(match_company("Accelore Group-Amazon Logistics"))
        self.assertEqual(match_company("Amazon LAX22"), "amzn")
        self.assertEqual(match_company("Amazon - MAF1 facility"), "amzn")
        self.assertEqual(match_company("Cruise, LLC - 333"), "gm")
        self.assertEqual(match_company("Converse, Inc."), "nke")
        self.assertEqual(match_company("Ford Design Studio"), "f")
        self.assertEqual(match_company("Apple, Inc. - Cupertino"), "aapl")

        # Distinct site addresses sharing company, county, date, and count must NOT be collapsed
        distinct_sites = [
            {"company_id": "tsla", "state": "CA", "notice_date": "2024-04-15", "employer": "Tesla, Inc.", "employees": 5, "location": "Alameda County, CA", "address": "45500 Fremont Blvd"},
            {"company_id": "tsla", "state": "CA", "notice_date": "2024-04-15", "employer": "Tesla, Inc.", "employees": 5, "location": "Alameda County, CA", "address": "901 Page Ave"},
        ]
        self.assertEqual(len(dedupe_raw_notices(distinct_sites)), 2)

    def test_grounding_handles_curly_apostrophes_and_accents(self) -> None:
        self.assertTrue(ground_person_in_text("Heidi O'Neill", "NIKE announced Heidi O\u2019Neill will step down."))
        self.assertTrue(ground_person_in_text("Maria Nunez", "The Board appointed Maria Nu\u00f1ez as SVP."))

    def test_events_from_llm_502_guards(self) -> None:
        # Non-routine filing with empty extraction must be flagged needs_review & unclassified_502, never comp_governance
        empty_non_routine = {"departures": [], "appointments": [], "is_routine_comp_only": False, "rationale": "Executive separation"}
        evs = events_from_llm_502("Nike", ["5.02"], empty_non_routine)
        self.assertEqual(evs[0]["skeptic_status"], "needs_review")
        self.assertEqual(evs[0]["signal_category"], "unclassified_502")

        # Interim handoff must be excluded
        interim = {
            "departures": [{"person": "Gagan Dhingra", "role": "Interim Chief Financial Officer", "is_company_ceo": False, "is_c_suite": True, "is_board_only": False, "is_involuntary": False, "is_retirement_only": False, "verbatim_quote": "Gagan Dhingra will cease serving as Interim Chief Financial Officer and will be promoted to SVP."}],
            "appointments": [{"person": "Taoufiq Boussaid", "role": "Chief Financial Officer", "is_c_suite": True, "verbatim_quote": "Taoufiq Boussaid appointed CFO."}],
            "is_routine_comp_only": False,
        }
        evs2 = events_from_llm_502("Lucid Group", ["5.02"], interim)
        self.assertEqual([e["signal_category"] for e in evs2], ["exec_appointment"])

    def test_form4_footnotes_scoped_per_transaction(self) -> None:
        xml = """<ownershipDocument>
          <aff10b5One>0</aff10b5One>
          <reportingOwner>
            <reportingOwnerId><rptOwnerName>SARANDOS THEODORE</rptOwnerName></reportingOwnerId>
            <reportingOwnerRelationship><isOfficer>1</isOfficer><officerTitle>Co-CEO</officerTitle></reportingOwnerRelationship>
          </reportingOwner>
          <nonDerivativeTable>
            <nonDerivativeTransaction>
              <transactionDate><value>2026-11-04</value></transactionDate>
              <transactionCoding><transactionCode>F</transactionCode></transactionCoding>
              <transactionAmounts><transactionShares><value>100</value></transactionShares><transactionPricePerShare><value>700</value></transactionPricePerShare></transactionAmounts>
              <footnoteId id="F1"/>
            </nonDerivativeTransaction>
            <nonDerivativeTransaction>
              <transactionDate><value>2026-11-04</value></transactionDate>
              <transactionCoding><transactionCode>S</transactionCode></transactionCoding>
              <transactionAmounts><transactionShares><value>1000</value></transactionShares><transactionPricePerShare><value>700</value></transactionPricePerShare></transactionAmounts>
            </nonDerivativeTransaction>
          </nonDerivativeTable>
          <footnotes><footnote id="F1">Shares withheld to satisfy tax withholding obligations.</footnote></footnotes>
        </ownershipDocument>"""
        txs = parse_form4_xml(xml, "https://sec.gov/nflx.xml", "2026-11-05", "0001-26-000099", "Netflix")
        self.assertEqual(len(txs), 1)
        self.assertEqual(txs[0]["plan_status"], "discretionary")

    def test_person_key_normalization_for_dedupe(self) -> None:
        self.assertEqual(normalize_person_key("Brian C. Cornell"), ("b", "cornell"))
        self.assertEqual(normalize_person_key("Brian Cornell"), ("b", "cornell"))
        self.assertEqual(normalize_person_key("Mr. Laxman Narasimhan"), ("l", "narasimhan"))

    def test_stage2_contradictions_and_debate_validators(self) -> None:
        # Clean calm company should emit zero contradictions
        calm = {
            "id": "calm",
            "name": "CalmCo",
            "metrics": {"restructuring_36m": 0, "departures_36m": 0, "turbulence_index": 5, "regime": "Structurally Calm", "warn_workers_36m": 0, "warn_events_36m": 0},
            "events": [],
        }
        self.assertEqual(detect_company_contradictions(calm), [])

        # Silent shrink + insider selling into strain
        strained = {
            "id": "str",
            "name": "StrainCo",
            "metrics": {"restructuring_36m": 0, "departures_36m": 3, "turbulence_index": 55, "regime": "Active Transition", "warn_workers_36m": 1500, "warn_events_36m": 2},
            "events": [{"signal_category": "layoff_warn", "metadata": {"state": "CA"}}],
            "human_capital_diff": {"latest_headcount": 20000, "headcount_delta_pct": -5.0, "themes": []},
            "form4_insider": {"discretionary_sale_usd": 12_000_000, "discretionary_sellers_count": 2, "scheduled_10b5_1_usd": 0},
        }
        codes = {x["code"] for x in detect_company_contradictions(strained)}
        self.assertIn("silent_shrink", codes)
        self.assertIn("insider_divergence", codes)

        # Debate validator MUST reject invalid taxonomy, empty watch metric, unit confusion, or ungrounded claims
        base_ok = {
            "suggested_taxonomy": "Acute Strain",
            "confidence": "high",
            "bull_thesis": "Ok thesis.",
            "bull_points": ["Point a.", "Point b."],
            "bear_thesis": "Bad thesis.",
            "bear_points": ["Point c.", "Point d."],
            "editor_verdict": "Crisp verdict.",
            "key_watch_metric": "Next 10-K headcount vs 36m WARN cadence.",
        }
        with self.assertRaises(ValueError):
            validate_debate_entry({**base_ok, "suggested_taxonomy": "Panic Mode"}, "x", "abc")
        with self.assertRaises(ValueError):
            validate_debate_entry({**base_ok, "key_watch_metric": ""}, "x", "abc")
        with self.assertRaises(ValueError):
            validate_debate_entry({**base_ok, "bear_thesis": "Glassdoor ratings plummeted sharply."}, "x", "abc")
        with self.assertRaises(ValueError):
            validate_debate_entry({**base_ok, "editor_verdict": "Nearly 15,000 WARN notices logged."}, "x", "abc")
        with self.assertRaises(ValueError):
            validate_debate_entry({**base_ok, "bear_thesis": "Labor friction is rising rapidly."}, "x", "abc")
        # Numeric grounding validator MUST reject invented counts like 999 restructurings
        mini_dossier = {"restructuring_8k_205_36m": 3, "warn_workers_36m": 711, "headcount_latest": 9000}
        with self.assertRaises(ValueError):
            validate_debate_entry({**base_ok, "bear_thesis": "Company filed 999 restructurings this year."}, "x", "abc", dossier=mini_dossier)

        # Rule 8 MUST NOT fire on growing/flat headcount or tiny (<30) ATS samples
        growing_ai = {
            "id": "grow",
            "name": "GrowCo",
            "metrics": {"restructuring_36m": 0, "departures_36m": 1, "turbulence_index": 25, "regime": "Measured Shift", "warn_workers_36m": 800, "warn_events_36m": 2},
            "events": [],
            "human_capital_diff": {"latest_headcount": 16000, "headcount_delta_pct": 14.3, "prior_word_count": 500, "latest_word_count": 500, "themes": [{"key": "ai_automation", "prior": 0, "latest": 3}]},
            "ats_pulse": {"status": "live", "total_open_roles": 400, "sampled_roles": 10, "ai_role_pct": 40.0},
        }
        self.assertNotIn("ai_pivot_vs_headcount", {x["code"] for x in detect_company_contradictions(growing_ai)})

        # Rule 4 MUST use normalized per-1,000-word rate (LULU 4->2 as words shrink 870->462 is ~flat rate!)
        flat_rate_dei = {
            "id": "lulu_sim",
            "name": "RateCo",
            "metrics": {"restructuring_36m": 0, "departures_36m": 1, "turbulence_index": 30, "regime": "Measured Shift", "warn_workers_36m": 0, "warn_events_36m": 0},
            "events": [],
            "human_capital_diff": {"prior_fy": "FY2025", "latest_fy": "FY2026", "prior_word_count": 870, "latest_word_count": 462, "themes": [{"key": "dei_belonging", "prior": 4, "latest": 2}]},
            "proxy_governance": {"ceo_pay_ratio_latest": 500},
        }
        self.assertNotIn("rhetoric_retreat", {x["code"] for x in detect_company_contradictions(flat_rate_dei)})

    def test_stage2_partial_debate_refresh_and_empty_notes_safety(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.executescript((ROOT / "pipeline" / "schema.sql").read_text(encoding="utf-8"))
        for cid in ("a", "b"):
            conn.execute(
                "INSERT INTO companies (id, ticker, name, cik, sector, subsector, hq_location) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (cid, cid.upper(), f"Co {cid}", "0000000001", "Tech", "SW", "US"),
            )
        sample_d = {
            "input_hash": "h1",
            "suggested_taxonomy": "Healthy Reset",
            "confidence": "high",
            "bull_thesis": "B",
            "bull_points": ["1", "2"],
            "bear_thesis": "R",
            "bear_points": ["3", "4"],
            "editor_verdict": "V",
            "key_watch_metric": "Watch next 10-K headcount baseline.",
            "model_id": "test",
            "generated_at": "2026-11-30T00:00:00Z",
        }
        # Seed both companies, then run partial update for 'a' only -> 'b' MUST be preserved and return False
        self.assertTrue(persist_debates_safely(conn, {"a": sample_d, "b": sample_d}, {"a", "b"}))
        self.assertFalse(persist_debates_safely(conn, {"a": {**sample_d, "input_hash": "h2"}}, {"a", "b"}))
        rows = {r[0]: r[1] for r in conn.execute("SELECT company_id, input_hash FROM company_debates").fetchall()}
        self.assertEqual(rows, {"a": "h2", "b": "h1"})

        # Editorial notes sync must refuse to wipe SQLite on 0-byte or malformed file, and round-trip valid JSON
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "editorial_notes.json"
            p.write_text(json.dumps({"a": {"taxonomy": "Acute Strain", "conviction": "high", "headline": "Test", "note_body": "Body"}}), encoding="utf-8")
            self.assertEqual(sync_editorial_notes(conn, notes_path=p), 1)
            p.write_text("", encoding="utf-8")
            with self.assertRaises(ValueError):
                sync_editorial_notes(conn, notes_path=p)
            # Unknown typo field ('headlien') MUST raise ValueError and preserve existing note
            p.write_text(json.dumps({"a": {"headlien": "typo"}}), encoding="utf-8")
            with self.assertRaises(ValueError):
                sync_editorial_notes(conn, notes_path=p)
            # Two-phase atomicity: a malformed second entry MUST NOT partially update the first entry in SQLite
            p.write_text(json.dumps({"a": {"taxonomy": "Healthy Reset", "conviction": "high", "headline": "Partial", "note_body": "Should not commit"}, "b": "not-an-object"}), encoding="utf-8")
            with self.assertRaises(ValueError):
                sync_editorial_notes(conn, notes_path=p)
            # Strict field type & null checks: non-string, explicit null, or empty entries MUST reject and preserve all notes
            for bad_entry in (
                {"headline": False},
                {"headline": None},
                {"note_body": 123},
                {"note_body": None},
                {"conviction": False},
                {"conviction": None},
                {"updated_at": False},
                {"updated_at": None},
                {"company_id": None},
                {},
                {"taxonomy": None},
            ):
                p.write_text(json.dumps({"a": {"headline": "Updated"}, "b": bad_entry}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    sync_editorial_notes(conn, notes_path=p)
            row_a = conn.execute("SELECT taxonomy, headline FROM editorial_notes WHERE company_id='a'").fetchone()
            self.assertEqual(row_a, ("Acute Strain", "Test"))
        conn.close()


class LiveAtlasSnapshotInvariants(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.atlas = json.loads((ROOT / "web" / "public" / "data" / "atlas.json").read_text(encoding="utf-8"))
        cls.by_id = {c["id"]: c for c in cls.atlas["companies"]}

    def test_25_companies_and_25_ten_k_diffs(self) -> None:
        self.assertEqual(len(self.atlas["companies"]), 25)
        self.assertEqual(self.atlas["summary"]["ten_k_diffs_analyzed"], 25)

    def test_tesla_pay_ratio_and_median_pay(self) -> None:
        pg = self.by_id["tsla"]["proxy_governance"]
        self.assertEqual(pg["ceo_pay_ratio_latest"], 2522203)
        self.assertEqual(pg["median_worker_pay_latest"], 62786)

    def test_lululemon_not_false_positive_removed(self) -> None:
        lulu_shift = self.by_id["lulu"]["proxy_governance"]["bonus_modifier_shift"]
        self.assertNotEqual(lulu_shift, "removed")

    def test_walmart_has_no_pre_window_warn_events(self) -> None:
        wmt = self.by_id["wmt"]
        win_start = wmt["metrics"]["window_start"]
        for ev in wmt["events"]:
            if ev["signal_category"] == "layoff_warn":
                self.assertGreaterEqual(ev["occurred_at"], win_start)

    def test_six_state_warn_coverage_and_contractor_exclusion(self) -> None:
        self.assertGreaterEqual(self.atlas["summary"]["warn_workers_affected"], 49000)
        states_seen = {
            ev["metadata"].get("state")
            for c in self.atlas["companies"]
            for ev in c["events"]
            if ev["signal_category"] == "layoff_warn"
        }
        for st in ("CA", "WA", "TX", "NY", "MD", "OR"):
            self.assertIn(st, states_seen, f"Expected live WARN coverage for {st}")
        self.assertGreaterEqual(self.by_id["aapl"]["metrics"]["warn_workers_36m"], 900)
        self.assertGreater(self.by_id["aapl"]["metrics"]["turbulence_index"], 0)
        self.assertGreaterEqual(self.by_id["msft"]["metrics"]["warn_workers_36m"], 6000)
        self.assertGreaterEqual(self.by_id["sbux"]["metrics"]["warn_workers_36m"], 2500)
        self.assertGreaterEqual(self.by_id["amzn"]["metrics"]["warn_workers_36m"], 14000)
        self.assertGreaterEqual(self.by_id["gm"]["metrics"]["warn_workers_36m"], 1400)
        self.assertGreaterEqual(self.by_id["nke"]["metrics"]["warn_workers_36m"], 740)
        # Ensure zero ABM / TRIGO / Accelore / Command Security contractors slipped into WARN excerpts
        for c in self.atlas["companies"]:
            for ev in c["events"]:
                if ev["signal_category"] == "layoff_warn":
                    blob = f"{ev.get('raw_excerpt', '')} {ev.get('summary', '')}".lower()
                    self.assertNotIn("abm general services", blob)
                    self.assertNotIn("command security", blob)
                    self.assertNotIn("trigo", blob)
                    self.assertNotIn("accelore", blob)

    def test_live_positive_dual_event_and_negative_8k_classifications(self) -> None:
        def active_events(cid: str, dt: str, cat: str) -> list[dict]:
            return [
                e
                for e in self.by_id[cid]["events"]
                if e["occurred_at"] == dt
                and e["signal_category"] == cat
                and e["skeptic_status"] in ("verified_turbulence", "verified_transition")
            ]

        # Dual-event 1: Starbucks 2024-08-11 MUST capture BOTH Narasimhan departure AND Niccol appointment
        sbux_deps = active_events("sbux", "2024-08-11", "exec_departure")
        sbux_apps = active_events("sbux", "2024-08-11", "exec_appointment")
        self.assertTrue(any("narasimhan" in f"{e['title']} {e['raw_excerpt']}".lower() for e in sbux_deps), "Missed Narasimhan CEO exit on SBUX 2024-08-11")
        self.assertTrue(any("niccol" in f"{e['title']} {e['raw_excerpt']}".lower() for e in sbux_apps), "Missed Niccol CEO hire on SBUX 2024-08-11")

        # Dual-event 2: Lucid 2025-02-21 MUST capture BOTH Rawlinson CEO exit AND Winterhoff interim appointment
        lcid_deps = active_events("lcid", "2025-02-21", "exec_departure")
        lcid_apps = active_events("lcid", "2025-02-21", "exec_appointment")
        self.assertTrue(any("rawlinson" in f"{e['title']} {e['raw_excerpt']}".lower() for e in lcid_deps), "Missed Rawlinson CEO exit on LCID 2025-02-21")
        self.assertTrue(any("winterhoff" in f"{e['title']} {e['raw_excerpt']}".lower() for e in lcid_apps), "Missed Winterhoff appointment on LCID 2025-02-21")

        # Positive recall: every Round-3 audited real executive exit MUST be present
        expected_exits = [
            ("tsla", "2024-04-14", "baglino"),
            ("amzn", "2024-05-14", "selipsky"),
            ("lulu", "2024-05-15", "choe"),
            ("nke", "2025-05-02", "neill"),
            ("msft", "2025-01-22", "young"),
            ("f", "2026-11-17", "lawler"),
            ("f", "2026-04-15", "field"),
            ("nke", "2026-11-13", "gil"),
            ("nflx", "2026-04-10", "hastings"),
            ("rivn", "2024-07-24", ""),
        ]
        for cid, dt, surname in expected_exits:
            matches = active_events(cid, dt, "exec_departure")
            self.assertGreaterEqual(len(matches), 1, f"Expected live exec_departure for {cid} on {dt}")
            if surname:
                self.assertTrue(
                    any(surname in f"{e['title']} {e['raw_excerpt']}".lower() for e in matches),
                    f"Expected surname '{surname}' in {cid} {dt} departure",
                )

        # Lululemon 2026-04-21 Heidi O'Neill CEO appointment captured (apostrophe grounding check)
        lulu_apps = active_events("lulu", "2026-04-21", "exec_appointment")
        self.assertTrue(any("neill" in f"{e['title']} {e['raw_excerpt']}".lower() for e in lulu_apps), "Missed Heidi O'Neill appointment on LULU 2026-04-21")

        # Apple Maestri & Williams executive transitions captured
        aapl_dep_text = " ".join(
            f"{e['title']} {e['raw_excerpt']}"
            for e in self.by_id["aapl"]["events"]
            if e["signal_category"] == "exec_departure" and e["skeptic_status"] in ("verified_turbulence", "verified_transition")
        ).lower()
        self.assertIn("maestri", aapl_dep_text)
        self.assertIn("williams", aapl_dep_text)

        # Negative precision: appointment-only filings & interim handoffs MUST NOT emit exec_departure
        for cid, dt in [("amzn", "2026-09-08"), ("lcid", "2025-01-28"), ("lulu", "2026-09-08")]:
            bad = active_events(cid, dt, "exec_departure")
            self.assertEqual(len(bad), 0, f"False positive departure on appointment/interim-handoff filing {cid} {dt}")

        # Same-person 210-day dedupe: Target Brian Cornell exit counted at most once as active departure
        cornell_active = [
            e
            for e in self.by_id["tgt"]["events"]
            if e["signal_category"] == "exec_departure"
            and e["skeptic_status"] in ("verified_turbulence", "verified_transition")
            and "cornell" in f"{e['title']} {e.get('raw_excerpt', '')}".lower()
        ]
        self.assertEqual(len(cornell_active), 1, f"Expected Cornell exit counted once, got {len(cornell_active)}")

    def test_sqlite_form4_tax_withholding_aligned(self) -> None:
        db_file = ROOT / "data" / "atlas.db"
        if db_file.exists():
            conn = sqlite3.connect(db_file)
            cnt = conn.execute(
                "SELECT COUNT(*) FROM form4_transactions WHERE company_id='tsla' AND is_officer=1 AND tx_code='S' AND plan_status='discretionary'"
            ).fetchone()[0]
            vw_cnt = conn.execute(
                "SELECT COUNT(*) FROM form4_transactions WHERE LOWER(owner_name) LIKE '%volkswagen%'"
            ).fetchone()[0]
            conn.close()
            self.assertEqual(cnt, 0, "Expected 0 stale discretionary Tesla officer sales in atlas.db")
            self.assertEqual(vw_cnt, 0, "Expected 0 obsolete Volkswagen AG rows in form4_transactions")
        # Netflix Nov 4, 2026 discretionary officer sales ($981K) must NOT be suppressed by unrelated code-F footnotes
        self.assertGreater(self.by_id["nflx"]["form4_insider"]["discretionary_sale_usd"], 900_000)

        # NY Google 2024-01-22 WARN must preserve April 1, 2024 Layoff Start Date in effective excerpt
        googl_ny = [
            e for e in self.by_id["googl"]["events"]
            if e["signal_category"] == "layoff_warn" and e["metadata"].get("state") == "NY"
        ]
        self.assertEqual(len(googl_ny), 1)
        self.assertIn("2024-04-01", googl_ny[0]["raw_excerpt"])

    def test_export_replay_scores_and_clean_roster_titles(self) -> None:
        as_of_dt = date.fromisoformat(self.atlas["generated_at"][:10])
        for c in self.atlas["companies"]:
            hc = c.get("human_capital_diff") or {}
            recomputed = compute_company_metrics(
                c["events"],
                c["monthly_waveform"],
                headcount_delta_pct=hc.get("headcount_delta_pct"),
                latest_headcount=hc.get("latest_headcount"),
                as_of=as_of_dt,
            )
            self.assertEqual(
                c["metrics"]["turbulence_index"],
                recomputed["turbulence_index"],
                f"Stale exported turbulence_index for {c['ticker']}: exported={c['metrics']['turbulence_index']} vs recomputed={recomputed['turbulence_index']}",
            )
            self.assertEqual(c["metrics"]["regime"], recomputed["regime"], f"Stale exported regime for {c['ticker']}")
            lr = c.get("leadership_roster")
            if lr:
                for entry in (lr.get("roster") or []) + (lr.get("removed") or []) + (lr.get("added") or []):
                    title = entry.get("title") or ""
                    self.assertFalse(title[:2].isdigit(), f"Stray age prefix in roster title for {c['ticker']}: {title}")
                    if c["id"] == "amzn":
                        self.assertNotIn("ironnet", title.lower(), "Outside director leaked into Amazon executive roster")

    def test_stage2_live_contradictions_and_debates_integrity(self) -> None:
        self.assertEqual(self.atlas["summary"]["debates_generated"], 25)
        self.assertGreaterEqual(self.atlas["summary"]["contradictions_detected"], 25)

        db_file = ROOT / "data" / "atlas.db"
        db_contrs: dict[str, dict] | None = None
        db_debates: dict[str, dict] | None = None
        if db_file.exists():
            conn = sqlite3.connect(db_file)
            conn.row_factory = sqlite3.Row
            db_contrs = {
                r["id"]: dict(r)
                for r in conn.execute("SELECT * FROM company_contradictions").fetchall()
            }
            db_debates = {
                r["company_id"]: dict(r)
                for r in conn.execute("SELECT * FROM company_debates").fetchall()
            }
            conn.close()
            self.assertEqual(len(db_contrs), self.atlas["summary"]["contradictions_detected"])
            self.assertEqual(len(db_debates), 25)

        for c in self.atlas["companies"]:
            # Deterministic contradictions must replay identically AND match SQLite field-for-field when local DB exists
            replayed = detect_company_contradictions(c)
            exported_c = c.get("contradictions") or []
            self.assertEqual(
                [(x["id"], x["code"], x["severity"], x["claim_side"], x["reality_side"]) for x in exported_c],
                [(x["id"], x["code"], x["severity"], x["claim_side"], x["reality_side"]) for x in replayed],
                f"Contradiction mismatch on {c['ticker']}",
            )
            for x in exported_c:
                if db_contrs is not None:
                    self.assertIn(x["id"], db_contrs)
                    self.assertEqual(db_contrs[x["id"]]["claim_side"], x["claim_side"])
                    self.assertEqual(db_contrs[x["id"]]["reality_side"], x["reality_side"])
                self.assertNotIn("dropped -", x["claim_side"].lower())
                self.assertNotIn("fyfy", x["claim_side"].lower())
                self.assertNotIn("simultaneously", x["reality_side"].lower())
                self.assertNotIn("open cases, including", x["reality_side"].lower())

            # Every company must have a fresh, valid, grounded v3 Bull vs. Bear debate matching SQLite
            d = c.get("analyst_debate")
            self.assertIsNotNone(d, f"Missing analyst_debate for {c['ticker']}")
            self.assertFalse(d.get("is_stale"), f"Stale analyst_debate hash for {c['ticker']}")
            if db_debates is not None:
                self.assertEqual(db_debates[c["id"]]["input_hash"], d["input_hash"])
            dossier, expected_hash = build_fact_dossier(c, replayed)
            self.assertEqual(d["input_hash"], expected_hash, f"Debate input_hash drift on {c['ticker']}")
            self.assertIn(d["suggested_taxonomy"], ALLOWED_TAXONOMIES)
            self.assertGreaterEqual(len(d["bull_points"]), 2)
            self.assertGreaterEqual(len(d["bear_points"]), 2)
            self.assertGreaterEqual(len(d["key_watch_metric"]), 20)
            blob = " ".join([d["bull_thesis"], d["bear_thesis"], d["editor_verdict"], d["key_watch_metric"], *d["bull_points"], *d["bear_points"]])
            self.assertIsNone(FORBIDDEN_UNGROUNDED_RE.search(blob), f"Ungrounded mention in {c['ticker']} debate")
            self.assertIsNone(WARN_UNIT_CONFUSION_RE.search(blob), f"WARN unit confusion in {c['ticker']} debate")
            check_numeric_grounding(blob, dossier, c["id"])
            # Semantic numeric guard MUST reject invented '999 restructurings' on ALL 25 live dossiers (even CRM $999K buy)
            with self.assertRaises(ValueError, msg=f"Numeric guard failed to reject 999 restructurings on {c['ticker']}"):
                check_numeric_grounding("Company filed 999 restructurings in the window.", dossier, c["id"])

    def test_form4_tax_sales_and_director_split(self) -> None:
        self.assertEqual(self.by_id["nvda"]["form4_insider"]["discretionary_sale_usd"], 0)
        self.assertGreater(self.by_id["nvda"]["form4_insider"]["director_sale_usd"], 1_000_000_000)
        self.assertEqual(self.by_id["tsla"]["form4_insider"]["discretionary_sale_usd"], 0)
        for tx in self.by_id["uber"]["form4_insider"]["top_discretionary"]:
            self.assertNotIn("uber technologies", tx["owner"].lower())

    def test_salesforce_amy_weaver_flagged_also_in_8k(self) -> None:
        crm_roster = self.by_id["crm"]["leadership_roster"]
        weaver = [o for o in crm_roster["removed"] if "weaver" in o["name"].lower()]
        self.assertEqual(len(weaver), 1)
        self.assertTrue(weaver[0]["also_in_8k"])

    def test_no_boilerplate_false_positive_departures(self) -> None:
        for c in self.atlas["companies"]:
            for ev in c["events"]:
                if ev["signal_category"] == "exec_departure":
                    ex = (ev.get("raw_excerpt") or "").lower()
                    self.assertNotIn("subject to earlier resignation", ex)
                    self.assertNotIn("termination of the waiting period", ex)
                    self.assertNotIn("departure of directors or certain officers", ex)

    def test_stage3_roster_isolation_and_dossier_xss_safety(self) -> None:
        # Path-traversal / reserved slugs MUST be rejected
        with tempfile.TemporaryDirectory() as td:
            bad_p = Path(td) / "bad.json"
            bad_p.write_text(json.dumps({"slug": "../evil", "companies": [{"id": "nke", "ticker": "NKE", "name": "Nike", "sector": "S", "subsector": "Sub", "hq_location": "OR"}]}), encoding="utf-8")
            with self.assertRaises(ValueError):
                resolve_roster(bad_p)
            flag_p = Path(td) / "flag.json"
            flag_p.write_text(json.dumps({"slug": "flagship", "companies": [{"id": "nke", "ticker": "NKE", "name": "Nike", "sector": "S", "subsector": "Sub", "hq_location": "OR"}]}), encoding="utf-8")
            with self.assertRaises(ValueError):
                resolve_roster(flag_p)

        # Sample client pack resolves to isolated non-flagship paths
        ctx = resolve_roster(ROOT / "rosters" / "examples" / "consumer_board_pack.example.json")
        self.assertFalse(ctx.is_flagship)
        self.assertEqual(ctx.slug, "consumer-board-pack")
        self.assertEqual(len(ctx.companies), 5)
        self.assertIn("data/rosters/consumer-board-pack", str(ctx.db_path))

        # Board Dossier HTML escaping & URL sanitization (including NLRB & taxonomy fields)
        self.assertIsNone(safe_url("javascript:alert(1)"))
        self.assertIsNone(safe_url("file:///etc/passwd"))
        self.assertEqual(safe_url("https://sec.gov/test"), "https://sec.gov/test")
        xss_atlas = {
            "generated_at": "2026-11-30T00:00:00Z",
            "window_months": 36,
            "roster": {"title": "<script>alert(1)</script>", "subtitle": "Test", "client_label": "Sample"},
            "summary": {"companies_tracked": 1, "taxonomy_counts": {"Acute Strain": 1}},
            "companies": [{
                "id": "x", "ticker": "X", "name": "<img src=x onerror=alert(1)>", "sector": "Tech",
                "subsector": "SW", "hq_location": "CA",
                "metrics": {"turbulence_index": 50, "restructuring_36m": 0, "restructuring_12m": 0, "departures_12m": 0, "departures_36m": 0, "warn_workers_36m": 0},
                "nlrb_labor": {"open_cases_count": 3},
                "events": [{"skeptic_status": "verified_turbulence", "occurred_at": "2026-10-01", "title": "<b>Test</b>", "primary_source_url": "javascript:alert(2)"}],
                "editorial_note": {"taxonomy": "Acute Strain", "conviction": "high", "headline": "<script>x</script>", "note_body": "Safe"},
                "analyst_debate": {"suggested_taxonomy": "Acute Strain", "confidence": "high", "input_hash": "abc", "bull_thesis": "B", "bull_points": ["1"], "bear_thesis": "R", "bear_points": ["2"], "editor_verdict": "V", "key_watch_metric": "W"},
                "contradictions": [],
            }],
        }
        rendered = render_board_dossier_html(xss_atlas)
        self.assertNotIn("<script>alert(1)</script>", rendered)
        self.assertNotIn("<img src=x onerror=alert(1)>", rendered)
        self.assertNotIn("javascript:alert(2)", rendered)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rendered)

    def test_stage3_dol_lca_and_leadership_snapshot_diffs(self) -> None:
        # DOL matching excludes staffing/lookalike entities and captures real subsidiaries
        allowed = {"amzn", "nke", "aapl", "nflx", "wmt"}
        self.assertEqual(match_dol_employer("AMAZON.COM SERVICES LLC", allowed), "amzn")
        self.assertEqual(match_dol_employer("A9.COM, INC.", allowed), "amzn")
        self.assertEqual(match_dol_employer("AUDIBLE, INC.", allowed), "amzn")
        self.assertIsNone(match_dol_employer("Audible Magic Corporation", allowed))
        self.assertEqual(match_dol_employer("NIKE, Inc.", allowed), "nke")
        self.assertEqual(match_dol_employer("NIKE USA, Inc.", allowed), "nke")
        self.assertEqual(match_dol_employer("NIKE Retail Services, Inc.", allowed), "nke")
        self.assertEqual(match_dol_employer("NIKE IHM, Inc.", allowed), "nke")
        self.assertEqual(match_dol_employer("Apple Payments Services LLC", allowed), "aapl")
        self.assertEqual(match_dol_employer("Netflix Global, LLC", allowed), "nflx")
        self.assertEqual(match_dol_employer("Sam's West, Inc.", allowed), "wmt")
        self.assertIsNone(match_dol_employer("AMAZON STAFFING CONSULTING LLC", allowed))
        self.assertIsNone(match_dol_employer("APPLEBEE'S NEIGHBORHOOD GRILL", allowed))
        # Wage annualization
        self.assertEqual(annualize_wage("150000", "Year"), 150000.0)
        self.assertEqual(annualize_wage("100", "Hour"), 208000.0)
        self.assertEqual(annualize_wage("10000", "Month"), 120000.0)
        self.assertIsNone(annualize_wage("5", "Hour"))

        # /leadership HTML extractor filters nav junk, bio sentences, and outside directors while keeping Executive Chair & multi-word Chief titles
        sample_html = """
        <html><body>
          <nav><a href="/">About Us</a><a href="/careers">Careers</a></nav>
          <section>
            <h3>Tim Cook</h3><p>Executive Chair</p>
            <h3>Jane Doe</h3><p>Chief Executive Officer</p>
            <h3>Maria Alvarez</h3><p>Chief People and Culture Officer</p>
            <h3>LinkedIn Profile</h3><p>Chief Financial Officer</p>
            <h3>Michelle Peluso</h3><p>Ms. Peluso is Chief Executive Officer of Revlon Inc.</p>
            <h3>Alex Gorsky</h3><p>Former CEO and Executive Chairman, Johnson &amp; Johnson</p>
            <h2>Board of Directors</h2>
            <h3>Outside Director</h3><p>President and CEO</p>
          </section>
          <footer><p>Privacy Policy</p></footer>
        </body></html>
        """
        t0 = extract_executives_from_html(sample_html)
        self.assertEqual([e["name"] for e in t0], ["Jane Doe", "Maria Alvarez", "Tim Cook"])
        t1 = [
            {"name": "Jane Doe", "title": "Chair and Chief Executive Officer"},
            {"name": "Maria Alvarez", "title": "Chief People and Culture Officer"},
            {"name": "Robert Chen", "title": "Chief Operating Officer"},
        ]
        added, removed, changed = diff_leadership_snapshots(t0, t1)
        self.assertEqual([x["name"] for x in added], ["Robert Chen"])
        self.assertEqual([x["name"] for x in removed], ["Tim Cook"])
        self.assertEqual([x["name"] for x in changed], ["Jane Doe"])

        # Weekly longitudinal diff engine: resolved contradictions, promoted events, and no duplicate leadership alerts
        prev_snap = {
            "companies": [{
                "id": "nke", "ticker": "NKE", "name": "Nike",
                "metrics": {"turbulence_index": 70},
                "events": [{"id": "ev1", "skeptic_status": "needs_review"}],
                "contradictions": [{"id": "old_c", "code": "silent_shrink", "title": "WARN Without 2.05", "severity": "high"}],
                "leadership_page_snapshot": {"status": "live", "snapshot_date": "2026-11-23", "added": [], "removed": [{"name": "Old Exec", "title": "CFO"}], "title_changed": []},
            }]
        }
        curr_snap = {
            "companies": [{
                "id": "nke", "ticker": "NKE", "name": "Nike",
                "metrics": {"turbulence_index": 70},
                "events": [{"id": "ev1", "skeptic_status": "verified_turbulence", "occurred_at": "2026-11-28", "signal_category": "restructuring_exit", "title": "Promoted 2.05", "primary_source_url": "https://sec.gov/x"}],
                "contradictions": [],
                "leadership_page_snapshot": {"status": "live", "snapshot_date": "2026-11-23", "added": [], "removed": [{"name": "Old Exec", "title": "CFO"}], "title_changed": []},
            }]
        }
        diff = compute_atlas_diff(prev_snap, curr_snap, "2026-11-30", "2026-11-23")
        self.assertEqual(len(diff["new_verified_events"]), 1)
        self.assertEqual(len(diff["resolved_contradictions"]), 1)
        self.assertEqual(len(diff["leadership_page_changes"]), 0)  # same snapshot_date MUST NOT replay!
        self.assertEqual(diff["alert_count"], 2)

    def test_stage3_live_dol_lca_leadership_and_dispatch_invariants(self) -> None:
        # Live DOL LCA coverage, Nike subsidiaries, Amazon Audible Magic fix, & non-US HQ honesty
        self.assertEqual(self.atlas["summary"]["dol_lca_tracked"], 25)
        self.assertGreater(self.atlas["summary"]["dol_lca_certified_latest"], 9000)
        self.assertIsNone(self.by_id["lulu"]["dol_lca"]["hq_share_latest_pct"])
        self.assertEqual(self.by_id["nke"]["dol_lca"]["prior_certified_lcas"], 98)
        self.assertEqual(self.by_id["nke"]["dol_lca"]["latest_certified_lcas"], 33)
        self.assertNotIn("Audible Magic Corporation", self.by_id["amzn"]["dol_lca"]["matched_entities"])
        self.assertIn("lca_hub_shift", {x["code"] for x in self.by_id["nke"]["contradictions"]})
        self.assertNotIn("lca_hub_shift", {x["code"] for x in self.by_id["gap"]["contradictions"]})

        # Live /leadership snapshots must contain zero nav/bio/outside-director junk (incl. Salesforce outside directors)
        self.assertGreaterEqual(self.atlas["summary"]["leadership_pages_live"], 8)
        crm_names = {e["name"] for e in (self.by_id["crm"].get("leadership_page_snapshot") or {}).get("executives") or []}
        self.assertNotIn("Laura Alber", crm_names)
        self.assertNotIn("Mason Morfit", crm_names)
        aapl_names = {e["name"] for e in (self.by_id["aapl"].get("leadership_page_snapshot") or {}).get("executives") or []}
        self.assertIn("Tim Cook", aapl_names)
        for c in self.atlas["companies"]:
            lp = c.get("leadership_page_snapshot") or {}
            for ex in lp.get("executives") or []:
                self.assertNotEqual(ex["name"].lower(), "linkedin profile")
                self.assertNotIn("revlon", ex["title"].lower())
                self.assertNotIn("former ", ex["title"].lower())

        # Standalone client dispatch MUST refuse external LLM transmission without explicit opt-in
        with self.assertRaises(PermissionError):
            run_dispatch_generation(roster_arg=str(ROOT / "rosters" / "examples" / "consumer_board_pack.example.json"))

        # Live Weekly Dispatch & hardened validator enforcement
        disp = self.atlas.get("weekly_dispatch")
        self.assertIsNotNone(disp)
        self.assertGreaterEqual(len(disp["x_thread"]), 4)
        for post in disp["x_thread"]:
            self.assertLessEqual(len(post), 280)
        packet, ihash = build_dispatch_packet(self.atlas, "flagship")
        self.assertEqual(disp["input_hash"], ihash)
        validate_dispatch_entry(disp, packet, ihash)
        # Validator MUST reject >280 char X post, unnumbered X post, out-of-packet URL, impossible date,
        # fabricated numbers, wrong company dissent (48.3% Adobe), HQ-direction reversal, and fake editor sign-off
        with self.assertRaises(ValueError):
            validate_dispatch_entry({**disp, "x_thread": ["1/6 " + "x" * 285, *disp["x_thread"][1:]]}, packet, ihash)
        with self.assertRaises(ValueError):
            validate_dispatch_entry({**disp, "x_thread": ["Unnumbered post", *disp["x_thread"][1:]]}, packet, ihash)
        with self.assertRaises(ValueError):
            validate_dispatch_entry({**disp, "substack_markdown": disp["substack_markdown"] + "\nhttps://evil.example/fake"}, packet, ihash)
        with self.assertRaises(ValueError):
            validate_dispatch_entry({**disp, "substack_markdown": disp["substack_markdown"] + "\nFiled on 2026-02-31."}, packet, ihash)
        with self.assertRaises(ValueError):
            validate_dispatch_entry({**disp, "linkedin_text": disp["linkedin_text"] + " Company cut 987,654 roles."}, packet, ihash)
        with self.assertRaises(ValueError):
            validate_dispatch_entry({**disp, "linkedin_text": disp["linkedin_text"] + " Adobe faced 48.3% say-on-pay dissent."}, packet, ihash)
        with self.assertRaises(ValueError):
            validate_dispatch_entry({**disp, "linkedin_text": disp["linkedin_text"] + " Nike HQ share rose to 60.6%."}, packet, ihash)
        if not packet["human_editor_notes"]:
            with self.assertRaises(ValueError):
                validate_dispatch_entry({**disp, "linkedin_text": disp["linkedin_text"] + " Our editor signed off on these ratings."}, packet, ihash)

    def test_stage4_commercial_pivot_diligence_brief_and_buyer_trust(self) -> None:
        # 1. Strict separation of Primary Divergences vs. Operating Context + caveats
        divergence_codes = {"silent_shrink", "quiet_bench_drain", "insider_divergence", "shareholder_pay_revolt"}
        seen_silent_shrink = False
        seen_cut_reload = False
        for c in self.atlas["companies"]:
            for item in c.get("contradictions") or []:
                expected_class = "divergence" if item["code"] in divergence_codes else "context"
                self.assertEqual(item.get("signal_class"), expected_class)
                if item["code"] == "silent_shrink":
                    seen_silent_shrink = True
                    self.assertIn("material charges", item["claim_side"].lower())
                if item["code"] == "cut_and_reload":
                    seen_cut_reload = True
                    self.assertIn("turnover", item["reality_side"].lower())
        self.assertTrue(seen_silent_shrink)
        self.assertTrue(seen_cut_reload)

        # 2. Nike Bull/Bear accuracy: Matthew Friend's advisor transition must never be framed as "not an exit"
        nke_deb = self.by_id["nke"]["analyst_debate"]
        nke_text = " ".join([
            nke_deb["bull_thesis"],
            *nke_deb["bull_points"],
            nke_deb["editor_verdict"],
        ]).lower()
        self.assertNotIn("not an exit", nke_text)
        self.assertNotIn("remains an advisor", nke_text)

        # 3. Boardroom Diligence Brief HTML cleanliness, Page-1 agenda, --signed-by, and Tesla pay-ratio footnote
        consumer_roster = json.loads(
            (ROOT / "rosters" / "examples" / "consumer_board_pack.example.json").read_text(encoding="utf-8")
        )
        consumer_atlas = {
            **self.atlas,
            "roster": {
                "slug": consumer_roster["slug"],
                "title": consumer_roster["title"],
                "subtitle": consumer_roster["subtitle"],
                "client_label": consumer_roster["client_label"],
                "is_flagship": False,
                "brief_agenda": consumer_roster["brief_agenda"],
            },
            "companies": [self.by_id[cid] for cid in ("nke", "sbux", "uaa", "lulu", "vfc")],
        }
        draft_html = render_board_dossier_html(consumer_atlas, brief_agenda=consumer_roster["brief_agenda"])
        for forbidden in ("AI Draft", "access_denied", "HASH ", "Chief EX Editor"):
            self.assertNotIn(forbidden, draft_html)
        self.assertIn("THREE MATERIAL FINDINGS", draft_html)
        self.assertIn("MANAGEMENT &amp; BOARD CHAIR MEETING AGENDA", draft_html)
        self.assertIn("Credible Alternative Reading", draft_html)
        self.assertIn("Review Draft", draft_html)
        signed_html = render_board_dossier_html(
            consumer_atlas,
            brief_agenda=consumer_roster["brief_agenda"],
            signed_by="James Farmer",
        )
        self.assertIn("Signed Executive Brief — James Farmer", signed_html)

        # Flagship brief must footnote extreme pay ratios (Tesla 2,522,203:1*)
        flagship_html = render_board_dossier_html(self.atlas)
        self.assertIn("2,522,203:1*", flagship_html)
        self.assertIn("Summary Compensation Table", flagship_html)
        for forbidden in ("AI Draft", "access_denied", "HASH ", "Chief EX Editor"):
            self.assertNotIn(forbidden, flagship_html)

    def test_stage4_calibration_ledger_determinism_grading_and_replay(self) -> None:
        import tempfile
        from grade_calibration import (
            compute_watch_hash,
            grade_open_watches,
            lock_forward_watches,
        )

        # 1. Live snapshot forward ledger & strictly separated historical replay invariants
        cal = self.atlas.get("calibration_ledger")
        self.assertIsNotNone(cal)
        fs = cal["forward_summary"]
        self.assertEqual(fs["mode"], "forward_locked_live")
        self.assertEqual(fs["t0_locked_at"], "2026-11-30")
        self.assertGreaterEqual(fs["open_count"], 25)
        self.assertEqual(fs["open_count"], len(cal["open_watches"]))
        for w in cal["open_watches"]:
            self.assertEqual(len(w["record_hash"]), 24)
            self.assertEqual(w["status"], "open")
        replay = cal["historical_replay"]
        self.assertEqual(replay["mode"], "historical_replay_backtest")
        self.assertEqual(len(replay["cutoffs"]), 4)
        self.assertEqual(len(replay["rules"]), 2)
        r1 = replay["rules"][0]
        self.assertGreater(r1["flagged_hit_rate_pct"], r1["unflagged_base_rate_pct"])

        # 2. Isolated deterministic grading: zero pre-lock leakage + exact 3-state transitions + idempotency
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "cal_test.db"
            jsonl = Path(td) / "ledger.jsonl"
            conn = sqlite3.connect(db)
            conn.row_factory = sqlite3.Row
            conn.executescript((ROOT / "pipeline" / "schema.sql").read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO companies (id, ticker, name, cik, sector, subsector, hq_location) VALUES (?,?,?,?,?,?,?)",
                ("acme", "ACME", "Acme Corp", "0000000001", "Tech", "SW", "Denver, CO"),
            )
            # Pre-lock and same-day events MUST NEVER confirm a watch locked at 2026-01-01
            for eid, dt in [("pre1", "2025-12-31"), ("same1", "2026-01-01")]:
                conn.execute(
                    """INSERT INTO signal_events (id, company_id, source_type, signal_category, occurred_at, filed_at,
                       external_id, title, summary, primary_source_url, severity, confidence, skeptic_status, skeptic_note)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (eid, "acme", "sec_8k", "restructuring_exit", dt, dt, eid, "Old 2.05", "Old", "https://sec.gov/old", 70, "high", "verified_turbulence", "ok"),
                )
            # Manually lock 3 watches at 2026-01-01 (due 2026-04-01)
            for trig, base in [
                ("item_205_restructuring", {"restructuring_12m": 1}),
                ("item_502_exec_exit", {"departures_12m": 3}),
                ("state_warn_cluster", {"hq_state": "CO", "has_6state_warn_history": False}),
            ]:
                wid = f"acme:{trig}:2026-01-01:90d"
                bjson = json.dumps(base, sort_keys=True)
                wrow = {
                    "watch_id": wid, "roster_slug": "test", "company_id": "acme", "ticker": "ACME",
                    "company_name": "Acme Corp", "locked_at": "2026-01-01", "horizon_days": 90,
                    "due_at": "2026-04-01", "trigger_type": trig, "watch_text": f"Watch {trig}", "baseline_json": bjson,
                }
                h = compute_watch_hash(wrow)
                conn.execute(
                    """INSERT INTO calibration_watches (watch_id, roster_slug, company_id, ticker, company_name,
                       locked_at, horizon_days, due_at, trigger_type, watch_text, baseline_json, record_hash, status)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'open')""",
                    (wid, "test", "acme", "ACME", "Acme Corp", "2026-01-01", 90, "2026-04-01", trig, f"Watch {trig}", bjson, h),
                )
            conn.commit()

            # Grade mid-window before any post-lock filing -> 0 graded (zero pre-lock / same-day leak!)
            self.assertEqual(len(grade_open_watches(conn, "test", jsonl, as_of_date="2026-01-15")), 0)

            # Idempotency: locking again while 3 watches are open (max_per_company=2) MUST lock 0 new watches
            self.assertEqual(len(lock_forward_watches(conn, "test", jsonl, as_of_date="2026-01-15", max_per_company=2)), 0)

            # Insert genuine post-lock 2.05 on 2026-02-15 -> confirms ONLY item_205_restructuring
            conn.execute(
                """INSERT INTO signal_events (id, company_id, source_type, signal_category, occurred_at, filed_at,
                   external_id, title, summary, primary_source_url, severity, confidence, skeptic_status, skeptic_note)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                ("post1", "acme", "sec_8k", "restructuring_exit", "2026-02-15", "2026-02-15", "post1", "New Q1 Restructuring", "New", "https://sec.gov/new205", 75, "high", "verified_turbulence", "ok"),
            )
            conn.commit()
            g1 = grade_open_watches(conn, "test", jsonl, as_of_date="2026-02-20")
            self.assertEqual(len(g1), 1)
            self.assertEqual(g1[0]["status"], "confirmed")
            self.assertEqual(g1[0]["evidence_url"], "https://sec.gov/new205")

            # Advance past due_at (2026-04-05) -> 5.02 resolves calm, CO WARN grades inconclusive_coverage
            g2 = grade_open_watches(conn, "test", jsonl, as_of_date="2026-04-05")
            self.assertEqual(len(g2), 2)
            by_wid = {x["watch_id"]: x["status"] for x in g2}
            self.assertEqual(by_wid["acme:item_502_exec_exit:2026-01-01:90d"], "resolved_calm")
            self.assertEqual(by_wid["acme:state_warn_cluster:2026-01-01:90d"], "inconclusive_coverage")
            conn.close()


if __name__ == "__main__":
    unittest.main()
