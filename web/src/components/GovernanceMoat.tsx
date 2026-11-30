import React from 'react';
import { ArrowUpRight, ExternalLink } from 'lucide-react';
import { CompanyRecord } from '../types';

interface GovernanceMoatProps {
  companies: CompanyRecord[];
  onOpenDossier: (company: CompanyRecord) => void;
}

function fmtUsd(v: number | null | undefined): string {
  if (v === null || v === undefined) return '—';
  return `$${v.toLocaleString('en-US')}`;
}

export const GovernanceMoat: React.FC<GovernanceMoatProps> = ({ companies, onOpenDossier }) => {
  // Sort Proxy table by Say-on-Pay dissent (highest first), then CEO pay ratio descending
  const proxySorted = [...companies].sort((a, b) => {
    const ad = a.proxy_governance?.say_on_pay_dissent_pct ?? -1;
    const bd = b.proxy_governance?.say_on_pay_dissent_pct ?? -1;
    if (ad >= 15 || bd >= 15) return bd - ad;
    return (b.proxy_governance?.ceo_pay_ratio_latest ?? -1) - (a.proxy_governance?.ceo_pay_ratio_latest ?? -1);
  });

  const rosterCompanies = companies
    .filter((c) => c.leadership_roster && c.leadership_roster.roster_count > 0)
    .sort((a, b) => (b.leadership_roster?.removed.length ?? 0) - (a.leadership_roster?.removed.length ?? 0));

  const totalSilentExits = rosterCompanies.reduce(
    (sum, c) => sum + (c.leadership_roster?.removed.length ?? 0),
    0,
  );

  const form4Sorted = [...companies]
    .filter((c) => c.form4_insider)
    .sort((a, b) => (b.form4_insider?.discretionary_sale_usd ?? 0) - (a.form4_insider?.discretionary_sale_usd ?? 0));

  const totalDiscM =
    form4Sorted.reduce((s, c) => s + (c.form4_insider?.discretionary_sale_usd ?? 0), 0) / 1e6;
  const totalSchedM =
    form4Sorted.reduce((s, c) => s + (c.form4_insider?.scheduled_10b5_1_usd ?? 0), 0) / 1e6;

  const fmtM = (usd: number) => (usd >= 100_000 ? `$${(usd / 1e6).toFixed(1)}M` : usd > 0 ? `$${Math.round(usd / 1000)}k` : '—');

  return (
    <div className="weather-stack">
      {/* Table A: Proxy Skin-in-the-Game Audit */}
      <section className="matrix-wrap" aria-label="Executive Pay and Governance Audit">
        <div className="weather-head">
          <div>
            <div className="kicker-title">
              Executive Pay &amp; Shareholder Governance (DEF 14A · Form 8-K Item 5.07)
            </div>
            <p className="matrix-sub">
              Contrasts reported CEO-to-median-worker pay ratios, median employee pay, explicit executive bonus
              modifiers, and Say-on-Pay shareholder dissent votes directly from SEC filings.{' '}
              <em>
                * Extreme ratios (≥ 10,000:1) reflect SEC Summary Compensation Table multi-year equity grant accounting
                rather than annual cash compensation; part-time retail workforces also lift raw ratios.
              </em>
            </p>
          </div>
          <div className="rto-legend">
            <span className="event-badge vermilion">High Dissent ≥ 15%</span>
            <span className="event-badge teal">Explicit Modifier</span>
          </div>
        </div>

        <div className="matrix-scroll">
          <table className="matrix-table">
            <thead>
              <tr>
                <th>Company</th>
                <th className="num">CEO Pay Ratio</th>
                <th className="num">Median Worker Pay</th>
                <th className="num">Say-on-Pay Dissent</th>
                <th>DEI / Culture Bonus Mod.</th>
                <th>Primary SEC Filings</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {proxySorted.map((comp) => {
                const p = comp.proxy_governance;
                const dissent = p?.say_on_pay_dissent_pct ?? null;
                const dissentTone =
                  dissent !== null && dissent >= 15
                    ? 'vermilion'
                    : dissent !== null && dissent >= 10
                    ? 'ochre'
                    : 'teal';
                const mod = p?.bonus_modifier_shift ?? 'none';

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

                    <td className="num mono" style={{ whiteSpace: 'nowrap' }}>
                      {p?.ceo_pay_ratio_latest ? (
                        <>
                          <span
                            style={{
                              fontSize: 14,
                              fontWeight: 600,
                              color: p.ceo_pay_ratio_latest >= 700 ? 'var(--vermilion)' : 'var(--ink)',
                            }}
                          >
                            {p.ceo_pay_ratio_latest.toLocaleString('en-US')}:1
                            {p.ceo_pay_ratio_latest >= 10_000 ? '*' : ''}
                          </span>
                          {p.ceo_pay_ratio_prior ? (
                            <span className="delta-chip muted">
                              prior {p.ceo_pay_ratio_prior.toLocaleString('en-US')}:1
                            </span>
                          ) : null}
                        </>
                      ) : (
                        <span style={{ color: 'var(--ink-muted)' }}>—</span>
                      )}
                    </td>

                    <td className="num mono" style={{ whiteSpace: 'nowrap' }}>
                      <span style={{ fontSize: 13.5, fontWeight: 600 }}>
                        {fmtUsd(p?.median_worker_pay_latest)}
                      </span>
                      {p?.median_worker_pay_prior ? (
                        <span className="delta-chip muted">prior {fmtUsd(p.median_worker_pay_prior)}</span>
                      ) : null}
                    </td>

                    <td className="num mono" style={{ whiteSpace: 'nowrap' }}>
                      {dissent !== null ? (
                        <>
                          <span
                            style={{
                              fontSize: 14,
                              fontWeight: 600,
                              color:
                                dissentTone === 'vermilion'
                                  ? 'var(--vermilion)'
                                  : dissentTone === 'ochre'
                                  ? 'var(--ochre)'
                                  : 'var(--teal)',
                            }}
                          >
                            {dissent.toFixed(1)}%
                          </span>
                          <span className="delta-chip muted">
                            {p?.say_on_pay_approval_pct?.toFixed(1)}% for
                          </span>
                        </>
                      ) : (
                        <span style={{ color: 'var(--ink-muted)' }}>—</span>
                      )}
                    </td>

                    <td>
                      {mod === 'removed' ? (
                        <span className="event-badge vermilion">Removed YoY</span>
                      ) : mod === 'retained' ? (
                        <span className="event-badge teal">Retained</span>
                      ) : mod === 'added' ? (
                        <span className="event-badge teal">Added</span>
                      ) : (
                        <span style={{ fontSize: 12, color: 'var(--ink-muted)' }}>None cited</span>
                      )}
                    </td>

                    <td style={{ whiteSpace: 'nowrap' }}>
                      <div style={{ display: 'flex', gap: 10 }}>
                        {p?.latest_proxy_url && (
                          <a
                            href={p.latest_proxy_url}
                            target="_blank"
                            rel="noreferrer"
                            className="sec-link"
                            onClick={(e) => e.stopPropagation()}
                          >
                            DEF 14A <ExternalLink size={11} />
                          </a>
                        )}
                        {p?.say_on_pay_url && (
                          <a
                            href={p.say_on_pay_url}
                            target="_blank"
                            rel="noreferrer"
                            className="sec-link"
                            onClick={(e) => e.stopPropagation()}
                          >
                            5.07 Vote <ExternalLink size={11} />
                          </a>
                        )}
                      </div>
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

      {/* Table B: Executive Officer Roster Diffs */}
      <section className="matrix-wrap" aria-label="Executive Officer Roster Changes">
        <div className="weather-head">
          <div>
            <div className="kicker-title">
              Executive Officer Roster Changes (10-K Annual Roster Diffs · {rosterCompanies.length} of {companies.length} Companies)
            </div>
            <p className="matrix-sub">
              Compares Form 10-K Executive Officer rosters year-over-year and cross-checks each departure against
              Form 8-K Item 5.02 filings to flag exits that occurred below the 8-K reporting threshold.
            </p>
          </div>
          <div className="weather-stat-box">
            <span className="mono" style={{ fontSize: 22, fontWeight: 600, color: 'var(--ochre)' }}>
              {totalSilentExits}
            </span>
            <span className="mini-lbl">YoY Roster Departures ({rosterCompanies.length} rosters)</span>
          </div>
        </div>

        <div className="matrix-scroll">
          <table className="matrix-table">
            <thead>
              <tr>
                <th>Company</th>
                <th>Window</th>
                <th className="num">Roster Size</th>
                <th>Departed Officers (YoY Diff)</th>
                <th>Newly Added Officers</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rosterCompanies.map((comp) => {
                const lr = comp.leadership_roster!;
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
                        8-K Exits: {comp.metrics.departures_36m}
                      </div>
                    </td>

                    <td className="mono" style={{ fontSize: 11.5, color: 'var(--ink-secondary)', whiteSpace: 'nowrap' }}>
                      {lr.prior_fy}→{lr.latest_fy}
                    </td>

                    <td className="num mono" style={{ fontWeight: 600 }}>
                      {lr.roster_count}
                    </td>

                    <td style={{ maxWidth: 320 }}>
                      {lr.removed.length > 0 ? (
                        <div className="officer-pill-list">
                          {lr.removed.map((o) => (
                            <span
                              key={o.name}
                              className="officer-chip removed"
                              title={o.title}
                            >
                              − {o.name}
                              {o.also_in_8k ? ' (8-K)' : ' (roster-only)'}
                            </span>
                          ))}
                        </div>
                      ) : (
                        <span style={{ fontSize: 12, color: 'var(--ink-muted)' }}>No departures in window</span>
                      )}
                    </td>

                    <td style={{ maxWidth: 280 }}>
                      {lr.added.length > 0 ? (
                        <div className="officer-pill-list">
                          {lr.added.map((o) => (
                            <span key={o.name} className="officer-chip added" title={o.title}>
                              + {o.name}
                            </span>
                          ))}
                        </div>
                      ) : (
                        <span style={{ fontSize: 12, color: 'var(--ink-muted)' }}>—</span>
                      )}
                    </td>

                    <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                      <a
                        href={lr.source_url}
                        target="_blank"
                        rel="noreferrer"
                        className="sec-link"
                        onClick={(e) => e.stopPropagation()}
                      >
                        10-K Roster <ExternalLink size={11} />
                      </a>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      {/* Table C: SEC Form 4 Discretionary Officer Selling vs. 10b5-1 Filter */}
      <section className="matrix-wrap" aria-label="SEC Form 4 Discretionary Officer Selling">
        <div className="weather-head">
          <div>
            <div className="kicker-title">
              Executive Officer Form 4 Trading (Discretionary vs. Rule 10b5-1 · Up to 50 Recent Filings / Co.)
            </div>
            <p className="matrix-sub">
              Strictly filters to company officers (<span className="mono">isOfficer=1</span>, excluding non-officer
              board directors and issuer entities) and uses the SEC <span className="mono">&lt;aff10b5One&gt;</span>{' '}
              flag to separate discretionary open-market sales from pre-scheduled 10b5-1 plans.
            </p>
          </div>
          <div className="weather-stat-box">
            <span className="mono" style={{ fontSize: 20, fontWeight: 600, color: 'var(--vermilion)' }}>
              ${totalDiscM.toFixed(1)}M
            </span>
            <span className="mini-lbl">Officer Discretionary · ${totalSchedM.toFixed(1)}M 10b5-1 filtered</span>
          </div>
        </div>

        <div className="matrix-scroll">
          <table className="matrix-table">
            <thead>
              <tr>
                <th>Company</th>
                <th className="num">Officer Discretionary</th>
                <th className="num">10b5-1 Filtered</th>
                <th className="num">Open-Market Buys</th>
                <th>Largest Officer Discretionary Sale</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {form4Sorted.map((comp) => {
                const f4 = comp.form4_insider!;
                const top = f4.top_discretionary[0];
                const dirUsd = f4.director_sale_usd ?? 0;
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
                        {f4.filings_inspected} filings ({f4.hit_filing_cap ? `since ${f4.coverage_since}` : 'full 12m'})
                      </div>
                    </td>

                    <td className="num mono" style={{ whiteSpace: 'nowrap' }}>
                      <span
                        style={{
                          fontSize: 14,
                          fontWeight: 600,
                          color: f4.discretionary_sale_usd >= 10_000_000 ? 'var(--vermilion)' : 'var(--ink)',
                        }}
                      >
                        {fmtM(f4.discretionary_sale_usd)}
                      </span>
                      {f4.discretionary_sellers_count > 0 && (
                        <span className="delta-chip muted">
                          {f4.discretionary_sellers_count} officer{f4.discretionary_sellers_count > 1 ? 's' : ''}
                        </span>
                      )}
                      {dirUsd >= 1_000_000 && (
                        <span className="delta-chip muted">dir: {fmtM(dirUsd)}</span>
                      )}
                    </td>

                    <td className="num mono" style={{ color: 'var(--ink-muted)' }}>
                      {fmtM(f4.scheduled_10b5_1_usd)}
                    </td>

                    <td className="num mono" style={{ color: f4.open_market_buy_usd > 0 ? 'var(--teal)' : 'var(--ink-muted)', fontWeight: f4.open_market_buy_usd > 0 ? 600 : 400 }}>
                      {fmtM(f4.open_market_buy_usd)}
                    </td>

                    <td style={{ fontSize: 12, color: 'var(--ink-secondary)', maxWidth: 320 }}>
                      {top ? (
                        <>
                          <strong>{top.owner}</strong> ({top.title}) · {top.date} · {fmtM(top.usd)}
                        </>
                      ) : (
                        <span style={{ color: 'var(--ink-muted)' }}>No discretionary open-market sales in sample</span>
                      )}
                    </td>

                    <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                      {top ? (
                        <a
                          href={top.url}
                          target="_blank"
                          rel="noreferrer"
                          className="sec-link"
                          onClick={(e) => e.stopPropagation()}
                        >
                          Form 4 XML <ExternalLink size={11} />
                        </a>
                      ) : (
                        <span className="open-link">
                          Dossier <ArrowUpRight size={13} />
                        </span>
                      )}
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
