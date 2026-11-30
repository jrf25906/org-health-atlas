# Org-Health Atlas — The Corporate Turbulence Seismograph

A compounding, primary-source intelligence atlas that measures corporate organizational health across **25 bellwether companies** in **3 full sector peer sets** (*Big Tech & AI*, *Consumer & Apparel*, *Auto & Mobility*)—with zero login-walled scraping and zero fabricated estimates.

## Architecture: One Canonical `SignalEvent` Spine

All four live data layers feed one SQLite schema (`pipeline/schema.sql`) and export an auditable JSON bundle (`web/public/data/atlas.json`):

1. **Layer 1A — SEC EDGAR 8-Ks + Skeptic Verifier (`pipeline/ingest_sec.py`)**
   - Pulls 36 months of live Form 8-K filings (Items `2.05` restructuring/exit, `2.06` impairment, `5.02` officer/director changes) plus `10-K` and `DEF 14A` proxy anchors.
   - Reads the actual primary HTML body of every 8-K (stripping statutory headings) to separate real restructurings and executive departures from routine compensation/governance noise.
2. **Layer 1B — 10-K Human Capital "Say vs. Do" Rhetoric Diffs (`pipeline/ingest_human_capital.py`)**
   - Extracts Item 1 *Human Capital* sections from each company's last two Form 10-Ks.
   - Computes YoY global headcount deltas, 6-theme rhetoric mention shifts (*DEI & Belonging*, *AI & Automation*, *Efficiency & Restructuring*, *RTO & Workplace Mode*, *Pay & Wellbeing*, *Safety, Retention & Labor*), and verbatim **Quietly Dropped** vs. **Quietly Added** clauses.
3. **Layer 2A — Official State WARN Act Layoffs (`pipeline/ingest_warn.py`)**
   - Parses live government WARN spreadsheets/portals (**California EDD**, **Texas TWC 2024–2026**, **Oregon HECC**) through strict corporate entity allowlists to catch mass layoffs that never triggered SEC Item 2.05 filings.
4. **Layer 2B — Live ATS Hiring Velocity & RTO Mix (`pipeline/ingest_ats.py`)**
   - Captures timestamped snapshots directly from **14 live public company career JSON APIs** (Workday CXS, Eightfold PCSX, Amazon Jobs, Oracle Recruiting Cloud, Greenhouse, Jibe) measuring total open roles, On-Site/Hybrid/Remote mix, and AI/ML role share.

## Running the Pipeline & App

```bash
# Refresh all 4 live data layers across all 25 companies (cached incremental runs)
python3 pipeline/run_all.py

# Run the editorial broadsheet web app locally
cd web && npm install && npm run dev
```

Every signal in the UI links directly to its primary `sec.gov`, state labor agency, or official company career-board source.
