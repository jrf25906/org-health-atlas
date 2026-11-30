-- Universal SignalEvent Spine for Org-Health Atlas
-- Designed so v1 (SEC EDGAR), v2 (WARN + ATS Hiring/RTO), and v3 (Sector Benchmarks)
-- all write to the same canonical tables with zero schema rewrites.

CREATE TABLE IF NOT EXISTS companies (
    id TEXT PRIMARY KEY,
    ticker TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    cik TEXT NOT NULL,
    sector TEXT NOT NULL,
    subsector TEXT NOT NULL,
    hq_location TEXT NOT NULL,
    ats_provider TEXT,          -- v2 plug-in: greenhouse | lever | ashby | workday
    ats_slug TEXT,              -- v2 plug-in: public board identifier
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS signal_events (
    id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL REFERENCES companies(id),
    source_type TEXT NOT NULL,          -- sec_8k | sec_10k | sec_def14a | warn_notice | ats_snapshot
    signal_category TEXT NOT NULL,      -- restructuring_exit | exec_departure | exec_appointment | asset_impairment | comp_governance | human_capital_filing
    occurred_at TEXT NOT NULL,          -- YYYY-MM-DD (report date / event date)
    filed_at TEXT NOT NULL,             -- YYYY-MM-DD (filing/discovery date)
    external_id TEXT NOT NULL,          -- SEC accession number or external ID
    item_codes TEXT,                    -- Comma-separated SEC item codes, e.g. "2.05,5.02"
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    raw_excerpt TEXT,
    primary_source_url TEXT NOT NULL,
    severity INTEGER NOT NULL,          -- 0..100 transparent turbulence weight
    confidence TEXT NOT NULL,           -- high | medium | low
    skeptic_status TEXT NOT NULL,       -- verified_turbulence | verified_transition | downgraded_routine | baseline_filing
    skeptic_note TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_signal_company_date
    ON signal_events(company_id, occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_signal_category
    ON signal_events(signal_category, skeptic_status);

CREATE TABLE IF NOT EXISTS ingest_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    companies_processed INTEGER NOT NULL DEFAULT 0,
    filings_inspected INTEGER NOT NULL DEFAULT 0,
    events_stored INTEGER NOT NULL DEFAULT 0,
    events_downgraded INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS human_capital_diffs (
    company_id TEXT PRIMARY KEY REFERENCES companies(id),
    prior_fy TEXT NOT NULL,
    latest_fy TEXT NOT NULL,
    prior_filed_at TEXT NOT NULL,
    latest_filed_at TEXT NOT NULL,
    prior_url TEXT NOT NULL,
    latest_url TEXT NOT NULL,
    prior_word_count INTEGER NOT NULL,
    latest_word_count INTEGER NOT NULL,
    prior_headcount INTEGER,
    latest_headcount INTEGER,
    headcount_delta_pct REAL,
    rhetoric_shift_score INTEGER NOT NULL,
    headline TEXT NOT NULL,
    themes_json TEXT NOT NULL,
    added_clauses_json TEXT NOT NULL,
    dropped_clauses_json TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS ats_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id TEXT NOT NULL REFERENCES companies(id),
    captured_at TEXT NOT NULL,
    ats_provider TEXT NOT NULL,
    source_url TEXT NOT NULL,
    total_open_roles INTEGER NOT NULL,
    sampled_roles INTEGER NOT NULL,
    remote_pct REAL NOT NULL,
    hybrid_pct REAL NOT NULL,
    onsite_pct REAL NOT NULL,
    ai_role_pct REAL NOT NULL,
    sample_titles_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'live',
    classifier_version INTEGER NOT NULL DEFAULT 2
);

CREATE INDEX IF NOT EXISTS idx_ats_company_date
    ON ats_snapshots(company_id, captured_at DESC);

CREATE TABLE IF NOT EXISTS proxy_governance (
    company_id TEXT PRIMARY KEY REFERENCES companies(id),
    prior_proxy_fy TEXT,
    latest_proxy_fy TEXT,
    prior_proxy_url TEXT,
    latest_proxy_url TEXT,
    ceo_pay_ratio_prior INTEGER,
    ceo_pay_ratio_latest INTEGER,
    median_worker_pay_prior INTEGER,
    median_worker_pay_latest INTEGER,
    ceo_total_comp_prior INTEGER,
    ceo_total_comp_latest INTEGER,
    bonus_modifier_prior TEXT,
    bonus_modifier_latest TEXT,
    bonus_modifier_shift TEXT,
    bonus_modifier_excerpt TEXT,
    pay_ratio_excerpt TEXT,
    say_on_pay_date TEXT,
    say_on_pay_approval_pct REAL,
    say_on_pay_dissent_pct REAL,
    say_on_pay_url TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS leadership_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id TEXT NOT NULL REFERENCES companies(id),
    captured_at TEXT NOT NULL,
    source_type TEXT NOT NULL,      -- sec_10k_officers | web_leadership
    source_url TEXT NOT NULL,
    prior_fy TEXT,
    latest_fy TEXT,
    roster_count INTEGER NOT NULL,
    roster_json TEXT NOT NULL,
    added_json TEXT NOT NULL DEFAULT '[]',
    removed_json TEXT NOT NULL DEFAULT '[]'
);

CREATE INDEX IF NOT EXISTS idx_leadership_company_date
    ON leadership_snapshots(company_id, captured_at DESC);

CREATE TABLE IF NOT EXISTS form4_insider_summary (
    company_id TEXT PRIMARY KEY REFERENCES companies(id),
    window_months INTEGER NOT NULL DEFAULT 12,
    filings_inspected INTEGER NOT NULL DEFAULT 0,
    coverage_since TEXT,
    hit_filing_cap INTEGER NOT NULL DEFAULT 0,
    discretionary_sale_count INTEGER NOT NULL DEFAULT 0,
    discretionary_sale_usd REAL NOT NULL DEFAULT 0,
    discretionary_sellers_count INTEGER NOT NULL DEFAULT 0,
    director_sale_usd REAL NOT NULL DEFAULT 0,
    scheduled_10b5_1_count INTEGER NOT NULL DEFAULT 0,
    scheduled_10b5_1_usd REAL NOT NULL DEFAULT 0,
    open_market_buy_count INTEGER NOT NULL DEFAULT 0,
    open_market_buy_usd REAL NOT NULL DEFAULT 0,
    top_discretionary_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS form4_transactions (
    id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL REFERENCES companies(id),
    accession TEXT NOT NULL,
    tx_date TEXT NOT NULL,
    owner_name TEXT NOT NULL,
    owner_title TEXT NOT NULL,
    is_officer INTEGER NOT NULL,
    tx_code TEXT NOT NULL,
    plan_status TEXT NOT NULL,      -- discretionary | rule_10b5_1 | unknown
    shares INTEGER NOT NULL,
    price REAL NOT NULL,
    usd REAL NOT NULL,
    source_url TEXT NOT NULL,
    captured_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS nlrb_labor_summary (
    company_id TEXT PRIMARY KEY REFERENCES companies(id),
    pages_fetched INTEGER NOT NULL DEFAULT 1,
    matched_cases_sampled INTEGER NOT NULL DEFAULT 0,
    oldest_sampled_date TEXT,
    open_cases_count INTEGER NOT NULL DEFAULT 0,
    ulp_ca_12m INTEGER NOT NULL DEFAULT 0,
    union_rc_12m INTEGER NOT NULL DEFAULT 0,
    latest_case_date TEXT,
    search_url TEXT NOT NULL,
    recent_cases_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS nlrb_cases (
    case_number TEXT PRIMARY KEY,
    company_id TEXT NOT NULL REFERENCES companies(id),
    case_type TEXT NOT NULL,
    employer TEXT NOT NULL,
    date_filed TEXT,
    status TEXT NOT NULL,
    location TEXT NOT NULL,
    source_url TEXT NOT NULL,
    captured_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Stage 2: Cross-Signal Contradictions, Rival Bull vs. Bear Debates, and Executive EX Notes
CREATE TABLE IF NOT EXISTS company_contradictions (
    id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL REFERENCES companies(id),
    code TEXT NOT NULL,
    title TEXT NOT NULL,
    severity TEXT NOT NULL,         -- high | medium
    claim_side TEXT NOT NULL,
    reality_side TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_contradictions_company
    ON company_contradictions(company_id);

CREATE TABLE IF NOT EXISTS company_debates (
    company_id TEXT PRIMARY KEY REFERENCES companies(id),
    input_hash TEXT NOT NULL,
    suggested_taxonomy TEXT NOT NULL,   -- Healthy Reset | Managed Transition | Acute Strain | Structural Rot
    confidence TEXT NOT NULL,           -- high | medium
    bull_thesis TEXT NOT NULL,
    bull_points_json TEXT NOT NULL,
    bear_thesis TEXT NOT NULL,
    bear_points_json TEXT NOT NULL,
    editor_verdict TEXT NOT NULL,
    key_watch_metric TEXT NOT NULL,
    model_id TEXT NOT NULL,
    generated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS editorial_notes (
    company_id TEXT PRIMARY KEY REFERENCES companies(id),
    taxonomy TEXT,                      -- Healthy Reset | Managed Transition | Acute Strain | Structural Rot | NULL
    conviction TEXT NOT NULL DEFAULT 'medium', -- high | medium | watch
    headline TEXT NOT NULL DEFAULT '',
    note_body TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);




