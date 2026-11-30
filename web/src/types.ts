export type SkepticStatus =
  | 'verified_turbulence'
  | 'verified_transition'
  | 'downgraded_routine'
  | 'needs_review'
  | 'baseline_filing';

export type SignalCategory =
  | 'restructuring_exit'
  | 'asset_impairment'
  | 'layoff_warn'
  | 'exec_departure'
  | 'exec_appointment'
  | 'comp_governance'
  | 'unclassified_502'
  | 'human_capital_filing';

export interface SignalEvent {
  id: string;
  company_id: string;
  source_type: string;
  signal_category: SignalCategory;
  occurred_at: string;
  filed_at: string;
  external_id: string;
  item_codes: string | null;
  title: string;
  summary: string;
  raw_excerpt: string | null;
  primary_source_url: string;
  severity: number;
  confidence: 'high' | 'medium' | 'low';
  skeptic_status: SkepticStatus;
  skeptic_note: string;
  metadata: Record<string, unknown>;
}

export interface MonthlyPoint {
  month: string; // YYYY-MM
  turbulence: number; // 0..100
  restructuring: number;
  departures: number;
  transitions: number;
  routine: number;
  event_ids: string[];
}

export interface CompanyMetrics {
  turbulence_index: number;
  regime: 'High Turbulence' | 'Active Transition' | 'Measured Shift' | 'Structurally Calm';
  verified_signals_36m: number;
  downgraded_noise_36m: number;
  restructuring_36m: number;
  restructuring_12m: number;
  departures_36m: number;
  departures_12m: number;
  latest_major_date: string | null;
  latest_major_title: string;
  peak_month: string | null;
  peak_turbulence: number;
  warn_events_36m?: number;
  warn_workers_36m?: number;
}

export interface AtsSampleRole {
  title: string;
  location: string;
  mode: 'remote' | 'hybrid' | 'onsite';
}

export interface AtsPulse {
  company_id: string;
  captured_at: string;
  ats_provider: string;
  source_url: string;
  total_open_roles: number;
  sampled_roles: number;
  remote_pct: number;
  hybrid_pct: number;
  onsite_pct: number;
  ai_role_pct: number;
  sample_titles: AtsSampleRole[];
  status: string;
}

export interface RhetoricThemeDelta {
  key: string;
  label: string;
  prior: number;
  latest: number;
  delta: number;
  delta_pct: number | null;
  prior_per_1k?: number;
  latest_per_1k?: number;
  rate_delta?: number;
}

export interface RhetoricClause {
  text: string;
  themes: string[];
  relevance: number;
}

export interface HumanCapitalDiff {
  company_id: string;
  prior_fy: string;
  latest_fy: string;
  prior_filed_at: string;
  latest_filed_at: string;
  prior_url: string;
  latest_url: string;
  prior_word_count: number;
  latest_word_count: number;
  word_delta_pct: number;
  prior_headcount: number | null;
  latest_headcount: number | null;
  headcount_delta_pct: number | null;
  rhetoric_shift_score: number;
  headline: string;
  themes: RhetoricThemeDelta[];
  added_clauses: RhetoricClause[];
  dropped_clauses: RhetoricClause[];
}

export interface ProxyGovernance {
  company_id: string;
  prior_proxy_fy: string | null;
  latest_proxy_fy: string | null;
  prior_proxy_url: string | null;
  latest_proxy_url: string | null;
  ceo_pay_ratio_prior: number | null;
  ceo_pay_ratio_latest: number | null;
  median_worker_pay_prior: number | null;
  median_worker_pay_latest: number | null;
  ceo_total_comp_prior: number | null;
  ceo_total_comp_latest: number | null;
  bonus_modifier_prior: string | null;
  bonus_modifier_latest: string | null;
  bonus_modifier_shift: 'removed' | 'added' | 'retained' | 'none' | null;
  bonus_modifier_excerpt: string | null;
  pay_ratio_excerpt: string | null;
  say_on_pay_date: string | null;
  say_on_pay_approval_pct: number | null;
  say_on_pay_dissent_pct: number | null;
  say_on_pay_url: string | null;
}

export interface ExecOfficer {
  name: string;
  age: number | null;
  title: string;
  also_in_8k?: boolean;
}

export interface LeadershipRoster {
  company_id: string;
  captured_at: string;
  source_type: string;
  source_url: string;
  prior_fy: string | null;
  latest_fy: string | null;
  roster_count: number;
  roster: ExecOfficer[];
  added: ExecOfficer[];
  removed: ExecOfficer[];
}

export interface Form4Tx {
  owner: string;
  title: string;
  is_officer: boolean;
  code: string;
  is_10b5_1: boolean;
  date: string;
  shares: number;
  price: number;
  usd: number;
  url: string;
}

export interface Form4Summary {
  company_id: string;
  window_months: number;
  filings_inspected: number;
  coverage_since?: string | null;
  hit_filing_cap?: number;
  discretionary_sale_count: number;
  discretionary_sale_usd: number;
  discretionary_sellers_count: number;
  director_sale_usd?: number;
  scheduled_10b5_1_count: number;
  scheduled_10b5_1_usd: number;
  open_market_buy_count: number;
  open_market_buy_usd: number;
  top_discretionary: Form4Tx[];
}

export interface NlrbCase {
  case_number: string;
  case_type: string;
  employer: string;
  date_filed: string | null;
  status: string;
  location: string;
  url: string;
}

export interface NlrbSummary {
  company_id: string;
  pages_fetched?: number;
  matched_cases_sampled: number;
  oldest_sampled_date?: string | null;
  open_cases_count: number;
  ulp_ca_12m: number;
  union_rc_12m: number;
  latest_case_date: string | null;
  search_url: string;
  recent_cases: NlrbCase[];
}

export type ExTaxonomy =
  | 'Healthy Reset'
  | 'Managed Transition'
  | 'Acute Strain'
  | 'Structural Rot';

export interface ContradictionItem {
  id: string;
  company_id: string;
  code: string;
  signal_class?: 'divergence' | 'context';
  title: string;
  severity: 'high' | 'medium';
  claim_side: string;
  reality_side: string;
  evidence: Record<string, unknown>;
}

export interface AnalystDebate {
  company_id: string;
  input_hash: string;
  suggested_taxonomy: ExTaxonomy;
  confidence: 'high' | 'medium';
  bull_thesis: string;
  bull_points: string[];
  bear_thesis: string;
  bear_points: string[];
  editor_verdict: string;
  key_watch_metric: string;
  model_id: string;
  generated_at: string;
  is_stale?: boolean;
}

export interface EditorialNote {
  company_id: string;
  taxonomy: ExTaxonomy | null;
  conviction: 'high' | 'medium' | 'watch';
  headline: string;
  note_body: string;
  updated_at: string;
}

export interface LeadershipPageExec {
  name: string;
  title: string;
}

export interface LeadershipPageTitleChange {
  name: string;
  prior_title: string;
  latest_title: string;
}

export interface LeadershipPageSnapshot {
  company_id: string;
  snapshot_date: string;
  source_url: string;
  status: 'live' | 'unparsed_or_js' | 'partial_parse' | 'access_denied' | 'bot_challenge' | 'js_rendered' | 'blocked_bot' | 'http_error';
  http_status: number | null;
  content_hash: string | null;
  executive_count: number;
  executives: LeadershipPageExec[];
  added: LeadershipPageExec[];
  removed: LeadershipPageExec[];
  title_changed: LeadershipPageTitleChange[];
  prior_snapshot_date: string | null;
  snapshot_count: number;
  baseline_locked: boolean;
  fetched_at: string;
}

export interface DolStateShare {
  state: string;
  count: number;
  share_pct: number;
}

export interface DolLcaMetrics {
  company_id: string;
  prior_quarter: string;
  latest_quarter: string;
  prior_source_url: string;
  latest_source_url: string;
  prior_date_range: string;
  latest_date_range: string;
  prior_certified_lcas: number;
  latest_certified_lcas: number;
  prior_worker_positions: number;
  latest_worker_positions: number;
  lca_delta_pct: number | null;
  median_wage_prior_usd: number | null;
  median_wage_latest_usd: number | null;
  wage_delta_pct: number | null;
  hq_state: string;
  hq_share_prior_pct: number | null;
  hq_share_latest_pct: number | null;
  hq_share_shift_pp: number | null;
  top_states_prior: DolStateShare[];
  top_states_latest: DolStateShare[];
  matched_entities: string[];
  updated_at: string;
}

export interface WeeklyDispatch {
  dispatch_date: string;
  roster_slug: string;
  input_hash: string;
  headline: string;
  subhead: string;
  substack_markdown: string;
  linkedin_text: string;
  x_thread: string[];
  sources: Array<{ label: string; url: string }>;
  model_id: string;
  generated_at: string;
}

export interface WeeklyDiff {
  current_date: string;
  prior_date: string | null;
  is_baseline: boolean;
  summary_line: string;
  turbulence_movers: Array<{
    company_id: string;
    ticker: string;
    name: string;
    prior_score: number;
    current_score: number;
    delta: number;
  }>;
  new_verified_events: Array<{
    company_id: string;
    ticker: string;
    name: string;
    event_id: string;
    occurred_at: string;
    category: string;
    title: string;
    source_url: string;
  }>;
  new_contradictions: Array<{
    company_id: string;
    ticker: string;
    name: string;
    code: string;
    title: string;
    severity: string;
  }>;
  resolved_contradictions: Array<{
    company_id: string;
    ticker: string;
    name: string;
    code: string;
    title: string;
  }>;
  leadership_page_changes: Array<{
    company_id: string;
    ticker: string;
    name: string;
    snapshot_date: string;
    added: LeadershipPageExec[];
    removed: LeadershipPageExec[];
    title_changed: LeadershipPageTitleChange[];
  }>;
  dol_lca_updates: Array<{
    company_id: string;
    ticker: string;
    name: string;
    latest_quarter: string;
    latest_certified_lcas: number;
    lca_delta_pct: number | null;
  }>;
  alert_count: number;
}

export interface CalibrationWatch {
  watch_id: string;
  company_id: string;
  ticker: string;
  company_name: string;
  locked_at: string;
  horizon_days: number;
  due_at: string;
  trigger_type: string;
  trigger_label: string;
  watch_text: string;
  record_hash: string;
  status: 'open' | 'confirmed' | 'resolved_calm' | 'inconclusive_coverage';
  graded_at: string | null;
  evidence_date: string | null;
  evidence_url: string | null;
  evidence_summary: string | null;
}

export interface CalibrationReplayRule {
  id: string;
  label: string;
  flagged_hits: number;
  flagged_total: number;
  flagged_hit_rate_pct: number | null;
  unflagged_hits: number;
  unflagged_total: number;
  unflagged_base_rate_pct: number | null;
}

export interface CalibrationLedger {
  forward_summary: {
    mode: 'forward_locked_live';
    t0_locked_at: string | null;
    next_due_at: string | null;
    total_locked: number;
    open_count: number;
    graded_count: number;
    confirmed_count: number;
    resolved_calm_count: number;
    inconclusive_count: number;
    confirmed_rate_pct: number | null;
  };
  open_watches: CalibrationWatch[];
  graded_watches: CalibrationWatch[];
  historical_replay: {
    mode: 'historical_replay_backtest';
    disclaimer: string;
    cutoffs: string[];
    horizon_days: number;
    rules: CalibrationReplayRule[];
  };
}

export interface RosterMeta {
  slug: string;
  title: string;
  subtitle: string;
  client_label: string;
  is_flagship: boolean;
}

export interface CompanyRecord {
  id: string;
  ticker: string;
  name: string;
  cik: string;
  sector: string;
  subsector: string;
  hq_location: string;
  ats_provider: string | null;
  ats_slug: string | null;
  metrics: CompanyMetrics;
  executive_read: string;
  monthly_waveform: MonthlyPoint[];
  events: SignalEvent[];
  human_capital_diff?: HumanCapitalDiff | null;
  ats_pulse?: AtsPulse | null;
  proxy_governance?: ProxyGovernance | null;
  leadership_roster?: LeadershipRoster | null;
  leadership_page_snapshot?: LeadershipPageSnapshot | null;
  dol_lca?: DolLcaMetrics | null;
  form4_insider?: Form4Summary | null;
  nlrb_labor?: NlrbSummary | null;
  contradictions?: ContradictionItem[];
  analyst_debate?: AnalystDebate | null;
  editorial_note?: EditorialNote | null;
}

export interface SectorSummary {
  name: string;
  company_count: number;
  avg_turbulence: number;
  total_restructurings_36m: number;
  total_departures_36m: number;
  total_noise_filtered_36m: number;
  highest_turbulence_company: {
    id: string;
    name: string;
    score: number;
  };
  calmest_company: {
    id: string;
    name: string;
    score: number;
  };
}

export interface AtlasBundle {
  generated_at: string;
  window_months: number;
  roster?: RosterMeta;
  summary: {
    companies_tracked: number;
    sectors_seeded: number;
    filings_inspected: number;
    verified_signals: number;
    restructuring_filings: number;
    exec_departures: number;
    noise_filtered_by_skeptic: number;
    ten_k_diffs_analyzed?: number;
    dei_mentions_prior?: number;
    dei_mentions_latest?: number;
    ai_mentions_prior?: number;
    ai_mentions_latest?: number;
    warn_events_matched?: number;
    warn_workers_affected?: number;
    ats_live_feeds?: number;
    ats_total_open_roles?: number;
    proxy_ratios_tracked?: number;
    median_ceo_pay_ratio?: number | null;
    bonus_modifiers_removed?: number;
    high_say_on_pay_dissent?: number;
    leadership_rosters_tracked?: number;
    silent_exec_exits_detected?: number;
    leadership_pages_live?: number;
    leadership_page_changes?: number;
    dol_lca_tracked?: number;
    dol_lca_certified_latest?: number;
    form4_discretionary_sale_usd?: number;
    form4_10b5_1_filtered_usd?: number;
    nlrb_open_cases_sampled?: number;
    nlrb_union_petitions_12m?: number;
    contradictions_detected?: number;
    high_contradictions_detected?: number;
    debates_generated?: number;
    editorial_notes_saved?: number;
    taxonomy_counts?: Record<ExTaxonomy, number>;
  };
  weekly_dispatch?: WeeklyDispatch | null;
  weekly_diff?: WeeklyDiff | null;
  calibration_ledger?: CalibrationLedger | null;
  sectors: SectorSummary[];
  companies: CompanyRecord[];
}
