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
      if (a.item.severity !== b.item.severity) {
        return a.item.severity === 'high' ? -1 : 1;
      }
      return b.company.metrics.turbulence_index - a.company.metrics.turbulence_index;
    });
    return rows;
  }, [companies]);

  const codeCounts = useMemo(() => {
    const map: Record<string, number> = {};
    for (const r of allContradictions) {
      map[r.item.code] = (map[r.item.code] || 0) + 1;
    }
    return map;
  }, [allContradictions]);

  const visibleContradictions = useMemo(() => {
    if (selectedCode === 'ALL') return allContradictions;
    return allContradictions.filter((r) => r.item.code === selectedCode);
  }, [allContradictions, selectedCode]);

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
              Executive EX Taxonomy &amp; Rival Bull vs. Bear Analyst Desk
            </div>
            <p className="matrix-sub">
              Every company is synthesized through a rival <strong>Bull vs. Bear</strong> primary-source debate and
              assigned an EX health classification. <strong>Editor</strong> tags reflect your manual overrides saved in
              SQLite; <strong>AI Draft</strong> tags reflect the cached synthesis until you lock your own call.
            </p>
          </div>
          <div className="weather-stat-box">
            <span className="mono" style={{ fontSize: 22, fontWeight: 600, color: 'var(--ink)' }}>
              {editorLockedCount}/{companies.length}
            </span>
            <span className="mini-lbl">Editor-Locked EX Calls</span>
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
                      {eff.label ? (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 4, alignItems: 'flex-start' }}>
                          <span className={`tax-badge tone-${tone}`}>{eff.label}</span>
                          <span className="mono" style={{ fontSize: 10, color: 'var(--ink-muted)' }}>
                            {eff.source === 'editor' ? '★ Editor Locked' : 'AI Draft'}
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

      {/* Section 2: Deterministic Cross-Signal Contradictions Matrix */}
      <section className="matrix-wrap" aria-label="Cross-Signal Contradictions">
        <div className="weather-head">
          <div>
            <div className="kicker-title">
              Deterministic Cross-Signal Contradictions ({allContradictions.length} Verified Divergences)
            </div>
            <p className="matrix-sub">
              Rule-verified tensions across all 8 primary layers—catching silent layoffs without SEC Item 2.05 filings,
              discretionary officer selling into strain, cut-and-reload hiring churn, and frontline NLRB spikes below
              corporate HQ radar.
            </p>
          </div>
          <div className="weather-stat-box">
            <span className="mono" style={{ fontSize: 22, fontWeight: 600, color: 'var(--vermilion)' }}>
              {highCount}
            </span>
            <span className="mini-lbl">High-Severity Divergences</span>
          </div>
        </div>

        <div className="filter-pills" style={{ marginBottom: 14 }}>
          <button
            className={`pill ${selectedCode === 'ALL' ? 'active' : ''}`}
            onClick={() => setSelectedCode('ALL')}
          >
            All ({allContradictions.length})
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
          <p className="clause-empty">No cross-signal contradictions matched the current sector/filter.</p>
        ) : (
          <div className="contradiction-grid">
            {visibleContradictions.map(({ company, item }) => (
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
                  <span className={`event-badge ${item.severity === 'high' ? 'vermilion' : 'ochre'}`}>
                    {CODE_LABELS[item.code] || item.code}
                  </span>
                </div>
                <div className="contradiction-title">{item.title}</div>
                <div className="contradiction-split">
                  <div className="contradiction-col">
                    <span className="contradiction-lbl">Surface / Narrative</span>
                    <p>{item.claim_side}</p>
                  </div>
                  <div className="contradiction-col reality">
                    <span className="contradiction-lbl">Primary Reality</span>
                    <p>{item.reality_side}</p>
                  </div>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>
    </div>
  );
};
