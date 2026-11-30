import React, { useEffect, useMemo, useState } from 'react';
import { ExternalLink, ShieldCheck, X } from 'lucide-react';
import { CompanyRecord, EditorialNote, ExTaxonomy, SignalEvent } from '../types';
import { Seismograph } from './Seismograph';
import { effectiveTaxonomy, taxonomyTone } from './BriefingView';

export type LedgerTab = 'debate' | 'verified' | 'say_vs_do' | 'all' | 'anchors';

const TAXONOMY_OPTIONS: ExTaxonomy[] = [
  'Healthy Reset',
  'Managed Transition',
  'Acute Strain',
  'Structural Rot',
];

interface DossierDrawerProps {
  company: CompanyRecord;
  showNoise: boolean;
  initialTab?: LedgerTab;
  notesEditable?: boolean;
  onClose: () => void;
  onNoteSaved?: (companyId: string, note: EditorialNote | null) => void;
}

function categoryBadge(ev: SignalEvent): { label: string; tone: 'vermilion' | 'ochre' | 'teal' | 'stone' } {
  if (ev.skeptic_status === 'downgraded_routine') {
    return { label: 'Filtered Noise', tone: 'stone' };
  }
  switch (ev.signal_category) {
    case 'restructuring_exit':
      return { label: 'Restructuring / Exit', tone: 'vermilion' };
    case 'layoff_warn':
      return { label: 'State WARN Layoff', tone: 'vermilion' };
    case 'asset_impairment':
      return { label: 'Impairment', tone: 'vermilion' };
    case 'exec_departure':
      return { label: 'Leadership Exit', tone: 'ochre' };
    case 'exec_appointment':
      return { label: 'Appointment', tone: 'teal' };
    case 'human_capital_filing':
      return { label: 'Annual Anchor', tone: 'stone' };
    default:
      return { label: 'Governance', tone: 'stone' };
  }
}

export const DossierDrawer: React.FC<DossierDrawerProps> = ({
  company,
  showNoise,
  initialTab = 'debate',
  notesEditable = false,
  onClose,
  onNoteSaved,
}) => {
  const [tab, setTab] = useState<LedgerTab>(initialTab);
  const [selectedMonth, setSelectedMonth] = useState<string | null>(null);
  const [draftTax, setDraftTax] = useState<ExTaxonomy | null>(company.editorial_note?.taxonomy ?? null);
  const [draftConviction, setDraftConviction] = useState<'high' | 'medium' | 'watch'>(
    company.editorial_note?.conviction ?? 'medium',
  );
  const [draftHeadline, setDraftHeadline] = useState<string>(company.editorial_note?.headline ?? '');
  const [draftBody, setDraftBody] = useState<string>(company.editorial_note?.note_body ?? '');
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
  const [saveErr, setSaveErr] = useState<string>('');

  // Reset form drafts ONLY when switching companies (never clobber user typing or save banner on save ack!)
  useEffect(() => {
    setTab(initialTab);
    setSelectedMonth(null);
    setDraftTax(company.editorial_note?.taxonomy ?? null);
    setDraftConviction(company.editorial_note?.conviction ?? 'medium');
    setDraftHeadline(company.editorial_note?.headline ?? '');
    setDraftBody(company.editorial_note?.note_body ?? '');
    setSaveState('idle');
    setSaveErr('');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [company.id, initialTab]);

  const handleSaveNote = async (clearAll = false) => {
    setSaveState('saving');
    setSaveErr('');
    const payload = clearAll
      ? { company_id: company.id, taxonomy: null, conviction: 'medium', headline: '', note_body: '' }
      : {
          company_id: company.id,
          taxonomy: draftTax,
          conviction: draftConviction,
          headline: draftHeadline,
          note_body: draftBody,
        };
    try {
      const res = await fetch('/api/editorial-note', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const ct = (res.headers.get('content-type') || '').toLowerCase();
      if (!ct.includes('application/json')) {
        throw new Error('Local edit API unavailable in static mode');
      }
      const data = (await res.json()) as { ok?: boolean; note?: EditorialNote | null; error?: string };
      if (!res.ok || !data.ok) {
        throw new Error(data.error || `Save failed (${res.status})`);
      }
      if (clearAll) {
        setDraftTax(null);
        setDraftConviction('medium');
        setDraftHeadline('');
        setDraftBody('');
      }
      onNoteSaved?.(company.id, data.note ?? null);
      setSaveState('saved');
    } catch (err) {
      setSaveState('error');
      setSaveErr(err instanceof Error ? err.message : 'Local edit API unavailable in static mode');
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const counts = useMemo(() => {
    const verified = company.events.filter(
      (e) => e.skeptic_status === 'verified_turbulence' || e.skeptic_status === 'verified_transition',
    ).length;
    const all8k = company.events.filter((e) => e.skeptic_status !== 'baseline_filing').length;
    const anchors = company.events.filter((e) => e.skeptic_status === 'baseline_filing').length;
    return { verified, all8k, anchors };
  }, [company.events]);

  const filteredEvents = useMemo(() => {
    let list = company.events;
    if (tab === 'verified') {
      list = list.filter(
        (e) => e.skeptic_status === 'verified_turbulence' || e.skeptic_status === 'verified_transition',
      );
    } else if (tab === 'all') {
      list = list.filter((e) => e.skeptic_status !== 'baseline_filing');
    } else if (tab === 'anchors') {
      list = list.filter((e) => e.skeptic_status === 'baseline_filing');
    } else {
      return [];
    }
    if (selectedMonth) {
      list = list.filter((e) => e.occurred_at.startsWith(selectedMonth));
    }
    return list;
  }, [company.events, tab, selectedMonth]);

  const scoreTone =
    company.metrics.turbulence_index >= 68
      ? 'high'
      : company.metrics.turbulence_index >= 40
      ? 'active'
      : 'calm';

  const hc = company.human_capital_diff;
  const proxy = company.proxy_governance;
  const roster = company.leadership_roster;
  const debate = company.analyst_debate;
  const contradictions = company.contradictions ?? [];
  const effTax = effectiveTaxonomy(company);

  return (
    <div
      className="drawer-backdrop"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label={`${company.name} dossier`}
    >
      <div className="drawer-panel" onClick={(e) => e.stopPropagation()}>
        <div className="drawer-top">
          <div>
            <div className="specimen-title-row">
              <h2 className="specimen-name" style={{ fontSize: 32 }}>
                {company.name}
              </h2>
              <span className="specimen-ticker">{company.ticker}</span>
              <span className="mono" style={{ fontSize: 11, color: 'var(--ink-muted)' }}>
                CIK {company.cik}
              </span>
            </div>
            <div className="specimen-sub">
              {company.sector} · {company.subsector} · {company.hq_location}
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
            <div className="score-block">
              <div className={`score-num ${scoreTone}`}>{company.metrics.turbulence_index}</div>
              <span className={`regime-tag ${scoreTone}`}>{company.metrics.regime}</span>
            </div>
            <button className="drawer-close" onClick={onClose} aria-label="Close dossier">
              <X size={18} />
            </button>
          </div>
        </div>

        {/* Executive Read */}
        <div className="exec-read">
          <div className="exec-read-label">Evidence-Grounded Executive Read</div>
          <p className="exec-read-text">{company.executive_read}</p>
        </div>

        {/* Live ATS Hiring & RTO Strip (Layer 2) */}
        {company.ats_pulse && (
          <div className="dossier-ats-box">
            <div className="dossier-ats-top">
              <div>
                <span className="mono" style={{ fontSize: 10, letterSpacing: '0.08em', color: 'var(--ink-muted)' }}>
                  PUBLIC CAREER BOARD SNAPSHOT ({company.ats_pulse.ats_provider.toUpperCase()})
                </span>
                <div className="mono" style={{ fontSize: 13.5, fontWeight: 600, marginTop: 2 }}>
                  {company.ats_pulse.total_open_roles.toLocaleString('en-US')} open roles ·{' '}
                  <span style={{ color: 'var(--cobalt)' }}>
                    {company.ats_pulse.ai_role_pct.toFixed(1)}% AI/ML
                  </span>
                </div>
              </div>
              <a
                href={company.ats_pulse.source_url}
                target="_blank"
                rel="noreferrer"
                className="sec-link"
              >
                Career Board <ExternalLink size={11} />
              </a>
            </div>
            <div className="rto-bar" style={{ marginTop: 8 }}>
              {company.ats_pulse.onsite_pct > 0 && (
                <div className="rto-seg onsite" style={{ width: `${company.ats_pulse.onsite_pct}%` }} />
              )}
              {company.ats_pulse.hybrid_pct > 0 && (
                <div className="rto-seg hybrid" style={{ width: `${company.ats_pulse.hybrid_pct}%` }} />
              )}
              {company.ats_pulse.remote_pct > 0 && (
                <div className="rto-seg remote" style={{ width: `${company.ats_pulse.remote_pct}%` }} />
              )}
            </div>
            <div className="mono" style={{ fontSize: 10.5, color: 'var(--ink-muted)', marginTop: 5 }}>
              {company.ats_pulse.onsite_pct.toFixed(0)}% on-site · {company.ats_pulse.hybrid_pct.toFixed(0)}% hybrid ·{' '}
              {company.ats_pulse.remote_pct.toFixed(0)}% remote (n={company.ats_pulse.sampled_roles} sampled)
            </div>
          </div>
        )}

        {/* Proxy Governance & Silent Roster Strip (Layers 1C & 1D) */}
        {(proxy?.ceo_pay_ratio_latest || proxy?.say_on_pay_dissent_pct !== null || (roster && roster.removed.length > 0)) && (
          <div className="dossier-ats-box" style={{ borderLeft: '3px solid var(--cobalt)' }}>
            <div className="dossier-ats-top">
              <span className="mono" style={{ fontSize: 10, letterSpacing: '0.08em', color: 'var(--ink-muted)' }}>
                EXECUTIVE PAY, GOVERNANCE &amp; OFFICER ROSTER
              </span>
              <div style={{ display: 'flex', gap: 10 }}>
                {proxy?.latest_proxy_url && (
                  <a href={proxy.latest_proxy_url} target="_blank" rel="noreferrer" className="sec-link">
                    DEF 14A <ExternalLink size={11} />
                  </a>
                )}
                {proxy?.say_on_pay_url && (
                  <a href={proxy.say_on_pay_url} target="_blank" rel="noreferrer" className="sec-link">
                    5.07 Vote <ExternalLink size={11} />
                  </a>
                )}
              </div>
            </div>
            <div className="dossier-proxy-grid">
              <div>
                <div className="mini-lbl">CEO Pay Ratio</div>
                <div className="mono" style={{ fontSize: 15, fontWeight: 600 }}>
                  {proxy?.ceo_pay_ratio_latest
                    ? `${proxy.ceo_pay_ratio_latest.toLocaleString('en-US')}:1${proxy.ceo_pay_ratio_latest >= 10_000 ? '*' : ''}`
                    : '—'}
                </div>
                {proxy?.ceo_pay_ratio_latest && proxy.ceo_pay_ratio_latest >= 10_000 && (
                  <div style={{ fontSize: 10, color: 'var(--ink-muted)', marginTop: 2 }}>
                    * SEC multi-year equity grant valuation
                  </div>
                )}
              </div>
              <div>
                <div className="mini-lbl">Median Worker Pay</div>
                <div className="mono" style={{ fontSize: 15, fontWeight: 600 }}>
                  {proxy?.median_worker_pay_latest ? `$${proxy.median_worker_pay_latest.toLocaleString('en-US')}` : '—'}
                </div>
              </div>
              <div>
                <div className="mini-lbl">Say-on-Pay Dissent</div>
                <div
                  className="mono"
                  style={{
                    fontSize: 15,
                    fontWeight: 600,
                    color:
                      (proxy?.say_on_pay_dissent_pct ?? 0) >= 15
                        ? 'var(--vermilion)'
                        : proxy?.say_on_pay_dissent_pct !== null && proxy?.say_on_pay_dissent_pct !== undefined
                        ? 'var(--teal)'
                        : undefined,
                  }}
                >
                  {proxy?.say_on_pay_dissent_pct !== null && proxy?.say_on_pay_dissent_pct !== undefined
                    ? `${proxy.say_on_pay_dissent_pct.toFixed(1)}%`
                    : '—'}
                </div>
              </div>
            </div>
            {proxy?.bonus_modifier_shift === 'removed' && (
              <div style={{ marginTop: 8, fontSize: 12, color: 'var(--vermilion)', fontWeight: 600 }}>
                ⚠ Executive DEI / Culture bonus modifier removed year-over-year in DEF 14A.
              </div>
            )}
            {roster && roster.removed.length > 0 && (
              <div style={{ marginTop: 8 }}>
                <div className="mini-lbl" style={{ marginBottom: 4 }}>
                  Departed from {roster.prior_fy}→{roster.latest_fy} Executive Officer Roster:
                </div>
                <div className="officer-pill-list">
                  {roster.removed.map((o) => (
                    <span key={o.name} className="officer-chip removed" title={o.title}>
                      − {o.name} ({o.title})
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {/* Interactive 36-Month Seismograph */}
        <div className="section-kicker" style={{ marginBottom: 8 }}>
          <span className="kicker-title">36-Month Regulatory Seismograph</span>
          {selectedMonth ? (
            <button
              className="pill active"
              style={{ padding: '2px 8px', fontSize: 11 }}
              onClick={() => setSelectedMonth(null)}
            >
              Filtering {selectedMonth} ×
            </button>
          ) : (
            <span className="kicker-sub">Hover to inspect · Click any spike to filter</span>
          )}
        </div>

        <Seismograph
          data={company.monthly_waveform}
          showNoise={showNoise || tab === 'all'}
          height={118}
          onSelectMonth={(m) => {
            if (tab === 'say_vs_do' || tab === 'debate') setTab('verified');
            setSelectedMonth((prev) => (prev === m ? null : m));
          }}
        />

        {/* Metric Summary Strip */}
        <div className="specimen-metrics" style={{ marginTop: 16 }}>
          <div className="mini-metric">
            <span
              className="mini-val"
              style={{ color: company.metrics.restructuring_36m > 0 ? 'var(--vermilion)' : undefined }}
            >
              {company.metrics.restructuring_36m}
            </span>
            <span className="mini-lbl">Restructurings (36m)</span>
          </div>
          <div className="mini-metric">
            <span
              className="mini-val"
              style={{ color: company.metrics.departures_36m > 0 ? 'var(--ochre)' : undefined }}
            >
              {company.metrics.departures_36m}{' '}
              <span style={{ fontSize: 11, color: 'var(--ink-muted)', fontWeight: 400 }}>
                ({company.metrics.departures_12m} in 12m)
              </span>
            </span>
            <span className="mini-lbl">Officer &amp; Board Exits</span>
          </div>
          <div className="mini-metric">
            <span className="mini-val" style={{ color: 'var(--ink-secondary)' }}>
              {hc?.latest_headcount ? hc.latest_headcount.toLocaleString('en-US') : '—'}
              {hc?.headcount_delta_pct !== null && hc?.headcount_delta_pct !== undefined && (
                <span
                  style={{
                    fontSize: 11,
                    marginLeft: 5,
                    color: hc.headcount_delta_pct < 0 ? 'var(--vermilion)' : 'var(--teal)',
                  }}
                >
                  {hc.headcount_delta_pct > 0 ? '+' : ''}
                  {hc.headcount_delta_pct.toFixed(1)}%
                </span>
              )}
            </span>
            <span className="mini-lbl">10-K Headcount YoY</span>
          </div>
        </div>

        {/* Signal Ledger Tabs */}
        <div className="ledger-tabs">
          <button
            className={`pill ${tab === 'debate' ? 'active' : ''}`}
            onClick={() => setTab('debate')}
          >
            Bull vs. Bear &amp; EX Notes{contradictions.length > 0 ? ` (${contradictions.length})` : ''}
          </button>
          <button
            className={`pill ${tab === 'verified' ? 'active' : ''}`}
            onClick={() => setTab('verified')}
          >
            Verified Filings ({counts.verified})
          </button>
          <button
            className={`pill ${tab === 'say_vs_do' ? 'active' : ''}`}
            onClick={() => setTab('say_vs_do')}
          >
            Say vs. Do · 10-K Diff{hc ? ` (${hc.rhetoric_shift_score})` : ''}
          </button>
          <button className={`pill ${tab === 'all' ? 'active' : ''}`} onClick={() => setTab('all')}>
            All 8-Ks incl. Filtered ({counts.all8k})
          </button>
          <button
            className={`pill ${tab === 'anchors' ? 'active' : ''}`}
            onClick={() => setTab('anchors')}
          >
            10-K &amp; Proxy ({counts.anchors})
          </button>
        </div>

        {/* Stage 2: Rival Bull vs. Bear Debate, Cross-Signal Contradictions & James's EX Notes */}
        {tab === 'debate' ? (
          <div className="hc-diff-panel">
            {/* 1. Partner Sign-Off & Executive Review */}
            <div className="ex-notes-panel">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                <div className="exec-read-label" style={{ margin: 0 }}>
                  {notesEditable ? 'Partner Sign-Off & Executive Thesis Note' : 'Partner-Signed Executive Review'}
                </div>
                {effTax.source === 'editor' && effTax.label ? (
                  <span className={`tax-badge tone-${taxonomyTone(effTax.label)}`}>
                    ★ Signed: {effTax.label}
                  </span>
                ) : (
                  <span className="tax-badge tone-neutral">
                    Unsigned Public Preview
                  </span>
                )}
              </div>

              {notesEditable ? (
                <>
                  <div className="ex-tax-picker" role="group" aria-label="EX Taxonomy classification">
                    {TAXONOMY_OPTIONS.map((opt) => {
                      const selected = draftTax === opt;
                      return (
                        <button
                          key={opt}
                          type="button"
                          className={`pill ${selected ? 'active' : ''}`}
                          onClick={() => {
                            setDraftTax(selected ? null : opt);
                            setSaveState('idle');
                          }}
                        >
                          {opt}
                        </button>
                      );
                    })}
                    <select
                      className="sort-select"
                      value={draftConviction}
                      onChange={(e) => {
                        setDraftConviction(e.target.value as 'high' | 'medium' | 'watch');
                        setSaveState('idle');
                      }}
                      aria-label="Conviction level"
                    >
                      <option value="high">Conviction: High</option>
                      <option value="medium">Conviction: Medium</option>
                      <option value="watch">Conviction: Watch</option>
                    </select>
                  </div>

                  <input
                    type="text"
                    className="ex-input"
                    value={draftHeadline}
                    maxLength={180}
                    onChange={(e) => {
                      setDraftHeadline(e.target.value);
                      setSaveState('idle');
                    }}
                    placeholder="One-line executive thesis headline (e.g., 'Turnaround strain masking retail store culture drag')…"
                    aria-label="Executive note headline"
                  />

                  <textarea
                    className="ex-textarea"
                    value={draftBody}
                    maxLength={4000}
                    onChange={(e) => {
                      setDraftBody(e.target.value);
                      setSaveState('idle');
                    }}
                    placeholder="Your seasoned EX judgment, pattern-recognition notes, or board-level takeaway (saved atomically to SQLite & data/editorial_notes.json)…"
                    aria-label="Executive note body"
                  />

                  <div className="ex-notes-actions">
                    <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                      <button
                        type="button"
                        className="pill active"
                        disabled={saveState === 'saving'}
                        onClick={() => handleSaveNote(false)}
                      >
                        {saveState === 'saving' ? 'Saving & syncing…' : 'Save EX Note'}
                      </button>
                      {(company.editorial_note || draftTax || draftHeadline || draftBody) && (
                        <button
                          type="button"
                          className="pill"
                          disabled={saveState === 'saving'}
                          onClick={() => handleSaveNote(true)}
                        >
                          Clear Override
                        </button>
                      )}
                    </div>
                    <span className="mono" style={{ fontSize: 11, color: saveState === 'error' ? 'var(--vermilion)' : 'var(--teal)' }}>
                      {saveState === 'saved' && '✓ Saved & synced to SQLite + atlas.json'}
                      {saveState === 'error' && `⚠ ${saveErr}`}
                      {saveState === 'idle' && company.editorial_note?.updated_at && `Last saved ${new Date(company.editorial_note.updated_at).toLocaleDateString()}`}
                    </span>
                  </div>
                </>
              ) : company.editorial_note ? (
                <div>
                  {company.editorial_note.headline && (
                    <div className="serif" style={{ fontSize: 16, fontWeight: 600, marginBottom: 4 }}>
                      {company.editorial_note.headline}
                    </div>
                  )}
                  {company.editorial_note.note_body && (
                    <p style={{ margin: 0, fontSize: 13, lineHeight: 1.5, color: 'var(--ink-secondary)' }}>
                      {company.editorial_note.note_body}
                    </p>
                  )}
                  <div className="mono" style={{ fontSize: 10.5, color: 'var(--ink-muted)', marginTop: 6 }}>
                    Partner-signed executive review
                  </div>
                </div>
              ) : (
                <p className="clause-empty">
                  Unsigned public preview — partner-signed verdicts, management-meeting questions, and internal record
                  checklists are delivered in private 72-hour target briefs.
                </p>
              )}
            </div>

            {/* 2. Deterministic Filing Divergences & Operating Context */}
            {contradictions.length > 0 && (
              <div>
                <div className="kicker-title" style={{ marginBottom: 8 }}>
                  Primary-Source Divergences &amp; Operating Context ({contradictions.length})
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  {contradictions.map((item) => {
                    const isDiv = (item.signal_class ?? 'context') === 'divergence';
                    return (
                      <div key={item.id} className={`contradiction-card sev-${item.severity}`} style={{ cursor: 'default' }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginBottom: 4 }}>
                          <div className="contradiction-title" style={{ margin: 0 }}>{item.title}</div>
                          <span className={`event-badge ${isDiv ? 'vermilion' : 'stone'}`}>
                            {isDiv ? 'Primary Divergence' : 'Operating Context'}
                          </span>
                        </div>
                        <div className="contradiction-split">
                          <div className="contradiction-col">
                            <span className="contradiction-lbl">Filing / Disclosure Baseline</span>
                            <p>{item.claim_side}</p>
                          </div>
                          <div className="contradiction-col reality">
                            <span className="contradiction-lbl">Cross-Checked Primary Record</span>
                            <p>{item.reality_side}</p>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* 3. Rival Bull vs. Bear Analyst Debate */}
            {debate ? (
              <>
                <div className="debate-columns">
                  <div className="debate-box bull">
                    <span className="debate-tag bull">BULL CASE · CREDIBLE ALTERNATIVE</span>
                    <p className="debate-thesis">{debate.bull_thesis}</p>
                    <ul className="debate-points">
                      {debate.bull_points.map((pt, idx) => (
                        <li key={idx}>{pt}</li>
                      ))}
                    </ul>
                  </div>
                  <div className="debate-box bear">
                    <span className="debate-tag bear">BEAR CASE · DILIGENCE RISK</span>
                    <p className="debate-thesis">{debate.bear_thesis}</p>
                    <ul className="debate-points">
                      {debate.bear_points.map((pt, idx) => (
                        <li key={idx}>{pt}</li>
                      ))}
                    </ul>
                  </div>
                </div>

                <div className="editor-verdict-box">
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 6 }}>
                    <span className="exec-read-label" style={{ margin: 0 }}>
                      AI Bull vs. Bear Stress-Test ({debate.confidence} confidence · {debate.is_stale ? '⚠ Refresh needed' : 'Filing-grounded pre-review'})
                    </span>
                    <span className={`tax-badge tone-${taxonomyTone(debate.suggested_taxonomy)}`}>
                      AI Stress-Test: {debate.suggested_taxonomy}
                    </span>
                  </div>
                  <p className="serif" style={{ fontSize: 16, lineHeight: 1.5, margin: 0, color: 'var(--ink)' }}>
                    {debate.editor_verdict}
                  </p>
                  <div className="watch-metric-strip">
                    <span className="mono" style={{ fontSize: 10.5, textTransform: 'uppercase', letterSpacing: '0.06em', color: 'var(--ink-muted)', marginRight: 8 }}>
                      90-Day Watch Metric:
                    </span>
                    <strong>{debate.key_watch_metric}</strong>
                  </div>
                </div>
              </>
            ) : (
              <p className="clause-empty">Rival Bull vs. Bear debate has not yet been generated for this company.</p>
            )}
          </div>
        ) : tab === 'say_vs_do' ? (
          hc ? (
            <div className="hc-diff-panel">
              <div className="hc-header-bar">
                <div className="mono" style={{ fontSize: 11, color: 'var(--ink-secondary)' }}>
                  ITEM 1 HUMAN CAPITAL COMPARISON · <strong>{hc.prior_fy}</strong> →{' '}
                  <strong>{hc.latest_fy}</strong>
                </div>
                <div style={{ display: 'flex', gap: 12 }}>
                  <a href={hc.prior_url} target="_blank" rel="noreferrer" className="sec-link">
                    {hc.prior_fy} 10-K <ExternalLink size={11} />
                  </a>
                  <a href={hc.latest_url} target="_blank" rel="noreferrer" className="sec-link">
                    {hc.latest_fy} 10-K <ExternalLink size={11} />
                  </a>
                </div>
              </div>

              <div className="hc-headline-box">
                <div className="exec-read-label">Rhetoric &amp; Headcount Verdict</div>
                <p className="serif" style={{ fontSize: 17, margin: 0, lineHeight: 1.42 }}>
                  {hc.headline}
                </p>
              </div>

              <div className="hc-kpi-row">
                <div className="hc-kpi">
                  <span className="hc-kpi-label">Reported Headcount</span>
                  <span className="hc-kpi-val mono">
                    {hc.prior_headcount ? hc.prior_headcount.toLocaleString('en-US') : '—'} →{' '}
                    {hc.latest_headcount ? hc.latest_headcount.toLocaleString('en-US') : '—'}
                  </span>
                  {hc.headcount_delta_pct !== null && (
                    <span
                      className={`delta-chip ${
                        hc.headcount_delta_pct <= -3
                          ? 'vermilion'
                          : hc.headcount_delta_pct >= 3
                          ? 'teal'
                          : 'muted'
                      }`}
                    >
                      {hc.headcount_delta_pct > 0 ? '+' : ''}
                      {hc.headcount_delta_pct.toFixed(1)}% YoY
                    </span>
                  )}
                </div>

                <div className="hc-kpi">
                  <span className="hc-kpi-label">Disclosure Length</span>
                  <span className="hc-kpi-val mono">
                    {hc.prior_word_count.toLocaleString('en-US')} →{' '}
                    {hc.latest_word_count.toLocaleString('en-US')} words
                  </span>
                  <span className="delta-chip muted">
                    {hc.word_delta_pct > 0 ? '+' : ''}
                    {hc.word_delta_pct}% length
                  </span>
                </div>

                <div className="hc-kpi">
                  <span className="hc-kpi-label">Rhetoric Shift Score</span>
                  <span
                    className="hc-kpi-val mono"
                    style={{
                      color:
                        hc.rhetoric_shift_score >= 40
                          ? 'var(--vermilion)'
                          : hc.rhetoric_shift_score >= 20
                          ? 'var(--ochre)'
                          : 'var(--teal)',
                    }}
                  >
                    {hc.rhetoric_shift_score} / 100
                  </span>
                  <span className="delta-chip muted">
                    +{hc.added_clauses.length} / -{hc.dropped_clauses.length} key clauses
                  </span>
                </div>
              </div>

              {/* 6-Theme Rhetoric Shift Grid */}
              <div className="kicker-title" style={{ margin: '18px 0 10px' }}>
                Thematic Mention Shifts ({hc.prior_fy} vs. {hc.latest_fy})
              </div>
              <div className="theme-grid">
                {hc.themes.map((t) => {
                  const maxVal = Math.max(1, t.prior, t.latest);
                  const deltaClass =
                    t.key === 'dei_belonging' && t.delta < 0
                      ? 'vermilion'
                      : t.delta > 0
                      ? 'cobalt'
                      : t.delta < 0
                      ? 'ochre'
                      : 'muted';
                  return (
                    <div key={t.key} className="theme-card">
                      <div className="theme-card-top">
                        <span className="theme-name">{t.label}</span>
                        <span className="mono" style={{ fontSize: 12 }}>
                          {t.prior}→<strong>{t.latest}</strong>
                          {t.delta !== 0 && (
                            <span className={`delta-chip ${deltaClass}`} style={{ marginLeft: 6 }}>
                              {t.delta > 0 ? `+${t.delta}` : t.delta}
                            </span>
                          )}
                        </span>
                      </div>
                      <div className="theme-bars">
                        <div className="theme-bar-track" title={`${hc.prior_fy}: ${t.prior}`}>
                          <div
                            className="theme-bar-fill prior"
                            style={{ width: `${(t.prior / maxVal) * 100}%` }}
                          />
                        </div>
                        <div className="theme-bar-track" title={`${hc.latest_fy}: ${t.latest}`}>
                          <div
                            className={`theme-bar-fill latest ${deltaClass}`}
                            style={{ width: `${(t.latest / maxVal) * 100}%` }}
                          />
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* Verbatim Dropped vs. Added Clauses */}
              <div className="clause-section">
                <div className="kicker-title" style={{ color: 'var(--vermilion)', marginBottom: 8 }}>
                  Quietly Dropped After {hc.prior_fy} ({hc.dropped_clauses.length})
                </div>
                {hc.dropped_clauses.length === 0 ? (
                  <p className="clause-empty">No high-signal clauses removed year-over-year.</p>
                ) : (
                  hc.dropped_clauses.map((cl, idx) => (
                    <div key={idx} className="clause-card dropped">
                      <div className="clause-tags">
                        <span className="event-badge vermilion">Removed</span>
                        {cl.themes.map((tg) => (
                          <span key={tg} className="event-badge stone">
                            {tg}
                          </span>
                        ))}
                      </div>
                      <p className="clause-text">“{cl.text}”</p>
                    </div>
                  ))
                )}
              </div>

              <div className="clause-section">
                <div className="kicker-title" style={{ color: 'var(--teal)', marginBottom: 8 }}>
                  Quietly Added in {hc.latest_fy} ({hc.added_clauses.length})
                </div>
                {hc.added_clauses.length === 0 ? (
                  <p className="clause-empty">No high-signal clauses newly introduced year-over-year.</p>
                ) : (
                  hc.added_clauses.map((cl, idx) => (
                    <div key={idx} className="clause-card added">
                      <div className="clause-tags">
                        <span className="event-badge teal">Added</span>
                        {cl.themes.map((tg) => (
                          <span key={tg} className="event-badge stone">
                            {tg}
                          </span>
                        ))}
                      </div>
                      <p className="clause-text">“{cl.text}”</p>
                    </div>
                  ))
                )}
              </div>
            </div>
          ) : (
            <div className="event-card" style={{ color: 'var(--ink-muted)', fontSize: 13 }}>
              10-K Human Capital comparison not yet available for this company.
            </div>
          )
        ) : filteredEvents.length === 0 ? (
          <div className="event-card" style={{ color: 'var(--ink-muted)', fontSize: 13 }}>
            No signal events in this view{selectedMonth ? ` for ${selectedMonth}` : ''}.
          </div>
        ) : (
          filteredEvents.map((ev) => {
            const badge = categoryBadge(ev);
            return (
              <article key={ev.id} className={`event-card cat-${ev.signal_category}`}>
                <div className="event-meta-row">
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <span style={{ color: 'var(--ink)', fontWeight: 600 }}>{ev.occurred_at}</span>
                    <span>·</span>
                    <span>
                      {ev.source_type === 'sec_8k'
                        ? `Form 8-K (Item ${ev.item_codes})`
                        : ev.item_codes}
                    </span>
                    <span className={`event-badge ${badge.tone}`}>{badge.label}</span>
                  </div>
                  {ev.severity > 0 && (
                    <span style={{ fontWeight: 600, color: 'var(--ink)' }}>
                      Weight {ev.severity}/100
                    </span>
                  )}
                </div>

                <h3 className="event-title">{ev.title}</h3>
                <p className="event-summary">{ev.summary}</p>

                {ev.raw_excerpt && <blockquote className="event-excerpt">“{ev.raw_excerpt}”</blockquote>}

                <div className="skeptic-box">
                  <div style={{ display: 'flex', alignItems: 'flex-start', gap: 6, flex: 1 }}>
                    <ShieldCheck size={14} style={{ marginTop: 1, flexShrink: 0, color: 'var(--teal)' }} />
                    <span>{ev.skeptic_note}</span>
                  </div>
                  <a
                    href={ev.primary_source_url}
                    target="_blank"
                    rel="noreferrer"
                    className="sec-link"
                  >
                    {ev.source_type === 'warn_notice' ? 'State WARN File' : 'SEC Filing'}{' '}
                    <ExternalLink size={12} />
                  </a>
                </div>
              </article>
            );
          })
        )}

        {/* Universal SignalEvent Spine Status */}
        <div
          style={{
            marginTop: 26,
            paddingTop: 16,
            borderTop: '1px solid var(--rule-strong)',
            fontSize: 12,
            color: 'var(--ink-muted)',
          }}
        >
          <div
            className="mono"
            style={{ fontSize: 10, textTransform: 'uppercase', letterSpacing: '0.08em', marginBottom: 6 }}
          >
            SignalEvent Spine Plug-In Slots ({company.ticker})
          </div>
          <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap' }}>
            <span>
              ● <strong style={{ color: 'var(--teal)' }}>v1 SEC 8-K + 10-K Diffs:</strong> Live
            </span>
            <span>
              ● <strong style={{ color: 'var(--teal)' }}>v2 WARN + ATS Hiring/RTO:</strong>{' '}
              {company.ats_pulse ? `${company.ats_pulse.ats_provider} live` : 'WARN live · ATS gated'}
            </span>
            <span>
              ○ <strong style={{ color: 'var(--ochre)' }}>v3 Sector Scale (25+):</strong> {company.sector} seeded
            </span>
          </div>
        </div>
      </div>
    </div>
  );
};
