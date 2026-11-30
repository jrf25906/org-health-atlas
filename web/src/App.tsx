import React, { useEffect, useMemo, useState } from 'react';
import { ArrowUpRight } from 'lucide-react';
import { AtlasBundle, CompanyRecord } from './types';
import { Seismograph } from './components/Seismograph';
import { DossierDrawer, LedgerTab } from './components/DossierDrawer';
import { SayVsDoMatrix } from './components/SayVsDoMatrix';
import { HiringWeather } from './components/HiringWeather';
import { GovernanceMoat } from './components/GovernanceMoat';

type SortKey = 'turbulence' | 'rhetoric' | 'restructurings' | 'recent' | 'name';
type ViewMode = 'seismograph' | 'say_vs_do' | 'governance' | 'weather';

function regimeTone(score: number): 'high' | 'active' | 'calm' {
  if (score >= 62) return 'high';
  if (score >= 35) return 'active';
  return 'calm';
}

export const App: React.FC = () => {
  const [atlas, setAtlas] = useState<AtlasBundle | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selectedSector, setSelectedSector] = useState<string>('ALL');
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [sortBy, setSortBy] = useState<SortKey>('turbulence');
  const [viewMode, setViewMode] = useState<ViewMode>('seismograph');
  const [showNoise, setShowNoise] = useState<boolean>(true);
  const [activeCompany, setActiveCompany] = useState<CompanyRecord | null>(null);
  const [drawerInitialTab, setDrawerInitialTab] = useState<LedgerTab>('verified');

  useEffect(() => {
    fetch('/data/atlas.json')
      .then((res) => {
        if (!res.ok) throw new Error(`Failed to load atlas snapshot (${res.status})`);
        return res.json();
      })
      .then((data: AtlasBundle) => setAtlas(data))
      .catch((err: Error) => setError(err.message));
  }, []);

  const visibleCompanies = useMemo(() => {
    if (!atlas) return [];
    const q = searchQuery.trim().toLowerCase();
    const list = atlas.companies.filter((c) => {
      if (selectedSector !== 'ALL' && c.sector !== selectedSector) return false;
      if (q) {
        return (
          c.name.toLowerCase().includes(q) ||
          c.ticker.toLowerCase().includes(q) ||
          c.subsector.toLowerCase().includes(q) ||
          c.hq_location.toLowerCase().includes(q)
        );
      }
      return true;
    });

    list.sort((a, b) => {
      switch (sortBy) {
        case 'turbulence':
          return b.metrics.turbulence_index - a.metrics.turbulence_index || a.name.localeCompare(b.name);
        case 'rhetoric':
          return (
            (b.human_capital_diff?.rhetoric_shift_score ?? -1) -
              (a.human_capital_diff?.rhetoric_shift_score ?? -1) ||
            b.metrics.turbulence_index - a.metrics.turbulence_index
          );
        case 'restructurings':
          return (
            b.metrics.restructuring_36m - a.metrics.restructuring_36m ||
            b.metrics.departures_36m - a.metrics.departures_36m
          );
        case 'recent':
          return (b.metrics.latest_major_date || '').localeCompare(a.metrics.latest_major_date || '');
        case 'name':
          return a.name.localeCompare(b.name);
      }
    });
    return list;
  }, [atlas, selectedSector, searchQuery, sortBy]);

  if (error) {
    return (
      <div className="atlas-shell">
        <p style={{ color: 'var(--vermilion)' }}>Error loading Org-Health Atlas: {error}</p>
      </div>
    );
  }

  if (!atlas) {
    return (
      <div className="atlas-shell">
        <p className="mono" style={{ fontSize: 13, color: 'var(--ink-muted)' }}>
          Loading live regulatory dataset…
        </p>
      </div>
    );
  }

  const generatedLabel = new Date(atlas.generated_at).toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });

  const deiPrior = atlas.summary.dei_mentions_prior ?? 0;
  const deiLatest = atlas.summary.dei_mentions_latest ?? 0;
  const deiDropPct = deiPrior > 0 ? Math.round(((deiLatest - deiPrior) / deiPrior) * 100) : 0;
  const aiPrior = atlas.summary.ai_mentions_prior ?? 0;
  const aiLatest = atlas.summary.ai_mentions_latest ?? 0;

  const openDossier = (comp: CompanyRecord, tab: LedgerTab = 'verified') => {
    setDrawerInitialTab(tab);
    setActiveCompany(comp);
  };

  return (
    <div className="atlas-shell">
      {/* Broadsheet Masthead */}
      <header className="masthead">
        <div className="masthead-dateline">
          <span>ORG-HEALTH ATLAS · VOL. I · PRIMARY SEC EDGAR SPINE</span>
          <span>
            LIVE SNAPSHOT: {generatedLabel.toUpperCase()} · {atlas.window_months}-MONTH ROLLING WINDOW
          </span>
        </div>

        <div className="masthead-main">
          <div>
            <h1 className="masthead-title">The Corporate Turbulence Seismograph</h1>
            <p className="masthead-deck">
              A living atlas of organizational health built exclusively from verifiable primary regulatory
              filings. Contrasts <strong>8-K turbulence</strong> (&ldquo;Do&rdquo;) against{' '}
              <strong>10-K Human Capital rhetoric &amp; headcount diffs</strong> (&ldquo;Say&rdquo;).
            </p>
          </div>

          <div className="masthead-stats">
            <div className="stat-cell">
              <span className="stat-value">{atlas.summary.filings_inspected}</span>
              <span className="stat-label">Live 8-Ks Inspected</span>
            </div>
            <div className="stat-cell">
              <span className="stat-value vermilion">{atlas.summary.restructuring_filings}</span>
              <span className="stat-label">Item 2.05 Restructurings</span>
            </div>
            <div className="stat-cell">
              <span className="stat-value">{atlas.summary.exec_departures}</span>
              <span className="stat-label">Verified Exec Exits</span>
            </div>
            <div className="stat-cell">
              <span className="stat-value teal">{atlas.summary.noise_filtered_by_skeptic}</span>
              <span className="stat-label">Noise Filtered by Skeptic</span>
            </div>
          </div>
        </div>

        {/* 10-K Say vs. Do Broadsheet Ticker */}
        {atlas.summary.ten_k_diffs_analyzed ? (
          <div className="say-do-ticker">
            <div className="say-do-ticker-items">
              <span className="ticker-tag">10-K SAY VS. DO PULSE ({atlas.summary.ten_k_diffs_analyzed} DIFFS)</span>
              <span>
                DEI &amp; Belonging mentions:{' '}
                <strong style={{ color: 'var(--vermilion)' }}>
                  {deiPrior} → {deiLatest} ({deiDropPct}%)
                </strong>
              </span>
              <span>
                AI &amp; Automation mentions:{' '}
                <strong style={{ color: 'var(--cobalt)' }}>
                  {aiPrior} → {aiLatest}
                </strong>
              </span>
              <span>
                State WARN layoffs:{' '}
                <strong style={{ color: 'var(--vermilion)' }}>
                  {(atlas.summary.warn_workers_affected ?? 0).toLocaleString('en-US')} workers
                </strong>
              </span>
              <span>
                Live ATS feeds:{' '}
                <strong>
                  {atlas.summary.ats_live_feeds ?? 0} live ({(atlas.summary.ats_total_open_roles ?? 0).toLocaleString('en-US')}+ open)
                </strong>
              </span>
              {atlas.summary.median_ceo_pay_ratio ? (
                <span>
                  Median CEO pay ratio:{' '}
                  <strong>{atlas.summary.median_ceo_pay_ratio}:1</strong>
                </span>
              ) : null}
            </div>
            <button
              className="ticker-cta"
              onClick={() => setViewMode(viewMode === 'governance' ? 'seismograph' : 'governance')}
            >
              {viewMode === 'governance' ? 'Back to Seismograph Wall' : 'Proxy & Leadership Moat →'}
            </button>
          </div>
        ) : null}
      </header>

      {/* Sector Pulse Strip (Layer 3 Preview) */}
      <section aria-label="Sector Pulse">
        <div className="section-kicker">
          <span className="kicker-title">Sector Pulse · Layer 3 Peer Rollup (Seeded)</span>
          <span className="kicker-sub">Click a sector to filter below</span>
        </div>

        <div className="sector-strip">
          {atlas.sectors.map((sec) => {
            const isActive = selectedSector === sec.name;
            const tone = regimeTone(sec.avg_turbulence);
            return (
              <button
                key={sec.name}
                className={`sector-card ${isActive ? 'active' : ''}`}
                onClick={() => setSelectedSector(isActive ? 'ALL' : sec.name)}
              >
                <div className="sector-card-top">
                  <span className="sector-name">{sec.name}</span>
                  <span className={`sector-avg score-num ${tone}`} style={{ fontSize: 24 }}>
                    {sec.avg_turbulence}
                  </span>
                </div>
                <div className="sector-meta">
                  <span>{sec.company_count} peers</span>
                  <span>{sec.total_restructurings_36m} restruct.</span>
                  <span>{sec.total_departures_36m} exits</span>
                  <span>{sec.total_noise_filtered_36m} filtered</span>
                </div>
                <div className="sector-extremes">
                  <span>
                    Peak: <strong>{sec.highest_turbulence_company.name}</strong> (
                    {sec.highest_turbulence_company.score})
                  </span>
                  <span>
                    Calmest: <strong>{sec.calmest_company.name}</strong> ({sec.calmest_company.score})
                  </span>
                </div>
              </button>
            );
          })}
        </div>
      </section>

      {/* Toolbar */}
      <div className="toolbar">
        <div className="filter-pills">
          <button
            className={`pill ${viewMode === 'seismograph' ? 'active' : ''}`}
            onClick={() => setViewMode('seismograph')}
          >
            Seismograph Wall
          </button>
          <button
            className={`pill ${viewMode === 'say_vs_do' ? 'active' : ''}`}
            onClick={() => setViewMode('say_vs_do')}
          >
            Say vs. Do · 10-K
          </button>
          <button
            className={`pill ${viewMode === 'governance' ? 'active' : ''}`}
            onClick={() => setViewMode('governance')}
          >
            Proxy, Roster &amp; Form 4
          </button>
          <button
            className={`pill ${viewMode === 'weather' ? 'active' : ''}`}
            onClick={() => setViewMode('weather')}
          >
            WARN, NLRB &amp; Hiring
          </button>

          <span className="toolbar-divider" aria-hidden="true" />

          <button
            className={`pill ${selectedSector === 'ALL' ? 'active' : ''}`}
            onClick={() => setSelectedSector('ALL')}
          >
            All {atlas.summary.companies_tracked}
          </button>
          {atlas.sectors.map((s) => (
            <button
              key={s.name}
              className={`pill ${selectedSector === s.name ? 'active' : ''}`}
              onClick={() => setSelectedSector(s.name)}
            >
              {s.name} ({s.company_count})
            </button>
          ))}
        </div>

        <div className="toolbar-right">
          <input
            type="search"
            className="search-input"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Filter company or ticker…"
            aria-label="Filter company or ticker"
          />

          {viewMode === 'seismograph' && (
            <>
              <label className="toggle-noise">
                <input
                  type="checkbox"
                  checked={showNoise}
                  onChange={(e) => setShowNoise(e.target.checked)}
                />
                Show skeptic-filtered ticks
              </label>

              <select
                className="sort-select"
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value as SortKey)}
                aria-label="Sort companies"
              >
                <option value="turbulence">Sort: Turbulence Index</option>
                <option value="rhetoric">Sort: 10-K Rhetoric Shift</option>
                <option value="restructurings">Sort: Most Restructurings</option>
                <option value="recent">Sort: Latest Major Filing</option>
                <option value="name">Sort: Alphabetical</option>
              </select>
            </>
          )}
        </div>
      </div>

      {viewMode === 'say_vs_do' ? (
        <SayVsDoMatrix
          companies={visibleCompanies}
          onOpenDossier={(comp) => openDossier(comp, 'say_vs_do')}
        />
      ) : viewMode === 'governance' ? (
        <GovernanceMoat
          companies={visibleCompanies}
          onOpenDossier={(comp) => openDossier(comp, 'verified')}
        />
      ) : viewMode === 'weather' ? (
        <HiringWeather
          companies={visibleCompanies}
          onOpenDossier={(comp) => openDossier(comp, 'verified')}
        />
      ) : (
        <>
          {/* Legend */}
          <div className="legend-bar">
            <div className="legend-items">
              <span className="legend-item">
                <span className="swatch vermilion" /> Restructuring / Exit (Item 2.05)
              </span>
              <span className="legend-item">
                <span className="swatch ochre" /> Verified Leadership Departure (Item 5.02)
              </span>
              <span className="legend-item">
                <span className="swatch teal" /> C-Suite Appointment
              </span>
              <span className="legend-item">
                <span className="swatch stone" /> Sub-baseline tick = Routine noise filtered by Skeptic
              </span>
            </div>
            <span className="mono" style={{ fontSize: 11 }}>
              Click any specimen card for primary SEC evidence &amp; 10-K diff
            </span>
          </div>

          {/* Seismograph Specimen Grid */}
          <main className="specimen-grid">
            {visibleCompanies.map((comp) => {
              const tone = regimeTone(comp.metrics.turbulence_index);
              const hc = comp.human_capital_diff;
              return (
                <article
                  key={comp.id}
                  className="specimen-card"
                  onClick={() => openDossier(comp, 'verified')}
                  tabIndex={0}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      openDossier(comp, 'verified');
                    }
                  }}
                >
                  <div className="specimen-header">
                    <div>
                      <div className="specimen-title-row">
                        <h2 className="specimen-name">{comp.name}</h2>
                        <span className="specimen-ticker">{comp.ticker}</span>
                      </div>
                      <div className="specimen-sub">
                        {comp.sector} · {comp.hq_location}
                      </div>
                    </div>

                    <div className="score-block">
                      <div className={`score-num ${tone}`}>{comp.metrics.turbulence_index}</div>
                      <span className={`regime-tag ${tone}`}>{comp.metrics.regime}</span>
                    </div>
                  </div>

                  <Seismograph data={comp.monthly_waveform} showNoise={showNoise} height={82} />

                  <div className="specimen-metrics">
                    <div className="mini-metric">
                      <span
                        className="mini-val"
                        style={{ color: comp.metrics.restructuring_36m > 0 ? 'var(--vermilion)' : undefined }}
                      >
                        {comp.metrics.restructuring_36m}
                      </span>
                      <span className="mini-lbl">Restructurings</span>
                    </div>
                    <div className="mini-metric">
                      <span
                        className="mini-val"
                        style={{ color: comp.metrics.departures_36m > 0 ? 'var(--ochre)' : undefined }}
                      >
                        {comp.metrics.departures_36m}{' '}
                        <span style={{ fontSize: 11, fontWeight: 400, color: 'var(--ink-muted)' }}>
                          ({comp.metrics.departures_12m}/12m)
                        </span>
                      </span>
                      <span className="mini-lbl">Exec Exits</span>
                    </div>
                    <div className="mini-metric">
                      <span className="mini-val">
                        {hc?.latest_headcount ? `${Math.round(hc.latest_headcount / 1000)}k` : '—'}
                        {hc?.headcount_delta_pct !== null && hc?.headcount_delta_pct !== undefined && (
                          <span
                            style={{
                              fontSize: 11,
                              marginLeft: 5,
                              color:
                                hc.headcount_delta_pct <= -3
                                  ? 'var(--vermilion)'
                                  : hc.headcount_delta_pct >= 3
                                  ? 'var(--teal)'
                                  : 'var(--ink-muted)',
                            }}
                          >
                            {hc.headcount_delta_pct > 0 ? '+' : ''}
                            {hc.headcount_delta_pct.toFixed(1)}%
                          </span>
                        )}
                      </span>
                      <span className="mini-lbl">10-K Headcount</span>
                    </div>
                  </div>

                  {/* Compact 10-K Say-vs-Do Callout inside Specimen Card */}
                  {hc && (
                    <div
                      className="card-rhetoric-strip"
                      onClick={(e) => {
                        e.stopPropagation();
                        openDossier(comp, 'say_vs_do');
                      }}
                      title="Open 10-K Say vs. Do Rhetoric Diff"
                    >
                      <span className="mono rhetoric-pill">10-K DIFF {hc.rhetoric_shift_score}</span>
                      <span className="rhetoric-line">{hc.headline}</span>
                    </div>
                  )}

                  <div className="specimen-footer">
                    <div className="latest-anchor" title={comp.metrics.latest_major_title}>
                      <strong>{comp.metrics.latest_major_date || '36m'}</strong>
                      {comp.metrics.latest_major_title}
                    </div>
                    <span className="open-link">
                      Dossier <ArrowUpRight size={13} />
                    </span>
                  </div>
                </article>
              );
            })}
          </main>
        </>
      )}

      {/* Compounding Architecture Footer */}
      <footer className="spine-banner">
        <div>
          <div className="spine-col-head">
            <span className="spine-dot live" /> v1 · SEC 8-K + 10-K Say vs. Do (Active)
          </div>
          <p className="spine-desc">
            Automated ingestion of Item 2.05/2.06/5.02 8-Ks plus YoY Item 1 Human Capital 10-K diffs in a
            canonical SQLite <span className="mono">SignalEvent</span> store.
          </p>
        </div>
        <div>
          <div className="spine-col-head">
            <span className="spine-dot live" /> v2 · WARN &amp; ATS Hiring/RTO Stream (Active)
          </div>
          <p className="spine-desc">
            Live CA/TX/OR State WARN layoff filings + {atlas.summary.ats_live_feeds ?? 8} open company ATS
            feeds writing directly into the canonical <span className="mono">SignalEvent</span> &amp;{' '}
            <span className="mono">ats_snapshots</span> spine.
          </p>
        </div>
        <div>
          <div className="spine-col-head">
            <span className="spine-dot live" /> v3 · 25-Company Sector Peer Benchmarks (Active)
          </div>
          <p className="spine-desc">
            Full peer cohorts across Big Tech &amp; AI, Consumer &amp; Apparel, and Auto &amp; Mobility via one
            idempotent <span className="mono">pipeline/run_all.py</span> orchestrator ready for nightly runs.
          </p>
        </div>
      </footer>

      {activeCompany && (
        <DossierDrawer
          company={activeCompany}
          showNoise={showNoise}
          initialTab={drawerInitialTab}
          onClose={() => setActiveCompany(null)}
        />
      )}
    </div>
  );
};
