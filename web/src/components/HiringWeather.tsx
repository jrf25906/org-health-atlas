import React from 'react';
import { ArrowUpRight, ExternalLink } from 'lucide-react';
import { CompanyRecord, SignalEvent } from '../types';

interface HiringWeatherProps {
  companies: CompanyRecord[];
  onOpenDossier: (company: CompanyRecord) => void;
}

export const HiringWeather: React.FC<HiringWeatherProps> = ({ companies, onOpenDossier }) => {
  // Gather all State WARN layoff events across visible companies
  const warnRows: Array<{ company: CompanyRecord; event: SignalEvent }> = [];
  for (const c of companies) {
    for (const ev of c.events) {
      if (ev.signal_category === 'layoff_warn') {
        warnRows.push({ company: c, event: ev });
      }
    }
  }
  warnRows.sort((a, b) => b.event.occurred_at.localeCompare(a.event.occurred_at));

  const totalWarnWorkers = warnRows.reduce(
    (sum, r) => sum + Number((r.event.metadata?.workers as number) || 0),
    0,
  );

  // Sort companies: live ATS feeds first (by AI role % or open roles), then gated portals
  const sortedAts = [...companies].sort((a, b) => {
    const aLive = a.ats_pulse ? 1 : 0;
    const bLive = b.ats_pulse ? 1 : 0;
    if (aLive !== bLive) return bLive - aLive;
    return (b.ats_pulse?.total_open_roles ?? 0) - (a.ats_pulse?.total_open_roles ?? 0);
  });

  const liveCount = companies.filter((c) => c.ats_pulse?.status === 'live').length;

  const nlrbActive = [...companies]
    .filter((c) => c.nlrb_labor && c.nlrb_labor.matched_cases_sampled > 0)
    .sort(
      (a, b) =>
        (b.nlrb_labor?.open_cases_count ?? 0) - (a.nlrb_labor?.open_cases_count ?? 0) ||
        (b.nlrb_labor?.ulp_ca_12m ?? 0) - (a.nlrb_labor?.ulp_ca_12m ?? 0),
    );
  const totalNlrbOpen = nlrbActive.reduce((s, c) => s + (c.nlrb_labor?.open_cases_count ?? 0), 0);
  const totalNlrbRc = nlrbActive.reduce((s, c) => s + (c.nlrb_labor?.union_rc_12m ?? 0), 0);

  return (
    <div className="weather-stack">
      {/* Section 1: State WARN Act Layoff Ledger */}
      <section className="matrix-wrap" aria-label="State WARN Layoff Ledger">
        <div className="weather-head">
          <div>
            <div className="kicker-title">
              Official State WARN Act Layoff Notices (CA 2023–26 · WA · TX 2024–26 · NY 2023–Mar 2025 · MD 2023–26 · OR 2023–26)
            </div>
            <p className="matrix-sub">
              Tracks mass layoffs filed across six major state labor agencies inside the active 36-month window—including
              layoffs that fell below SEC Form 8-K Item 2.05 materiality thresholds (California EDD full 36m PDF+XLSX,
              Washington ESD, Texas TWC 2024–26, New York DOL archive through Mar 2025 before Tableau migration, Maryland
              DOL 2023–26, and paginated Oregon HECC).
            </p>
          </div>
          <div className="weather-stat-box">
            <span className="mono" style={{ fontSize: 22, fontWeight: 600, color: 'var(--vermilion)' }}>
              {totalWarnWorkers.toLocaleString('en-US')}
            </span>
            <span className="mini-lbl">Affected Workers ({warnRows.length} notices)</span>
          </div>
        </div>

        {warnRows.length === 0 ? (
          <p className="clause-empty" style={{ marginTop: 10 }}>
            No matched 6-state WARN filings for the currently filtered sector.
          </p>
        ) : (
          <div className="matrix-scroll">
            <table className="matrix-table">
              <thead>
                <tr>
                  <th>Notice Date</th>
                  <th>Company</th>
                  <th>Agency</th>
                  <th className="num">Affected Workers</th>
                  <th>Filing Details &amp; Sites</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {warnRows.map(({ company, event }) => {
                  const workers = Number((event.metadata?.workers as number) || 0);
                  const agency = String(event.metadata?.agency || event.item_codes || 'State WARN');
                  return (
                    <tr key={event.id} className="matrix-row" onClick={() => onOpenDossier(company)}>
                      <td className="mono" style={{ fontSize: 12, whiteSpace: 'nowrap', fontWeight: 600 }}>
                        {event.occurred_at}
                      </td>
                      <td>
                        <div className="matrix-comp">
                          <span className="serif" style={{ fontSize: 16, fontWeight: 500 }}>
                            {company.name}
                          </span>
                          <span className="specimen-ticker">{company.ticker}</span>
                        </div>
                        <div style={{ fontSize: 11, color: 'var(--ink-muted)' }}>
                          8-K Item 2.05s: {company.metrics.restructuring_36m}
                        </div>
                      </td>
                      <td className="mono" style={{ fontSize: 11.5, color: 'var(--ink-secondary)', whiteSpace: 'nowrap' }}>
                        {agency}
                      </td>
                      <td className="num mono" style={{ fontWeight: 600, color: 'var(--vermilion)', fontSize: 14 }}>
                        {workers.toLocaleString('en-US')}
                      </td>
                      <td style={{ fontSize: 12.5, color: 'var(--ink-secondary)', maxWidth: 380 }}>
                        {event.summary}
                      </td>
                      <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                        <a
                          href={event.primary_source_url}
                          target="_blank"
                          rel="noreferrer"
                          className="sec-link"
                          onClick={(e) => e.stopPropagation()}
                        >
                          State File <ExternalLink size={11} />
                        </a>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Section 2: Federal NLRB Frontline Labor & Union Activity */}
      <section className="matrix-wrap" aria-label="Federal NLRB Frontline Labor Activity">
        <div className="weather-head">
          <div>
            <div className="kicker-title">
              Federal NLRB Labor &amp; Union Activity (Paginated Sample · Up to 3 Pages / Co.)
            </div>
            <p className="matrix-sub">
              Live National Labor Relations Board filings—separating Unfair Labor Practice charges (
              <span className="mono">CA</span>) and Union Representation Election petitions (
              <span className="mono">RC</span>) with exact sampled case count (<span className="mono">n</span>) and
              date span shown per company.
            </p>
          </div>
          <div className="weather-stat-box">
            <span className="mono" style={{ fontSize: 22, fontWeight: 600, color: 'var(--ochre)' }}>
              {totalNlrbOpen}
            </span>
            <span className="mini-lbl">Open in Sample · {totalNlrbRc} Union Petitions (12m)</span>
          </div>
        </div>

        {nlrbActive.length === 0 ? (
          <p className="clause-empty">No matched NLRB labor filings in this sector filter.</p>
        ) : (
          <div className="matrix-scroll">
            <table className="matrix-table">
              <thead>
                <tr>
                  <th>Company</th>
                  <th className="num">Open Cases</th>
                  <th className="num">12m ULPs (CA)</th>
                  <th className="num">12m Union (RC)</th>
                  <th>Latest Verified Case</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {nlrbActive.map((comp) => {
                  const nl = comp.nlrb_labor!;
                  const latest = nl.recent_cases[0];
                  return (
                    <tr key={comp.id} className="matrix-row" onClick={() => onOpenDossier(comp)}>
                      <td>
                        <div className="matrix-comp">
                          <span className="serif" style={{ fontSize: 16, fontWeight: 500 }}>
                            {comp.name}
                          </span>
                          <span className="specimen-ticker">{comp.ticker}</span>
                        </div>
                        <div style={{ fontSize: 11, color: 'var(--ink-muted)' }}>
                          n={nl.matched_cases_sampled} ({nl.oldest_sampled_date || '—'}..{nl.latest_case_date || '—'})
                        </div>
                      </td>

                      <td className="num mono" style={{ fontWeight: 600, fontSize: 14, color: nl.open_cases_count >= 10 ? 'var(--vermilion)' : 'var(--ink)' }}>
                        {nl.open_cases_count}
                      </td>

                      <td className="num mono" style={{ fontWeight: 600, color: nl.ulp_ca_12m >= 10 ? 'var(--ochre)' : 'var(--ink-secondary)' }}>
                        {nl.ulp_ca_12m}
                      </td>

                      <td className="num mono" style={{ fontWeight: 600, color: nl.union_rc_12m > 0 ? 'var(--cobalt)' : 'var(--ink-muted)' }}>
                        {nl.union_rc_12m}
                      </td>

                      <td style={{ fontSize: 12, color: 'var(--ink-secondary)', maxWidth: 340 }}>
                        {latest ? (
                          <>
                            <span className="mono" style={{ fontWeight: 600, color: 'var(--ink)' }}>
                              {latest.case_number}
                            </span>{' '}
                            · {latest.date_filed || '—'}
                            {latest.location ? ` · ${latest.location}` : ''} ({latest.status})
                          </>
                        ) : (
                          '—'
                        )}
                      </td>

                      <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                        {latest ? (
                          <a
                            href={latest.url}
                            target="_blank"
                            rel="noreferrer"
                            className="sec-link"
                            onClick={(e) => e.stopPropagation()}
                          >
                            NLRB Case <ExternalLink size={11} />
                          </a>
                        ) : (
                          <a
                            href={nl.search_url}
                            target="_blank"
                            rel="noreferrer"
                            className="sec-link"
                            onClick={(e) => e.stopPropagation()}
                          >
                            NLRB Search <ExternalLink size={11} />
                          </a>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Section 3: Live ATS Hiring & RTO Mix */}
      <section className="matrix-wrap" aria-label="Public Career Board Hiring and Workplace Mix">
        <div className="weather-head">
          <div>
            <div className="kicker-title">
              Public Career Board Hiring &amp; Workplace Mode Mix ({liveCount} of {companies.length} Open APIs)
            </div>
            <p className="matrix-sub">
              Snapshots captured from public career JSON APIs. Roles lacking explicit workplace tags are marked{' '}
              <strong>Untagged</strong> rather than assumed on-site; totals of 2,000 or 10,000 reflect API pagination
              caps.
            </p>
          </div>
          <div className="rto-legend">
            <span className="legend-item">
              <span className="swatch" style={{ background: 'var(--ink)' }} /> Tagged On-Site
            </span>
            <span className="legend-item">
              <span className="swatch ochre" /> Hybrid
            </span>
            <span className="legend-item">
              <span className="swatch teal" /> Remote
            </span>
            <span className="legend-item">
              <span className="swatch stone" /> Untagged
            </span>
          </div>
        </div>

        <div className="matrix-scroll">
          <table className="matrix-table">
            <thead>
              <tr>
                <th>Company</th>
                <th>Live ATS Feed</th>
                <th className="num">Open Roles</th>
                <th style={{ minWidth: 210 }}>On-Site / Hybrid / Remote Mix</th>
                <th className="num">AI / ML Share</th>
                <th>Sample Live Requisitions</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {sortedAts.map((comp) => {
                const ats = comp.ats_pulse;
                return (
                  <tr key={comp.id} className="matrix-row" onClick={() => onOpenDossier(comp)}>
                    <td>
                      <div className="matrix-comp">
                        <span className="serif" style={{ fontSize: 16, fontWeight: 500 }}>
                          {comp.name}
                        </span>
                        <span className="specimen-ticker">{comp.ticker}</span>
                      </div>
                      <div style={{ fontSize: 11, color: 'var(--ink-muted)' }}>{comp.sector}</div>
                    </td>

                    <td className="mono" style={{ fontSize: 11.5, whiteSpace: 'nowrap' }}>
                      {ats ? (
                        <a
                          href={ats.source_url}
                          target="_blank"
                          rel="noreferrer"
                          className="sec-link"
                          onClick={(e) => e.stopPropagation()}
                        >
                          {ats.ats_provider} <ExternalLink size={11} />
                        </a>
                      ) : (
                        <span style={{ color: 'var(--ink-muted)' }}>Portal Gated</span>
                      )}
                    </td>

                    <td className="num mono" style={{ fontWeight: 600, fontSize: 14 }}>
                      {ats ? ats.total_open_roles.toLocaleString('en-US') : '—'}
                    </td>

                    <td>
                      {ats ? (
                        (() => {
                          const untagged = Math.max(0, Math.round(100 - ats.onsite_pct - ats.hybrid_pct - ats.remote_pct));
                          return (
                            <div>
                              <div className="rto-bar">
                                {ats.onsite_pct > 0 && (
                                  <div className="rto-seg onsite" style={{ width: `${ats.onsite_pct}%` }} />
                                )}
                                {ats.hybrid_pct > 0 && (
                                  <div className="rto-seg hybrid" style={{ width: `${ats.hybrid_pct}%` }} />
                                )}
                                {ats.remote_pct > 0 && (
                                  <div className="rto-seg remote" style={{ width: `${ats.remote_pct}%` }} />
                                )}
                                {untagged > 0 && (
                                  <div className="rto-seg untagged" style={{ width: `${untagged}%` }} />
                                )}
                              </div>
                              <div className="mono" style={{ fontSize: 10.5, color: 'var(--ink-muted)', marginTop: 4 }}>
                                {ats.onsite_pct.toFixed(0)}% on-site · {ats.hybrid_pct.toFixed(0)}% hybrid ·{' '}
                                {ats.remote_pct.toFixed(0)}% remote{untagged > 0 ? ` · ${untagged}% untagged` : ''}
                              </div>
                            </div>
                          );
                        })()
                      ) : (
                        <span style={{ fontSize: 12, color: 'var(--ink-muted)' }}>
                          Portal gated (not estimated)
                        </span>
                      )}
                    </td>

                    <td className="num mono">
                      {ats ? (
                        <>
                          <span
                            style={{
                              fontWeight: 600,
                              color: ats.ai_role_pct >= 8 ? 'var(--cobalt)' : 'var(--ink-secondary)',
                            }}
                          >
                            {ats.ai_role_pct.toFixed(1)}%
                          </span>
                          <span className="delta-chip muted">n={ats.sampled_roles}</span>
                        </>
                      ) : (
                        '—'
                      )}
                    </td>

                    <td style={{ fontSize: 12, color: 'var(--ink-secondary)', maxWidth: 260 }}>
                      {ats && ats.sample_titles.length > 0
                        ? ats.sample_titles
                            .slice(0, 2)
                            .map((s) => s.title)
                            .join(' · ')
                        : '—'}
                    </td>

                    <td style={{ textAlign: 'right' }}>
                      <span className="open-link">
                        Dossier <ArrowUpRight size={13} />
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
};
