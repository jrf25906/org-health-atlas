import React, { useMemo, useState } from 'react';
import { ArrowUpRight, Check, Copy, Download, FileText, Printer } from 'lucide-react';
import { CompanyRecord, WeeklyDiff, WeeklyDispatch } from '../types';

interface DispatchViewProps {
  companies: CompanyRecord[];
  dispatch: WeeklyDispatch | null | undefined;
  weeklyDiff: WeeklyDiff | null | undefined;
  isLocalDev: boolean;
  onOpenDossier: (company: CompanyRecord) => void;
  onPrintBoardDossier: () => void;
  onOpenCommission: () => void;
}

const LP_STATUS_LABELS: Record<string, string> = {
  live: 'Live',
  unparsed_or_js: 'JS-Rendered',
  js_rendered: 'JS-Rendered',
  partial_parse: 'Partial Parse',
  access_denied: 'Access Restricted',
  blocked_bot: 'Access Restricted',
  bot_challenge: 'Bot-Gated',
  http_error: 'Unavailable',
};

type ChannelTab = 'substack' | 'linkedin' | 'x_thread';

function fmtUsd(v: number | null | undefined): string {
  if (v === null || v === undefined) return '—';
  return `$${Math.round(v).toLocaleString('en-US')}`;
}

export const DispatchView: React.FC<DispatchViewProps> = ({
  companies,
  dispatch,
  weeklyDiff,
  isLocalDev,
  onOpenDossier,
  onPrintBoardDossier,
  onOpenCommission,
}) => {
  const [channel, setChannel] = useState<ChannelTab>('substack');
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [expandedCompanyId, setExpandedCompanyId] = useState<string | null>(null);

  const lcaSorted = useMemo(() => {
    return [...companies]
      .filter((c) => c.dol_lca && ((c.dol_lca.prior_certified_lcas || 0) > 0 || (c.dol_lca.latest_certified_lcas || 0) > 0))
      .sort((a, b) => (b.dol_lca?.latest_certified_lcas ?? 0) - (a.dol_lca?.latest_certified_lcas ?? 0));
  }, [companies]);

  const lpStats = useMemo(() => {
    const counts = { live: 0, unparsed_or_js: 0, partial_parse: 0, access_denied: 0, bot_challenge: 0, http_error: 0 };
    for (const c of companies) {
      const st = c.leadership_page_snapshot?.status;
      if (st === 'js_rendered') counts.unparsed_or_js += 1;
      else if (st === 'blocked_bot') counts.access_denied += 1;
      else if (st && st in counts) counts[st as keyof typeof counts] += 1;
    }
    return counts;
  }, [companies]);

  const copyText = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey(null), 1800);
    } catch {
      // Fallback if clipboard API blocked in non-HTTPS frame
      setCopiedKey(null);
    }
  };

  const downloadFile = (filename: string, content: string) => {
    const blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  const fullSubstackText = dispatch
    ? `# ${dispatch.headline}\n\n*${dispatch.subhead}*\n\n${dispatch.substack_markdown}\n`
    : '';
  const fullThreadText = dispatch ? dispatch.x_thread.join('\n\n---\n\n') : '';

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 28 }}>
      {/* Top Bar: Weekly Longitudinal Diff Alert + Board PDF Trigger */}
      <section className="event-card" style={{ borderTop: '2.5px solid var(--ink)', padding: '16px 20px' }}>
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 16,
            flexWrap: 'wrap',
          }}
        >
          <div>
            <div className="mono" style={{ fontSize: 10, letterSpacing: '0.12em', color: 'var(--vermilion)', fontWeight: 700 }}>
              TIME-LOCKED LONGITUDINAL CLOCK · {weeklyDiff?.is_baseline ? 'T0 BASELINE LOCKED' : `WEEK-OVER-WEEK DIFF (${weeklyDiff?.prior_date} → ${weeklyDiff?.current_date})`}
            </div>
            <p style={{ margin: '6px 0 0 0', fontSize: 13.5, color: 'var(--ink)' }}>
              {weeklyDiff?.summary_line ?? 'Run pipeline/run_weekly_refresh.py to lock a longitudinal baseline snapshot.'}
            </p>
          </div>
          {isLocalDev ? (
            <button
              className="pill active"
              style={{ display: 'inline-flex', alignItems: 'center', gap: 6, whiteSpace: 'nowrap' }}
              onClick={onPrintBoardDossier}
            >
              <Printer size={13} />
              Print / Save Board Dossier PDF
            </button>
          ) : (
            <button
              className="pill active"
              style={{ display: 'inline-flex', alignItems: 'center', gap: 6, whiteSpace: 'nowrap' }}
              onClick={onOpenCommission}
            >
              Commission a 72-Hour Target Brief
              <ArrowUpRight size={13} />
            </button>
          )}
        </div>

        {weeklyDiff && !weeklyDiff.is_baseline && weeklyDiff.alert_count > 0 && (
          <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', marginTop: 12, fontSize: 12 }}>
            <span className="mono">Movers: <strong>{weeklyDiff.turbulence_movers.length}</strong></span>
            <span className="mono">New verified filings: <strong>{weeklyDiff.new_verified_events.length}</strong></span>
            <span className="mono">New divergences: <strong>{weeklyDiff.new_contradictions.length}</strong></span>
            <span className="mono">/leadership page diffs: <strong>{weeklyDiff.leadership_page_changes.length}</strong></span>
          </div>
        )}
      </section>

      {/* Weekly Editorial Dispatch Engine Desk */}
      <section>
        <div className="section-kicker">
          <span className="kicker-title">Weekly Regulatory Dispatch</span>
          <span className="kicker-sub">
            {dispatch
              ? isLocalDev
                ? `Edition ${dispatch.dispatch_date} · Grounded hash ${dispatch.input_hash} · Studio Draft (review before publishing)`
                : `Edition ${dispatch.dispatch_date} · Source-linked primary-filing briefing`
              : 'No dispatch generated yet'}
          </span>
        </div>

        {dispatch ? (
          <div className="event-card" style={{ padding: '20px 24px' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 16, flexWrap: 'wrap', marginBottom: 14 }}>
              <div style={{ maxWidth: 760 }}>
                <h2 style={{ fontFamily: 'var(--font-serif)', fontSize: 22, margin: '0 0 6px 0', lineHeight: 1.2 }}>
                  {dispatch.headline}
                </h2>
                <p style={{ margin: 0, fontSize: 13.5, color: 'var(--ink-muted)' }}>{dispatch.subhead}</p>
              </div>
              {isLocalDev && (
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  <button
                    className={`pill ${channel === 'substack' ? 'active' : ''}`}
                    onClick={() => setChannel('substack')}
                  >
                    Substack Issue
                  </button>
                  <button
                    className={`pill ${channel === 'linkedin' ? 'active' : ''}`}
                    onClick={() => setChannel('linkedin')}
                  >
                    LinkedIn Post
                  </button>
                  <button
                    className={`pill ${channel === 'x_thread' ? 'active' : ''}`}
                    onClick={() => setChannel('x_thread')}
                  >
                    X Thread ({dispatch.x_thread.length})
                  </button>
                </div>
              )}
            </div>

            {isLocalDev && (
              <div style={{ display: 'flex', gap: 8, marginBottom: 14, flexWrap: 'wrap' }}>
                <button
                  className="ticker-cta"
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
                  onClick={() =>
                    copyText(
                      channel,
                      channel === 'substack'
                        ? fullSubstackText
                        : channel === 'linkedin'
                        ? dispatch.linkedin_text
                        : fullThreadText,
                    )
                  }
                >
                  {copiedKey === channel ? <Check size={12} /> : <Copy size={12} />}
                  {copiedKey === channel ? 'Copied to Clipboard' : `Copy ${channel === 'substack' ? 'Substack Markdown' : channel === 'linkedin' ? 'LinkedIn Post' : 'X Thread'}`}
                </button>
                <button
                  className="ticker-cta"
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
                  onClick={() =>
                    downloadFile(
                      channel === 'substack'
                        ? `org-health-dispatch-${dispatch.dispatch_date}.md`
                        : channel === 'linkedin'
                        ? `org-health-linkedin-${dispatch.dispatch_date}.txt`
                        : `org-health-x-thread-${dispatch.dispatch_date}.txt`,
                      channel === 'substack'
                        ? fullSubstackText
                        : channel === 'linkedin'
                        ? dispatch.linkedin_text
                        : fullThreadText,
                    )
                  }
                >
                  <Download size={12} />
                  Download File
                </button>
              </div>
            )}

            {channel === 'substack' && (
              <pre
                style={{
                  whiteSpace: 'pre-wrap',
                  fontFamily: 'var(--font-sans)',
                  fontSize: 13.5,
                  lineHeight: 1.65,
                  background: '#fbf9f5',
                  border: '1px solid var(--rule-light)',
                  padding: '18px 20px',
                  margin: 0,
                  color: 'var(--ink)',
                  overflowX: 'auto',
                }}
              >
                {fullSubstackText}
              </pre>
            )}

            {channel === 'linkedin' && (
              <div>
                <div className="mono" style={{ fontSize: 10.5, color: 'var(--ink-muted)', marginBottom: 6 }}>
                  {dispatch.linkedin_text.length.toLocaleString('en-US')} characters
                </div>
                <pre
                  style={{
                    whiteSpace: 'pre-wrap',
                    fontFamily: 'var(--font-sans)',
                    fontSize: 13.5,
                    lineHeight: 1.6,
                    background: '#fbf9f5',
                    border: '1px solid var(--rule-light)',
                    padding: '18px 20px',
                    margin: 0,
                    color: 'var(--ink)',
                  }}
                >
                  {dispatch.linkedin_text}
                </pre>
              </div>
            )}

            {channel === 'x_thread' && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {dispatch.x_thread.map((post, idx) => (
                  <div
                    key={idx}
                    style={{
                      background: '#fbf9f5',
                      border: '1px solid var(--rule-light)',
                      padding: '12px 14px',
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
                      <span className="mono" style={{ fontSize: 10, color: 'var(--ink-muted)' }}>
                        POST {idx + 1}/{dispatch.x_thread.length}
                      </span>
                      <span
                        className="mono"
                        style={{
                          fontSize: 10,
                          color: post.length <= 280 ? 'var(--teal)' : 'var(--vermilion)',
                        }}
                      >
                        {post.length}/280 chars
                      </span>
                    </div>
                    <p style={{ margin: 0, fontSize: 13.5, lineHeight: 1.5 }}>{post}</p>
                  </div>
                ))}
              </div>
            )}

            {dispatch.sources.length > 0 && (
              <div style={{ marginTop: 14, paddingTop: 12, borderTop: '1px solid var(--rule-light)' }}>
                <div className="mono" style={{ fontSize: 10, letterSpacing: '0.08em', color: 'var(--ink-muted)', marginBottom: 6 }}>
                  PRIMARY-SOURCE CITATIONS EMBEDDED IN THIS ISSUE
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                  {dispatch.sources.map((src, i) => (
                    <a
                      key={i}
                      href={src.url}
                      target="_blank"
                      rel="noreferrer"
                      className="mono"
                      style={{
                        fontSize: 11,
                        color: 'var(--cobalt)',
                        textDecoration: 'none',
                        border: '1px solid var(--rule-light)',
                        padding: '3px 8px',
                        background: '#ffffff',
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: 4,
                      }}
                    >
                      <FileText size={11} />
                      {src.label}
                      <ArrowUpRight size={11} />
                    </a>
                  ))}
                </div>
              </div>
            )}
          </div>
        ) : (
          <div className="event-card">
            <p className="event-summary">
              Run <span className="mono">python3 pipeline/generate_dispatch.py</span> to synthesize this week&rsquo;s
              grounded Substack, LinkedIn, and X dispatches.
            </p>
          </div>
        )}
      </section>

      {/* Quarterly DOL OFLC H-1B/LCA Wage & Hub-Shift Table */}
      <section>
        <div className="section-kicker">
          <span className="kicker-title">
            DOL OFLC H-1B / LCA Wage &amp; Hub-Shift Tracker ({lcaSorted.length} Matched Companies)
          </span>
          <span className="kicker-sub">
            Same-quarter YoY certified H-1B LCAs by DOL decision date &amp; primary worksite: FY2025 Q1 (Oct–Dec 2024) vs. FY2026 Q1 (Oct–Dec 2025)
          </span>
        </div>

        <div className="event-card" style={{ padding: 0, overflowX: 'auto' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12.5 }}>
            <thead>
              <tr style={{ borderBottom: '1.5px solid var(--ink)', background: '#f7f4ee' }}>
                <th style={{ textAlign: 'left', padding: '9px 12px' }}>Company</th>
                <th style={{ textAlign: 'right', padding: '9px 10px' }}>FY25 Q1</th>
                <th style={{ textAlign: 'right', padding: '9px 10px' }}>FY26 Q1</th>
                <th style={{ textAlign: 'right', padding: '9px 10px' }}>YoY Volume</th>
                <th style={{ textAlign: 'right', padding: '9px 10px' }}>Med Base Wage</th>
                <th style={{ textAlign: 'left', padding: '9px 10px' }}>HQ State Share Shift</th>
                <th style={{ textAlign: 'left', padding: '9px 12px' }}>Top Worksite Hubs (FY26 Q1)</th>
              </tr>
            </thead>
            <tbody>
              {lcaSorted.map((c) => {
                const lca = c.dol_lca!;
                const delta = lca.lca_delta_pct;
                const shift = lca.hq_share_shift_pp;
                return (
                  <tr
                    key={c.id}
                    style={{ borderBottom: '1px solid var(--rule-light)', cursor: 'pointer' }}
                    onClick={() => onOpenDossier(c)}
                  >
                    <td style={{ padding: '8px 12px' }}>
                      <strong>{c.name}</strong>{' '}
                      <span className="mono" style={{ fontSize: 11, color: 'var(--ink-muted)' }}>
                        {c.ticker}
                      </span>
                    </td>
                    <td className="mono" style={{ textAlign: 'right', padding: '8px 10px' }}>
                      {lca.prior_certified_lcas.toLocaleString('en-US')}
                    </td>
                    <td className="mono" style={{ textAlign: 'right', padding: '8px 10px', fontWeight: 700 }}>
                      {lca.latest_certified_lcas.toLocaleString('en-US')}
                    </td>
                    <td
                      className="mono"
                      style={{
                        textAlign: 'right',
                        padding: '8px 10px',
                        color:
                          delta === null
                            ? 'var(--ink-muted)'
                            : delta >= 10
                            ? 'var(--teal)'
                            : delta <= -25
                            ? 'var(--vermilion)'
                            : 'var(--ink)',
                        fontWeight: 600,
                      }}
                    >
                      {delta === null ? '—' : `${delta > 0 ? '+' : ''}${delta.toFixed(1)}%`}
                    </td>
                    <td className="mono" style={{ textAlign: 'right', padding: '8px 10px' }}>
                      {fmtUsd(lca.median_wage_latest_usd)}
                    </td>
                    <td className="mono" style={{ padding: '8px 10px' }}>
                      {lca.hq_share_prior_pct !== null && lca.hq_share_latest_pct !== null && shift !== null ? (
                        <span
                          style={{
                            color: shift <= -10 ? 'var(--vermilion)' : shift >= 8 ? 'var(--cobalt)' : 'var(--ink)',
                            fontWeight: Math.abs(shift) >= 10 ? 700 : 400,
                          }}
                        >
                          {lca.hq_state}: {lca.hq_share_prior_pct.toFixed(1)}% → {lca.hq_share_latest_pct.toFixed(1)}% (
                          {shift > 0 ? '+' : ''}
                          {shift.toFixed(1)} pp)
                        </span>
                      ) : lca.hq_share_latest_pct !== null ? (
                        <span style={{ color: 'var(--ink-muted)' }}>
                          {lca.hq_state}: 0 prior → {lca.hq_share_latest_pct.toFixed(1)}% (no prior baseline)
                        </span>
                      ) : (
                        <span style={{ color: 'var(--ink-muted)' }}>{lca.hq_state} (non-US HQ / n/a)</span>
                      )}
                    </td>
                    <td className="mono" style={{ padding: '8px 12px', fontSize: 11, color: 'var(--ink-muted)' }}>
                      {lca.top_states_latest.slice(0, 3).map((s) => `${s.state} ${s.share_pct}%`).join(' · ') || '—'}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      {/* Weekly Corporate /leadership Page Snapshot Clock */}
      <section>
        <div className="section-kicker">
          <span className="kicker-title">Weekly Corporate `/leadership` Page Snapshots</span>
          <span className="kicker-sub">
            {lpStats.live} Live HTML · {lpStats.unparsed_or_js} Unparsed/JS · {lpStats.access_denied} Access Denied ·{' '}
            {lpStats.bot_challenge} Bot Challenge · {lpStats.http_error} HTTP Error (polite HTTP only; outside directors &amp; bios excluded)
          </span>
        </div>

        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fill, minmax(290px, 1fr))',
            gap: 12,
          }}
        >
          {companies.map((c) => {
            const lp = c.leadership_page_snapshot;
            if (!lp) return null;
            const isLive = lp.status === 'live';
            const isExpanded = expandedCompanyId === c.id;
            return (
              <div key={c.id} className="event-card" style={{ padding: '12px 14px', margin: 0 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                  <span style={{ fontWeight: 700, fontSize: 13 }}>
                    {c.name}{' '}
                    <span className="mono" style={{ fontSize: 11, color: 'var(--ink-muted)', fontWeight: 500 }}>
                      {c.ticker}
                    </span>
                  </span>
                  <span
                    className="mono"
                    style={{
                      fontSize: 10,
                      padding: '2px 6px',
                      background: isLive ? '#e6f4ec' : '#f3f0ea',
                      color: isLive ? '#185937' : 'var(--ink-muted)',
                      border: '1px solid var(--rule-light)',
                      textTransform: 'uppercase',
                    }}
                  >
                    {isLive
                      ? `LIVE · ${lp.executive_count} execs`
                      : LP_STATUS_LABELS[lp.status] ?? lp.status.replace(/_/g, ' ')}
                  </span>
                </div>
                <div className="mono" style={{ fontSize: 10.5, color: 'var(--ink-muted)', marginBottom: 6 }}>
                  {lp.snapshot_date} ·{' '}
                  {isLive
                    ? lp.baseline_locked
                      ? 'T0 baseline locked'
                      : `+${lp.added.length} / -${lp.removed.length} vs ${lp.prior_snapshot_date}`
                    : `HTTP ${lp.http_status ?? 'err'}`}
                </div>
                {isLive && (
                  <>
                    <div style={{ fontSize: 11.5, color: 'var(--ink)', lineHeight: 1.45 }}>
                      {(isExpanded ? lp.executives : lp.executives.slice(0, 3)).map((ex, i) => (
                        <div key={i} style={{ marginBottom: 2 }}>
                          <strong>{ex.name}</strong> — <span style={{ color: 'var(--ink-muted)' }}>{ex.title}</span>
                        </div>
                      ))}
                    </div>
                    {lp.executives.length > 3 && (
                      <button
                        className="ticker-cta"
                        style={{ marginTop: 6, fontSize: 10, padding: '2px 7px' }}
                        onClick={() => setExpandedCompanyId(isExpanded ? null : c.id)}
                      >
                        {isExpanded ? 'Show fewer' : `Show all ${lp.executives.length} executives`}
                      </button>
                    )}
                  </>
                )}
              </div>
            );
          })}
        </div>
      </section>
    </div>
  );
};
