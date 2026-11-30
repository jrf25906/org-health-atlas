import React, { useMemo, useState } from 'react';
import { ArrowUpRight } from 'lucide-react';
import { CompanyRecord, ContradictionItem, ExTaxonomy } from '../types';

interface BriefingViewProps {
  companies: CompanyRecord[];
  onOpenDebate: (company: CompanyRecord) => void;
}

const TAXONOMY_ORDER: ExTaxonomy[] = [
  'Structural Rot',
  'Acute Strain',
  'Managed Transition',
  'Healthy Reset',
];

export function effectiveTaxonomy(c: CompanyRecord): {
  label: ExTaxonomy | null;
  source: 'editor' | 'ai_draft' | null;
} {
  if (c.editorial_note?.taxonomy) {
    return { label: c.editorial_note.taxonomy, source: 'editor' };
  }
  if (c.analyst_debate?.suggested_taxonomy) {
    return { label: c.analyst_debate.suggested_taxonomy, source: 'ai_draft' };
  }
  return { label: null, source: null };
}

export function disclosureProfile(c: CompanyRecord): {
  label: string;
  tone: 'strain' | 'transition' | 'reset';
} {
  const m = c.metrics;
  const hcDelta = c.human_capital_diff?.headcount_delta_pct ?? 0;
  const highDiv = (c.contradictions ?? []).filter(
    (x) => x.severity === 'high' && (x.signal_class ?? 'context') === 'divergence',
  ).length;
  if (m.restructuring_12m >= 2 || m.departures_12m >= 4 || m.turbulence_index >= 72 || highDiv >= 2 || hcDelta <= -10) {
    return { label: 'Elevated Filing Activity', tone: 'strain' };
  }
  if (m.restructuring_36m >= 1 || m.departures_12m >= 2 || m.turbulence_index >= 45) {
    return { label: 'Active Transition', tone: 'transition' };
  }
  return { label: 'Routine Disclosure', tone: 'reset' };
}

export function taxonomyTone(tax: ExTaxonomy | null): string {
  switch (tax) {
    case 'Structural Rot':
      return 'rot';
    case 'Acute Strain':
      return 'strain';
    case 'Managed Transition':
      return 'transition';
    case 'Healthy Reset':
      return 'reset';
    default:
      return 'neutral';
  }
}

const CODE_LABELS: Record<string, string> = {
  silent_shrink: 'WARN Without 2.05',
  cut_and_reload: 'Hiring + Layoffs',
  insider_divergence: 'Officer Form 4 Sales',
  rhetoric_retreat: 'DEI Rate Decline',
  frontline_below_sec: 'Active NLRB Docket',
  quiet_bench_drain: 'Roster Change (No 5.02)',
  shareholder_pay_revolt: 'Say-on-Pay Dissent',
  ai_pivot_vs_headcount: 'AI Rise + Contraction',
  lca_hub_shift: 'DOL LCA Hub Shift',
};

export const BriefingView: React.FC<BriefingViewProps> = ({ companies, onOpenDebate }) => {
  const [selectedTax, setSelectedTax] = useState<ExTaxonomy | 'ALL'>('ALL');
  const [selectedClass, setSelectedClass] = useState<'all' | 'divergence' | 'context'>('all');
  const [selectedCode, setSelectedCode] = useState<string>('ALL');

  const taxCounts = useMemo(() => {
    const counts: Record<ExTaxonomy, number> = {
      'Structural Rot': 0,
      'Acute Strain': 0,
      'Managed Transition': 0,
      'Healthy Reset': 0,
    };
    for (const c of companies) {
      const eff = effectiveTaxonomy(c);
      if (eff.label) counts[eff.label] += 1;
    }
    return counts;
  }, [companies]);

  const allContradictions = useMemo(() => {
    const rows: Array<{ company: CompanyRecord; item: ContradictionItem }> = [];
    for (const c of companies) {
      for (const item of c.contradictions ?? []) {
        rows.push({ company: c, item });
      }
    }
    rows.sort((a, b) => {
      const aDiv = (a.item.signal_class ?? 'context') === 'divergence' ? 0 : 1;
      const bDiv = (b.item.signal_class ?? 'context') === 'divergence' ? 0 : 1;
      if (aDiv !== bDiv) return aDiv - bDiv;
      if (a.item.severity !== b.item.severity) {
        return a.item.severity === 'high' ? -1 : 1;
      }
      return b.company.metrics.turbulence_index - a.company.metrics.turbulence_index;
    });
    return rows;
  }, [companies]);

  const divergenceCount = useMemo(
    () => allContradictions.filter((r) => (r.item.signal_class ?? 'context') === 'divergence').length,
    [allContradictions],
  );
  const contextCount = allContradictions.length - divergenceCount;

  const classFilteredContradictions = useMemo(() => {
    if (selectedClass === 'all') return allContradictions;
    return allContradictions.filter((r) => (r.item.signal_class ?? 'context') === selectedClass);
  }, [allContradictions, selectedClass]);

  const codeCounts = useMemo(() => {
    const map: Record<string, number> = {};
    for (const r of classFilteredContradictions) {
      map[r.item.code] = (map[r.item.code] || 0) + 1;
    }
    return map;
  }, [classFilteredContradictions]);

  const visibleContradictions = useMemo(() => {
    if (selectedCode === 'ALL') return classFilteredContradictions;
    return classFilteredContradictions.filter((r) => r.item.code === selectedCode);
  }, [classFilteredContradictions, selectedCode]);

  const visibleCompanies = useMemo(() => {
    const filtered =
      selectedTax === 'ALL'
        ? companies
        : companies.filter((c) => effectiveTaxonomy(c).label === selectedTax);
    return [...filtered].sort((a, b) => {
      const aOrd = TAXONOMY_ORDER.indexOf(effectiveTaxonomy(a).label ?? 'Healthy Reset');
      const bOrd = TAXONOMY_ORDER.indexOf(effectiveTaxonomy(b).label ?? 'Healthy Reset');
      if (aOrd !== bOrd) return aOrd - bOrd;
      return b.metrics.turbulence_index - a.metrics.turbulence_index;
    });
  }, [companies, selectedTax]);

  const highCount = allContradictions.filter((r) => r.item.severity === 'high').length;
  const editorLockedCount = companies.filter((c) => c.editorial_note?.taxonomy).length;

  return (
    <div className="weather-stack">
      {/* Section 1: EX Taxonomy Distribution Strip */}
      <section className="matrix-wrap" aria-label="EX Taxonomy & Analyst Verdicts">
        <div className="weather-head">
          <div>
            <div className="kicker-title">
              Bull vs. Bear Primary-Source Stress-Test Desk
            </div>
            <p className="matrix-sub">
              Every company is cross-examined through a rival <strong>Bull vs. Bear</strong> filing review.{' '}
              <strong>★ Signed</strong> badges reflect partner-reviewed executive calls;{' '}
              <strong>AI Stress-Test</strong> rows are automated pre-review previews (private 72-hour briefs include
              partner sign-off and management-meeting agendas).
            </p>
          </div>
          <div className="weather-stat-box">
            <span className="mono" style={{ fontSize: 22, fontWeight: 600, color: 'var(--ink)' }}>
              {editorLockedCount}/{companies.length}
            </span>
            <span className="mini-lbl">Partner-Signed Reviews</span>
          </div>
        </div>

        <div className="taxonomy-strip">
          {TAXONOMY_ORDER.map((tax) => {
            const active = selectedTax === tax;
            const tone = taxonomyTone(tax);
            return (
              <button
                key={tax}
                type="button"
                className={`taxonomy-card tone-${tone} ${active ? 'active' : ''}`}
                onClick={() => setSelectedTax(active ? 'ALL' : tax)}
              >
                <div className="taxonomy-card-top">
                  <span className={`tax-badge tone-${tone}`}>{tax}</span>
                  <span className="mono" style={{ fontSize: 22, fontWeight: 600 }}>
                    {taxCounts[tax]}
                  </span>
                </div>
                <div className="taxonomy-card-desc">
                  {tax === 'Structural Rot' && 'Compounding multi-layer breakdown across leadership, layoffs & friction'}
                  {tax === 'Acute Strain' && 'Active high-severity restructuring, C-suite upheaval, or sharp contraction'}
                  {tax === 'Managed Transition' && 'Orderly succession, workforce reshaping, or scale-contained adjustments'}
                  {tax === 'Healthy Reset' && 'Disciplined modernization or structurally calm primary-source profile'}
                </div>
              </button>
            );
          })}
        </div>

        <div className="matrix-scroll" style={{ marginTop: 14 }}>
          <table className="matrix-table">
            <thead>
              <tr>
                <th>Company</th>
                <th>EX Classification</th>
                <th>Bull vs. Bear Core Tension</th>
                <th>90-Day Primary Watch Metric</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {visibleCompanies.map((c) => {
                const eff = effectiveTaxonomy(c);
                const tone = taxonomyTone(eff.label);
                const d = c.analyst_debate;
                const note = c.editorial_note;
                const contrCount = (c.contradictions ?? []).length;
                return (
                  <tr key={c.id} className="matrix-row" onClick={() => onOpenDebate(c)}>
                    <td style={{ minWidth: 165 }}>
                      <div className="matrix-comp">
                        <span className="serif" style={{ fontSize: 16, fontWeight: 500 }}>
                          {c.name}
                        </span>
                        <span className="specimen-ticker">{c.ticker}</span>
                      </div>
                      <div className="mono" style={{ fontSize: 11, color: 'var(--ink-muted)', marginTop: 2 }}>
                        Index {c.metrics.turbulence_index} · {contrCount} contradiction{contrCount === 1 ? '' : 's'}
                      </div>
                    </td>
                    <td style={{ whiteSpace: 'nowrap' }}>
                      {eff.source === 'editor' && eff.label ? (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 4, alignItems: 'flex-start' }}>
                          <span className={`tax-badge tone-${tone}`}>{eff.label}</span>
                          <span className="mono" style={{ fontSize: 10, color: 'var(--ink)' }}>
                            ★ Partner Signed
                          </span>
                        </div>
                      ) : eff.label ? (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 4, alignItems: 'flex-start' }}>
                          <span className={`tax-badge tone-${disclosureProfile(c).tone}`}>
                            {disclosureProfile(c).label}
                          </span>
                          <span className="mono" style={{ fontSize: 10, color: 'var(--ink-muted)' }}>
                            AI Stress-Test: {eff.label}
                          </span>
                        </div>
                      ) : (
                        <span className="mono" style={{ fontSize: 11, color: 'var(--ink-muted)' }}>
                          Unclassified
                        </span>
                      )}
                    </td>
                    <td style={{ maxWidth: 420 }}>
                      {note?.headline && (
                        <div style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ink)', marginBottom: 4 }}>
                          Editor Note: {note.headline}
                        </div>
                      )}
                      {d ? (
                        <div className="debate-mini-stack">
                          <div className="debate-mini-line">
                            <span className="debate-tag bull">BULL</span> {d.bull_thesis}
                          </div>
                          <div className="debate-mini-line">
                            <span className="debate-tag bear">BEAR</span> {d.bear_thesis}
                          </div>
                        </div>
                      ) : (
                        <span style={{ fontSize: 12, color: 'var(--ink-muted)' }}>
                          Debate pending pipeline refresh.
                        </span>
                      )}
                    </td>
                    <td style={{ maxWidth: 240, fontSize: 12, color: 'var(--ink-secondary)' }}>
                      {d?.key_watch_metric || '—'}
                    </td>
                    <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                      <span className="open-link">
                        Debate <ArrowUpRight size={13} />
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      {/* Section 2: Deterministic Filing Divergences & Operating Context */}
      <section className="matrix-wrap" aria-label="Primary-Source Divergences and Operating Context">
        <div className="weather-head">
          <div>
            <div className="kicker-title">
              Primary-Source Divergences ({divergenceCount}) &amp; Operating Context ({contextCount})
            </div>
            <p className="matrix-sub">
              Separates strict filing-vs-filing <strong>Primary Divergences</strong> (WARN without Item 2.05, 10-K
              officer roster departures without Item 5.02, discretionary officer Form 4 sales into strain, high
              Say-on-Pay dissent) from <strong>Operating Context</strong> (hiring-plus-layoff churn, NLRB activity,
              10-K rhetoric shifts, and DOL LCA hub shifts).
            </p>
          </div>
          <div className="weather-stat-box">
            <span className="mono" style={{ fontSize: 22, fontWeight: 600, color: 'var(--vermilion)' }}>
              {divergenceCount}
            </span>
            <span className="mini-lbl">Primary Divergences ({highCount} high-sev total)</span>
          </div>
        </div>

        <div className="filter-pills" style={{ marginBottom: 10 }}>
          <button
            className={`pill ${selectedClass === 'all' ? 'active' : ''}`}
            onClick={() => {
              setSelectedClass('all');
              setSelectedCode('ALL');
            }}
          >
            All Signals ({allContradictions.length})
          </button>
          <button
            className={`pill ${selectedClass === 'divergence' ? 'active' : ''}`}
            onClick={() => {
              setSelectedClass('divergence');
              setSelectedCode('ALL');
            }}
          >
            Primary Divergences ({divergenceCount})
          </button>
          <button
            className={`pill ${selectedClass === 'context' ? 'active' : ''}`}
            onClick={() => {
              setSelectedClass('context');
              setSelectedCode('ALL');
            }}
          >
            Operating Context ({contextCount})
          </button>
        </div>

        <div className="filter-pills" style={{ marginBottom: 14 }}>
          <button
            className={`pill ${selectedCode === 'ALL' ? 'active' : ''}`}
            onClick={() => setSelectedCode('ALL')}
          >
            All Rules ({classFilteredContradictions.length})
          </button>
          {Object.entries(codeCounts)
            .sort((a, b) => b[1] - a[1])
            .map(([code, cnt]) => (
              <button
                key={code}
                className={`pill ${selectedCode === code ? 'active' : ''}`}
                onClick={() => setSelectedCode(code)}
              >
                {CODE_LABELS[code] || code} ({cnt})
              </button>
            ))}
        </div>

        {visibleContradictions.length === 0 ? (
          <p className="clause-empty">No cross-signal flags matched the current sector/filter.</p>
        ) : (
          <div className="contradiction-grid">
            {visibleContradictions.map(({ company, item }) => {
              const isDiv = (item.signal_class ?? 'context') === 'divergence';
              return (
                <article
                  key={item.id}
                  className={`contradiction-card sev-${item.severity}`}
                  onClick={() => onOpenDebate(company)}
                >
                  <div className="contradiction-top">
                    <div className="matrix-comp">
                      <span className="serif" style={{ fontSize: 17, fontWeight: 500 }}>
                        {company.name}
                      </span>
                      <span className="specimen-ticker">{company.ticker}</span>
                    </div>
                    <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                      <span className={`event-badge ${isDiv ? 'vermilion' : 'stone'}`}>
                        {isDiv ? 'Divergence' : 'Context'}
                      </span>
                      <span className={`event-badge ${item.severity === 'high' ? 'vermilion' : 'ochre'}`}>
                        {CODE_LABELS[item.code] || item.code}
                      </span>
                    </div>
                  </div>
                  <div className="contradiction-title">{item.title}</div>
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
                </article>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
};
