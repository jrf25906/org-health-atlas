import React from 'react';
import { ArrowUpRight } from 'lucide-react';
import { CompanyRecord } from '../types';

interface SayVsDoMatrixProps {
  companies: CompanyRecord[];
  onOpenDossier: (company: CompanyRecord) => void;
}

function fmtCount(n: number | null): string {
  if (n === null || n === undefined) return '—';
  return n.toLocaleString('en-US');
}

function fmtPct(v: number | null): string {
  if (v === null || v === undefined) return '—';
  const sign = v > 0 ? '+' : '';
  return `${sign}${v.toFixed(1)}%`;
}

export const SayVsDoMatrix: React.FC<SayVsDoMatrixProps> = ({ companies, onOpenDossier }) => {
  const sorted = [...companies].sort((a, b) => {
    const sa = a.human_capital_diff?.rhetoric_shift_score ?? -1;
    const sb = b.human_capital_diff?.rhetoric_shift_score ?? -1;
    return sb - sa || b.metrics.turbulence_index - a.metrics.turbulence_index;
  });

  return (
    <section aria-label="Say vs. Do 10-K Matrix" className="matrix-wrap">
      <div className="matrix-intro">
        <div>
          <div className="kicker-title">Say vs. Do · Annual 10-K Human Capital Rhetoric Matrix</div>
          <p className="matrix-sub">
            Side-by-side audit of each company&apos;s last two audited Form 10-K Item 1 disclosures—contrasting
            reported headcount and quiet language shifts against 8-K turbulence. Click any row for verbatim added
            and dropped clauses.
          </p>
        </div>
      </div>

      <div className="matrix-scroll">
        <table className="matrix-table">
          <thead>
            <tr>
              <th>Company</th>
              <th>Window</th>
              <th className="num">Headcount YoY</th>
              <th className="num">DEI Mentions</th>
              <th className="num">AI Mentions</th>
              <th className="num">Shift / Turb.</th>
              <th>What Changed in the 10-K</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {sorted.map((comp) => {
              const hc = comp.human_capital_diff;
              const dei = hc?.themes.find((t) => t.key === 'dei_belonging');
              const ai = hc?.themes.find((t) => t.key === 'ai_automation');
              const hcDelta = hc?.headcount_delta_pct ?? null;
              const hcTone =
                hcDelta !== null && hcDelta <= -3
                  ? 'vermilion'
                  : hcDelta !== null && hcDelta >= 3
                  ? 'teal'
                  : 'muted';

              return (
                <tr key={comp.id} onClick={() => onOpenDossier(comp)} className="matrix-row">
                  <td>
                    <div className="matrix-comp">
                      <span className="serif" style={{ fontSize: 17, fontWeight: 500 }}>
                        {comp.name}
                      </span>
                      <span className="specimen-ticker">{comp.ticker}</span>
                    </div>
                    <div style={{ fontSize: 11, color: 'var(--ink-muted)' }}>{comp.sector}</div>
                  </td>

                  <td className="mono" style={{ fontSize: 11, color: 'var(--ink-secondary)', whiteSpace: 'nowrap' }}>
                    {hc ? `${hc.prior_fy}→${hc.latest_fy}` : '—'}
                  </td>

                  <td className="num mono">
                    <div style={{ fontSize: 12, fontWeight: 600 }}>{fmtCount(hc?.latest_headcount ?? null)}</div>
                    <div className={`delta-chip ${hcTone}`}>{fmtPct(hcDelta)}</div>
                  </td>

                  <td className="num mono">
                    {dei ? (
                      <>
                        <span style={{ color: 'var(--ink-muted)' }}>{dei.prior}→</span>
                        <strong style={{ color: dei.delta <= -3 ? 'var(--vermilion)' : 'var(--ink)' }}>
                          {dei.latest}
                        </strong>
                        {dei.delta !== 0 && (
                          <div className={`delta-chip ${dei.delta < 0 ? 'vermilion' : 'teal'}`}>
                            {dei.delta > 0 ? `+${dei.delta}` : dei.delta}
                          </div>
                        )}
                      </>
                    ) : (
                      '—'
                    )}
                  </td>

                  <td className="num mono">
                    {ai ? (
                      <>
                        <span style={{ color: 'var(--ink-muted)' }}>{ai.prior}→</span>
                        <strong style={{ color: ai.delta >= 2 ? 'var(--cobalt)' : 'var(--ink)' }}>
                          {ai.latest}
                        </strong>
                        {ai.delta !== 0 && (
                          <div className={`delta-chip ${ai.delta > 0 ? 'cobalt' : 'muted'}`}>
                            {ai.delta > 0 ? `+${ai.delta}` : ai.delta}
                          </div>
                        )}
                      </>
                    ) : (
                      '—'
                    )}
                  </td>

                  <td className="num mono" style={{ whiteSpace: 'nowrap' }}>
                    <span
                      style={{
                        fontWeight: 600,
                        color:
                          (hc?.rhetoric_shift_score ?? 0) >= 40
                            ? 'var(--vermilion)'
                            : (hc?.rhetoric_shift_score ?? 0) >= 20
                            ? 'var(--ochre)'
                            : 'var(--ink-secondary)',
                      }}
                    >
                      {hc?.rhetoric_shift_score ?? 0}
                    </span>
                    <span style={{ color: 'var(--ink-muted)' }}> / {comp.metrics.turbulence_index}</span>
                  </td>

                  <td style={{ fontSize: 12.5, color: 'var(--ink-secondary)', maxWidth: 320 }}>
                    {hc?.headline || 'No 10-K comparison available.'}
                  </td>

                  <td style={{ textAlign: 'right' }}>
                    <span className="open-link">
                      Diff <ArrowUpRight size={13} />
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
};
