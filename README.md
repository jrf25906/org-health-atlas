# Org-Health Atlas — The Corporate Turbulence Seismograph

A compounding, primary-source intelligence atlas that measures corporate organizational health across **25 bellwether companies** in **3 full sector peer sets** (*Big Tech & AI*, *Consumer & Apparel*, *Auto & Mobility*)—with zero login-walled scraping and zero fabricated estimates.

## Architecture: One Canonical `SignalEvent` Spine (8 Live Primary Layers)

All eight live primary data layers write into one SQLite schema (`pipeline/schema.sql`) and export an auditable JSON bundle (`web/public/data/atlas.json`):

1. **Layer 1A — SEC EDGAR 8-Ks + Grounded Item 5.02 Extractor (`pipeline/ingest_sec.py`, `pipeline/classify_8k_llm.py`)**
   - Pulls 36 months of live Form 8-K filings (Items `2.05` restructuring/exit, `2.06` impairment, `5.02` officer/director changes) plus `10-K` and `DEF 14A` proxy anchors.
   - Uses a permanently cached, verbatim-grounded structured extractor for Item `5.02` prose (handling dual-event departure+appointment filings cleanly and deduplicating follow-up 8-Ks for the same executive within 210 days) while filtering routine compensation/governance boilerplate out of turbulence spikes.
2. **Layer 1B — 10-K Human Capital "Say vs. Do" Rhetoric Diffs (`pipeline/ingest_human_capital.py`)**
   - Extracts Item 1 *Human Capital* sections from each company's last two Form 10-Ks across all 25 companies.
   - Computes YoY global headcount deltas, rate-normalized (per-1,000-word) rhetoric shift scores across 6 themes (*DEI & Belonging*, *AI & Automation*, *Efficiency & Restructuring*, *RTO & Workplace Mode*, *Pay & Wellbeing*, *Safety, Retention & Labor*), and verbatim **Quietly Dropped** vs. **Quietly Added** clauses.
3. **Layer 1C — DEF 14A Proxy Governance & Pay Ratio Audit (`pipeline/ingest_proxy.py`)**
   - Extracts CEO-to-median-worker pay ratios, median employee pay, Say-on-Pay Item `5.07` shareholder dissent, and DEI/ESG executive bonus-modifier shifts.
4. **Layer 1D — Executive Officer Roster Diff (`pipeline/ingest_leadership.py`)**
   - Diffs Form 10-K Executive Officer rosters year-over-year and cross-checks removed officers against verified 8-K departure disclosures to distinguish formally disclosed exits from roster-only transitions.
5. **Layer 2A — 6-State Official WARN Act Layoff Network (`pipeline/ingest_warn.py`)**
   - Ingests live government WARN datasets across **California EDD** (full 36m: 2023–26 annual PDFs via native PDFKit + live XLSX), **Washington ESD**, **Texas TWC** (2024–26), **New York DOL** (2023–Mar 2025 archive + matched notice PDFs; post-Apr 2025 is Tableau-only), **Maryland DOL** (2023–26), and **Oregon HECC** (full 36m paginated) through strict corporate entity allowlists and contractor exclusions.
6. **Layer 2B — Live ATS Hiring Velocity & RTO Mix (`pipeline/ingest_ats.py`)**
   - Captures versioned snapshots directly from up to **14 configured public company career JSON APIs** (Workday CXS, Eightfold PCSX, Amazon Jobs, Oracle Recruiting Cloud, Greenhouse, Jibe; typically 13–14 live depending on vendor rate-limiting) measuring total open roles, explicit On-Site/Hybrid/Remote vs. Untagged share, and AI/ML role concentration.
7. **Layer 2C — SEC Form 4 Discretionary Officer Selling vs. 10b5-1 (`pipeline/ingest_form4.py`)**
   - Parses raw Form 4 XML filings, strictly filtering to `isOfficer=1`, separating non-officer director sales and Rule `10b5-1` scheduled plans, and excluding corporate/foreign issuers and mandatory RSU sell-to-cover tax withholdings.
8. **Layer 2D — Federal NLRB Frontline Labor & Union Activity (`pipeline/ingest_nlrb.py`)**
   - Paginates up to 3 pages/company from official NLRB case records to track Unfair Labor Practice (`CA`) charges and Union Representation (`RC`) petitions with exact sample counts (`n`) and date spans.
9. **Layer 2E — Time-Locked Corporate `/leadership` Page Snapshots (`pipeline/ingest_leadership_pages.py`)**
   - Captures append-only weekly snapshots via polite standard HTTP (excluding outside board directors, bios, and nav links; honest status reporting with zero bot bypass) to catch silent executive departures before any 8-K or 10-K.
10. **Layer 2F — Quarterly DOL OFLC H-1B/LCA Wage & Hub-Shift Tracker (`pipeline/ingest_dol_lca.py`)**
    - Streams official DOL OFLC LCA Disclosure workbooks (`FY2025 Q1` vs. `FY2026 Q1` decision dates) to track certified H-1B volume, annualized median wages, and primary-worksite HQ-state concentration shifts.

## Stage 2 & Stage 3 Consultancy Engine

- **Cross-Signal Contradictions (`pipeline/detect_contradictions.py`)**: 9 deterministic rules comparing all 10 primary-source layers.
- **Rival Bull vs. Bear Analyst Desk & EX Notes (`pipeline/generate_debates.py`, `pipeline/sync_editorial_notes.py`)**: Cached source-linked debates + James's 4-tier EX Taxonomy overrides (`Healthy Reset` · `Managed Transition` · `Acute Strain` · `Structural Rot`).
- **Multi-Roster Client Packs & Board PDF Export (`pipeline/roster_config.py`, `pipeline/export_board_dossier.py`)**: Spin up isolated private 5–10 company packs under `data/rosters/<slug>/` (gitignored) and render client-ready HTML + headless Chrome PDF Board Dossiers (`exports/<slug>/board_dossier.pdf`).
- **Weekly Editorial Dispatch & Longitudinal Diffs (`pipeline/generate_dispatch.py`, `pipeline/run_weekly_refresh.py`)**: Auto-drafts grounded Substack, LinkedIn, and X thread editions plus week-over-week longitudinal diff alerts.

## Running the Pipeline, Client Packs, Tests & App

```bash
# Refresh all 10 live data layers across all 25 flagship companies
python3 pipeline/run_all.py

# Slice an isolated 5-company client board pack and export a print-ready PDF
python3 pipeline/export_board_dossier.py --roster rosters/examples/consumer_board_pack.example.json --from-flagship

# Run weekly longitudinal refresh, archival diff, and editorial dispatch
python3 pipeline/run_weekly_refresh.py

# Run audit regression test suite
python3 -m unittest discover -s tests -v

# Run the editorial broadsheet web app locally
cd web && npm install && npm run dev
```

Every signal in the UI links directly to its primary `sec.gov`, state labor agency, federal NLRB, DOL OFLC, or official company career-board source. Public flagship static build deploys via GitHub Pages (`.github/workflows/deploy-pages.yml`).
