import React, { useEffect, useMemo, useState } from 'react';
import { ArrowUpRight, Check, Copy, FileText, Printer } from 'lucide-react';
import { AtlasBundle, CompanyRecord, EditorialNote, ExTaxonomy } from './types';
import { Seismograph } from './components/Seismograph';
import { DossierDrawer, LedgerTab } from './components/DossierDrawer';
import { SayVsDoMatrix } from './components/SayVsDoMatrix';
import { HiringWeather } from './components/HiringWeather';
import { GovernanceMoat } from './components/GovernanceMoat';
import { BriefingView, disclosureProfile, effectiveTaxonomy, taxonomyTone } from './components/BriefingView';
import { DispatchView } from './components/DispatchView';

type SortKey = 'turbulence' | 'rhetoric' | 'restructurings' | 'recent' | 'name';
type ViewMode = 'seismograph' | 'briefing' | 'dispatch' | 'say_vs_do' | 'governance' | 'weather';

function regimeTone(score: number): 'high' | 'active' | 'calm' {
  if (score >= 68) return 'high';
  if (score >= 40) return 'active';
  return 'calm';
}

export const App: React.FC = () => {
  const [atlas, setAtlas] = useState<AtlasBundle | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selectedSector, setSelectedSector] = useState<string>('ALL');
  const [selectedTaxonomy, setSelectedTaxonomy] = useState<ExTaxonomy | 'ALL'>('ALL');
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [sortBy, setSortBy] = useState<SortKey>('turbulence');
  const [viewMode, setViewMode] = useState<ViewMode>('seismograph');
  const [showNoise, setShowNoise] = useState<boolean>(true);
  const [activeCompanyId, setActiveCompanyId] = useState<string | null>(null);
  const [drawerInitialTab, setDrawerInitialTab] = useState<LedgerTab>('debate');
  const [showMethodology, setShowMethodology] = useState<boolean>(false);
  const [showCommission, setShowCommission] = useState<boolean>(false);
  const [briefCopied, setBriefCopied] = useState<boolean>(false);
  const [notesApiAvailable, setNotesApiAvailable] = useState<boolean>(false);

  const isLocalDev =
    typeof window !== 'undefined' &&
    (window.location.hostname === '127.0.0.1' || window.location.hostname === 'localhost');

  useEffect(() => {
    fetch('./data/atlas.json')
      .then((res) => {
        if (!res.ok) throw new Error(`Failed to load atlas snapshot (${res.status})`);
        return res.json();
      })
      .then(async (data: AtlasBundle) => {
        // Only probe local dev editorial-notes API on loopback dev server (zero 404s on static public hosting)
        if (isLocalDev) {
          try {
            const notesRes = await fetch('/api/editorial-notes');
            const ct = (notesRes.headers.get('content-type') || '').toLowerCase();
            if (notesRes.ok && ct.includes('application/json')) {
              const notesMap = (await notesRes.json()) as Record<string, EditorialNote>;
              setNotesApiAvailable(true);
              data = {
                ...data,
                companies: data.companies.map((c) => ({
                  ...c,
                  editorial_note: notesMap[c.id] ?? null,
                })),
              };
            } else {
              setNotesApiAvailable(false);
            }
          } catch {
            setNotesApiAvailable(false);
          }
        } else {
          setNotesApiAvailable(false);
        }
        setAtlas(data);
      })
      .catch((err: Error) => setError(err.message));
  }, []);

  const handleNoteSaved = (companyId: string, note: EditorialNote | null) => {
    setAtlas((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        companies: prev.companies.map((c) => (c.id === companyId ? { ...c, editorial_note: note } : c)),
      };
    });
  };

  const activeCompany = useMemo(
    () => (atlas && activeCompanyId ? atlas.companies.find((c) => c.id === activeCompanyId) ?? null : null),
    [atlas, activeCompanyId],
  );

  const visibleCompanies = useMemo(() => {
    if (!atlas) return [];
    const q = searchQuery.trim().toLowerCase();
    const list = atlas.companies.filter((c) => {
      if (selectedSector !== 'ALL' && c.sector !== selectedSector) return false;
      if (selectedTaxonomy !== 'ALL' && effectiveTaxonomy(c).label !== selectedTaxonomy) return false;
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
  }, [atlas, selectedSector, selectedTaxonomy, searchQuery, sortBy]);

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

  const openDossier = (comp: CompanyRecord, tab: LedgerTab = 'debate') => {
    setDrawerInitialTab(tab);
    setActiveCompanyId(comp.id);
  };

  const BRIEF_REQUEST_TEMPLATE = `Subject: 72-Hour Target Diligence Brief Request

Target Public Company (Ticker): [e.g., NKE]
3–5 Public Peer Benchmarks: [e.g., LULU, UAA, VFC, GAP]
Decision / Meeting Date: [e.g., Next Tuesday's Partner Pitch / Board Prep]
Mandate Context: [Search / Board Advisory / PE Diligence / Governance]
Key Workforce or Leadership Assumption to Stress-Test: [1–2 sentences]
Requested Tier: [Founding Partner Pilot ($2,500) | Standard 72-Hour Sprint ($5,000)]`;

  const copyBriefTemplate = async () => {
    try {
      await navigator.clipboard.writeText(BRIEF_REQUEST_TEMPLATE);
      setBriefCopied(true);
      window.setTimeout(() => setBriefCopied(false), 2000);
    } catch {
      setBriefCopied(false);
    }
  };

  return (
    <>
    <div className="atlas-shell atlas-screen-only">
      {/* Broadsheet Masthead */}
      <header className="masthead">
        <div className="masthead-dateline">
          <span>
            ORG-HEALTH ATLAS · {(atlas.roster?.client_label ?? 'PUBLIC 25-COMPANY SAMPLE BENCHMARK').toUpperCase()}
          </span>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <span>
              FILINGS SNAPSHOT {generatedLabel.toUpperCase()} · {atlas.window_months}-MONTH WINDOW
            </span>
            {isLocalDev ? (
              <button
                className="ticker-cta"
                style={{ padding: '2px 8px', fontSize: 10, display: 'inline-flex', alignItems: 'center', gap: 4 }}
                onClick={() => window.print()}
              >
                <Printer size={11} />
                Print Board PDF
              </button>
            ) : (
              <button
                className="ticker-cta"
                style={{ padding: '2px 8px', fontSize: 10, display: 'inline-flex', alignItems: 'center', gap: 4 }}
                onClick={() => setShowCommission(true)}
              >
                <FileText size={11} />
                Request Signed Brief (PDF)
              </button>
            )}
            <button
              className="ticker-cta"
              style={{ padding: '2px 8px', fontSize: 10 }}
              onClick={() => setShowMethodology(true)}
            >
              Methodology &amp; Coverage
            </button>
          </div>
        </div>

        <div className="masthead-main">
          <div>
            <h1 className="masthead-title">The Org-Health Atlas</h1>
            <p className="masthead-deck">
              Filing-driven executive &amp; workforce diligence for{' '}
              <strong>Boutique Search, Leadership Advisory, and PE Deal Partners</strong> — reconciling SEC
              8-K/10-K/Proxy disclosures, state WARN notices, and officer rosters into meeting-ready client briefs.
            </p>
            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginTop: 14, alignItems: 'center' }}>
              <button
                className="pill active"
                style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '8px 14px', fontSize: 12 }}
                onClick={() => setShowCommission(true)}
              >
                Commission a 72-Hour Target Brief
                <ArrowUpRight size={13} />
              </button>
              <span className="mono" style={{ fontSize: 11, color: 'var(--ink-muted)' }}>
                1 public target + 3–5 peers · Signed 6-page PDF + 30-min executive readout · Founding slots $2,500
              </span>
            </div>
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
              <span className="stat-label">Officer &amp; Board Exits</span>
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
              {viewMode === 'governance' ? 'Back to Seismograph Wall' : 'Executive Pay & Governance →'}
            </button>
          </div>
        ) : null}
      </header>

      {/* Sector Pulse Strip */}
      <section aria-label="Sector Benchmarks">
        <div className="section-kicker">
          <span className="kicker-title">Sector Benchmarks ({atlas.summary.companies_tracked} Companies)</span>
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
            className={`pill ${viewMode === 'briefing' ? 'active' : ''}`}
            onClick={() => setViewMode('briefing')}
          >
            Briefing &amp; Contradictions
            {atlas.summary.contradictions_detected ? ` (${atlas.summary.contradictions_detected})` : ''}
          </button>
          <button
            className={`pill ${viewMode === 'dispatch' ? 'active' : ''}`}
            onClick={() => setViewMode('dispatch')}
          >
            Weekly Dispatch &amp; Clock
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
                value={selectedTaxonomy}
                onChange={(e) => setSelectedTaxonomy(e.target.value as ExTaxonomy | 'ALL')}
                aria-label="Filter by EX Taxonomy"
              >
                <option value="ALL">EX Taxonomy: All</option>
                <option value="Structural Rot">Structural Rot</option>
                <option value="Acute Strain">Acute Strain</option>
                <option value="Managed Transition">Managed Transition</option>
                <option value="Healthy Reset">Healthy Reset</option>
              </select>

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

      {viewMode === 'briefing' ? (
        <BriefingView
          companies={visibleCompanies}
          onOpenDebate={(comp) => openDossier(comp, 'debate')}
        />
      ) : viewMode === 'dispatch' ? (
        <DispatchView
          companies={visibleCompanies}
          dispatch={atlas.weekly_dispatch}
          weeklyDiff={atlas.weekly_diff}
          calibration={atlas.calibration_ledger}
          isLocalDev={isLocalDev}
          onOpenDossier={(comp) => openDossier(comp, 'debate')}
          onPrintBoardDossier={() => window.print()}
          onOpenCommission={() => setShowCommission(true)}
        />
      ) : viewMode === 'say_vs_do' ? (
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
              const effTax = effectiveTaxonomy(comp);
              const profile = disclosureProfile(comp);
              const allFlags = comp.contradictions ?? [];
              const divCount = allFlags.filter((x) => (x.signal_class ?? 'context') === 'divergence').length;
              const ctxCount = allFlags.length - divCount;
              return (
                <article
                  key={comp.id}
                  className="specimen-card"
                  onClick={() => openDossier(comp, 'debate')}
                  tabIndex={0}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      openDossier(comp, 'debate');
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

                  <div className="card-ex-strip">
                    {effTax.source === 'editor' && effTax.label ? (
                      <span className={`tax-badge tone-${taxonomyTone(effTax.label)}`}>
                        ★ Signed: {effTax.label}
                      </span>
                    ) : (
                      <span className={`tax-badge tone-${profile.tone}`}>
                        {profile.label}
                      </span>
                    )}
                    {divCount > 0 ? (
                      <span className="mono" style={{ fontSize: 10.5, color: 'var(--vermilion)', fontWeight: 600 }}>
                        {divCount} divergence{divCount === 1 ? '' : 's'}
                        {ctxCount > 0 ? ` · ${ctxCount} context` : ''}
                      </span>
                    ) : ctxCount > 0 ? (
                      <span className="mono" style={{ fontSize: 10.5, color: 'var(--ink-muted)', fontWeight: 600 }}>
                        {ctxCount} context flag{ctxCount === 1 ? '' : 's'}
                      </span>
                    ) : null}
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

      {/* Coverage & Methodology Footer */}
      <footer className="spine-banner">
        <div>
          <div className="spine-col-head">
            <span className="spine-dot live" /> SEC Filings Coverage (8-K · 10-K · DEF 14A)
          </div>
          <p className="spine-desc">
            {atlas.summary.ten_k_diffs_analyzed ?? 25}/25 YoY 10-K Human Capital diffs ·{' '}
            {atlas.summary.proxy_ratios_tracked ?? 0}/25 DEF 14A pay ratios ·{' '}
            {atlas.summary.leadership_rosters_tracked ?? 0}/25 10-K officer rosters.
          </p>
        </div>
        <div>
          <div className="spine-col-head">
            <span className="spine-dot live" /> State WARN · NLRB · Officer Form 4
          </div>
          <p className="spine-desc">
            6-state WARN network (CA 2023–26 · WA · TX 2024–26 · NY 2023–Mar 2025 · MD 2023–26 · OR 2023–26). Officer
            Form 4 tracks up to 50 recent filings/co. strictly for <span className="mono">isOfficer=1</span>.
          </p>
        </div>
        <div>
          <div className="spine-col-head">
            <span className="spine-dot live" /> Open Career APIs ({atlas.summary.ats_live_feeds ?? 0}/25)
          </div>
          <p className="spine-desc">
            Public JSON feeds only; {atlas.summary.companies_tracked - (atlas.summary.ats_live_feeds ?? 0)} gated or
            temporarily rate-limited portals are left unestimated.{' '}
            <button
              className="sec-link"
              style={{ background: 'none', border: 'none', padding: 0 }}
              onClick={() => setShowMethodology(true)}
            >
              Read full methodology →
            </button>
          </p>
        </div>
      </footer>

      {showCommission && (
        <div
          className="drawer-backdrop"
          onClick={() => setShowCommission(false)}
          role="dialog"
          aria-modal="true"
          aria-label="Commission a 72-Hour Target Diligence Brief"
        >
          <div className="drawer-panel" onClick={(e) => e.stopPropagation()}>
            <div className="drawer-top">
              <div>
                <div className="mono" style={{ fontSize: 10, letterSpacing: '0.1em', color: 'var(--vermilion)', fontWeight: 700 }}>
                  PRIVATE CLIENT DILIGENCE · 72-HOUR TURNAROUND
                </div>
                <h2 className="specimen-name" style={{ fontSize: 28, marginTop: 4 }}>
                  Commission a 72-Hour Target Brief
                </h2>
                <div className="specimen-sub">
                  Built for Boutique Executive Search, Leadership Advisory, and PE Deal Partners preparing for
                  management meetings, pitch decks, or candidate briefings.
                </div>
              </div>
              <button
                className="drawer-close"
                onClick={() => setShowCommission(false)}
                aria-label="Close brief request modal"
              >
                ×
              </button>
            </div>

            <div className="event-card" style={{ borderLeft: '3px solid var(--ink)' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', flexWrap: 'wrap', gap: 8 }}>
                <h3 className="event-title" style={{ margin: 0 }}>1. 72-Hour Signed Diligence Sprint</h3>
                <span className="mono" style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--vermilion)' }}>
                  $2,500 Founding Pilot (3 slots) · $5,000 List
                </span>
              </div>
              <p className="event-summary" style={{ marginTop: 8 }}>
                • <strong>Scope:</strong> 1 U.S. publicly traded target + 3–5 named public peer benchmarks (reconciled
                across SEC 8-K, 10-K, DEF 14A, Form 4, 6-state WARN, NLRB, and DOL LCA filings).<br />
                • <strong>Deliverable:</strong> Crisp 6-page partner-signed PDF brief — Page 1 Executive Verdict, 3
                Material Findings paired with Credible Alternative Explanations, <strong>5 Management / Board Chair
                Questions &amp; Exact Internal Records to Request</strong>, plus 1-page peer snapshots.<br />
                • <strong>Advisory Readout:</strong> 30-minute private executive call with James Farmer (former
                Fortune-500 HR/Talent/EX executive — Nike, GM, Amazon) + client-use rights.
              </p>
            </div>

            <div className="event-card">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', flexWrap: 'wrap', gap: 8 }}>
                <h3 className="event-title" style={{ margin: 0 }}>2. Quarterly + Catalyst Watchtower Retainer</h3>
                <span className="mono" style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--ink)' }}>
                  $12,000–$20,000 / year
                </span>
              </div>
              <p className="event-summary" style={{ marginTop: 8 }}>
                Available following an initial sprint. Four quarterly peer-set brief updates plus trigger-based alerts
                when a tracked company files an Item 2.05 restructuring, Item 5.02 C-suite exit, state WARN cluster,
                or material officer-roster change.
              </p>
            </div>

            <div className="event-card" style={{ background: '#fbf9f5' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginBottom: 8, flexWrap: 'wrap' }}>
                <span className="mono" style={{ fontSize: 10.5, fontWeight: 700, letterSpacing: '0.08em' }}>
                  BRIEF REQUEST TEMPLATE (COPY &amp; SEND)
                </span>
                <button
                  type="button"
                  className="pill active"
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 11 }}
                  onClick={copyBriefTemplate}
                >
                  {briefCopied ? <Check size={12} /> : <Copy size={12} />}
                  {briefCopied ? 'Template Copied' : 'Copy Request Template'}
                </button>
              </div>
              <pre
                style={{
                  whiteSpace: 'pre-wrap',
                  fontFamily: 'var(--font-mono)',
                  fontSize: 11.5,
                  lineHeight: 1.55,
                  margin: 0,
                  color: 'var(--ink)',
                  background: '#ffffff',
                  border: '1px solid var(--rule-light)',
                  padding: '10px 12px',
                }}
              >
                {BRIEF_REQUEST_TEMPLATE}
              </pre>
              <p style={{ margin: '10px 0 0 0', fontSize: 12, color: 'var(--ink-muted)' }}>
                Note: Coverage applies strictly to U.S. publicly listed companies with SEC filings. Private-company
                targets are excluded unless paired with listed comparables. All client rosters are isolated from the
                public flagship benchmark.
              </p>
            </div>
          </div>
        </div>
      )}

      {showMethodology && (
        <div
          className="drawer-backdrop"
          onClick={() => setShowMethodology(false)}
          role="dialog"
          aria-modal="true"
          aria-label="Methodology and Data Coverage"
        >
          <div className="drawer-panel" onClick={(e) => e.stopPropagation()}>
            <div className="drawer-top">
              <div>
                <h2 className="specimen-name" style={{ fontSize: 30 }}>
                  Methodology &amp; Data Coverage
                </h2>
                <div className="specimen-sub">
                  Primary-source audit rules, known coverage limits, and scoring formulas
                </div>
              </div>
              <button
                className="drawer-close"
                onClick={() => setShowMethodology(false)}
                aria-label="Close methodology"
              >
                ×
              </button>
            </div>

            <div className="event-card">
              <h3 className="event-title">1. Turbulence Index (0–100)</h3>
              <p className="event-summary">
                Computed strictly inside the active 36-month window (bounded to today) using a smooth
                diminishing-returns curve: <span className="mono">100 × (1 − exp(−weighted / 340))</span>. Recent
                12-month verified events are weighted 1.0×; 13–36m events 0.45×. Combines SEC 8-K Item 2.05/2.06
                restructurings, verified officer &amp; board departures (excluding appointments, interim handoffs, and
                compensation boilerplate), scale-adjusted 6-state WARN layoffs (
                <span className="mono">min(140, warn% × 22 + √workers × 0.65)</span>), and YoY 10-K headcount
                contractions ≥ 4% (capped at 75 weighted pts).
              </p>
            </div>

            <div className="event-card">
              <h3 className="event-title">2. 10-K Rhetoric Shift Score (0–100)</h3>
              <p className="event-summary">
                Measured purely from symmetric per-1,000-word mention rate changes across 6 cultural themes
                (DEI/Belonging, AI/Automation, Efficiency/Restructuring, RTO/Workplace Mode, Pay/Wellbeing,
                Safety/Labor)—completely separated from headcount changes. Standalone &ldquo;equity&rdquo; is excluded
                from DEI to prevent stock-award false positives.
              </p>
            </div>

            <div className="event-card">
              <h3 className="event-title">3. Explicit Coverage Limits</h3>
              <p className="event-summary">
                • <strong>SEC 8-K Item 5.02:</strong> Parsed via a permanently cached, verbatim-grounded structured
                extractor (preserving dual-event departure+appointment filings) with 210-day same-person deduplication.<br />
                • <strong>State WARN (6 States):</strong> California EDD (full 36m: 2023–26 PDFs + current XLSX),
                Washington ESD (live search), Texas TWC (2024–26), New York DOL (legacy archive 2023–Mar 2025 + matched
                PDFs; Apr 2025+ migrated to Tableau), Maryland DOL (2023–26), and Oregon HECC (full 36m paginated).<br />
                • <strong>Form 4 Trading:</strong> Strictly filters to <span className="mono">isOfficer=1</span>,
                excludes corporate/foreign issuers and mandatory RSU sell-to-cover tax withholdings, scans up to 50
                recent filings/company, and displays exact start date when capped.<br />
                • <strong>NLRB Labor:</strong> Paginates up to 3 pages/company and displays exact sample size (n) and
                date span.<br />
                • <strong>Career APIs:</strong> {atlas.summary.ats_live_feeds ?? 0}/{atlas.summary.companies_tracked}{' '}
                live open JSON APIs in this snapshot (up to 14 configured; untagged roles are labeled Untagged rather
                than assumed on-site).<br />
                • <strong>DOL OFLC H-1B/LCA:</strong> Certified H-1B filings comparing FY2025 Q1 (Oct–Dec 2024) vs.
                FY2026 Q1 (Oct–Dec 2025) across {atlas.summary.dol_lca_tracked ?? 0} companies (
                {(atlas.summary.dol_lca_certified_latest ?? 0).toLocaleString('en-US')} latest certified LCAs; non-US
                headquarters report HQ share as n/a).<br />
                • <strong>Corporate /leadership Snapshots:</strong> Append-only weekly snapshots via polite standard
                HTTP ({atlas.summary.leadership_pages_live ?? 0}/{atlas.summary.companies_tracked} live HTML rosters;
                bot-gated and JS-only pages are labeled honestly without bypass).
              </p>
            </div>
            <div className="event-card">
              <h3 className="event-title">4. Primary Divergences, Operating Context &amp; Bull vs. Bear Desk</h3>
              <p className="event-summary">
                • <strong>Primary Divergences vs. Operating Context:</strong> 100% deterministic rules separate strict
                filing-vs-filing divergences (WARN without Item 2.05 — noting SEC materiality thresholds — 10-K officer
                roster exits without Item 5.02, discretionary officer Form 4 sales into strain, high Say-on-Pay dissent)
                from operating context (hiring-plus-layoff churn, NLRB activity, 10-K rhetoric shifts, DOL LCA hub shifts).<br />
                • <strong>Rival Bull vs. Bear Stress-Test:</strong> Locked strictly to verified primary-source filing
                records (zero Glassdoor, Blind, or stock-price extrapolation).<br />
                • <strong>Attribution:</strong> Public previews display neutral filing-activity profiles and clearly
                label automated stress-tests; <span className="mono">★ Signed</span> classifications appear strictly
                after human partner review.
              </p>
            </div>
          </div>
        </div>
      )}

      {activeCompany && (
        <DossierDrawer
          company={activeCompany}
          showNoise={showNoise}
          initialTab={drawerInitialTab}
          notesEditable={notesApiAvailable}
          onClose={() => setActiveCompanyId(null)}
          onNoteSaved={handleNoteSaved}
        />
      )}
    </div>

    {/* Dedicated Print-Only Executive Board Dossier */}
    <section className="print-board-dossier" aria-hidden="true">
      <div className="print-cover">
        <div className="print-masthead">
          <div>
            <div className="mono" style={{ fontSize: 9, letterSpacing: '0.1em' }}>
              {(atlas.roster?.client_label ?? 'PUBLIC FLAGSHIP EDITION').toUpperCase()} · BOARD INTELLIGENCE DOSSIER
            </div>
            <h1 style={{ fontFamily: 'Georgia, serif', fontSize: 22, margin: '4px 0 2px 0' }}>
              {atlas.roster?.title ?? 'The Org-Health Atlas'}
            </h1>
            <div style={{ fontSize: 11, color: '#555' }}>
              {atlas.roster?.subtitle ?? 'Primary-Source Corporate Turbulence & Culture Intelligence'}
            </div>
          </div>
          <div className="mono" style={{ textAlign: 'right', fontSize: 9.5 }}>
            <div>Snapshot: {atlas.generated_at.slice(0, 10)}</div>
            <div>Window: {atlas.window_months} Months</div>
            <div>Companies: {visibleCompanies.length}</div>
          </div>
        </div>

        <table className="print-table">
          <thead>
            <tr>
              <th>Company</th>
              <th>Sector</th>
              <th style={{ textAlign: 'right' }}>Index</th>
              <th>EX Classification</th>
              <th style={{ textAlign: 'right' }}>2.05</th>
              <th style={{ textAlign: 'right' }}>WARN</th>
              <th style={{ textAlign: 'right' }}>HC YoY</th>
              <th style={{ textAlign: 'right' }}>Flags</th>
            </tr>
          </thead>
          <tbody>
            {visibleCompanies.map((c) => {
              const eff = effectiveTaxonomy(c);
              const prefix = eff.source === 'editor' ? '★ Signed: ' : 'AI Stress-Test: ';
              return (
                <tr key={c.id}>
                  <td>
                    <strong>{c.name}</strong> <span className="mono">({c.ticker})</span>
                  </td>
                  <td>{c.sector}</td>
                  <td className="mono" style={{ textAlign: 'right', fontWeight: 700 }}>
                    {c.metrics.turbulence_index}
                  </td>
                  <td>{eff.label ? `${prefix}${eff.label}` : '—'}</td>
                  <td className="mono" style={{ textAlign: 'right' }}>
                    {c.metrics.restructuring_36m}
                  </td>
                  <td className="mono" style={{ textAlign: 'right' }}>
                    {(c.metrics.warn_workers_36m ?? 0).toLocaleString('en-US')}
                  </td>
                  <td className="mono" style={{ textAlign: 'right' }}>
                    {c.human_capital_diff?.headcount_delta_pct !== null &&
                    c.human_capital_diff?.headcount_delta_pct !== undefined
                      ? `${c.human_capital_diff.headcount_delta_pct > 0 ? '+' : ''}${c.human_capital_diff.headcount_delta_pct.toFixed(1)}%`
                      : '—'}
                  </td>
                  <td className="mono" style={{ textAlign: 'right' }}>
                    {(c.contradictions ?? []).length}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {visibleCompanies.map((c) => {
        const eff = effectiveTaxonomy(c);
        return (
          <article key={c.id} className="print-company-sheet">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', marginBottom: 6 }}>
              <h2 style={{ fontFamily: 'Georgia, serif', fontSize: 16, margin: 0 }}>
                {c.name} ({c.ticker}) · {c.sector}
              </h2>
              <span className="mono" style={{ fontSize: 10 }}>
                Activity Index {c.metrics.turbulence_index}/100 ·{' '}
                {eff.label ? `${eff.source === 'editor' ? '★ Signed: ' : 'AI Stress-Test: '}${eff.label}` : '—'}
              </span>
            </div>
            {c.editorial_note && (c.editorial_note.headline || c.editorial_note.note_body) && (
              <div className="print-box">
                <div className="mono" style={{ fontSize: 8.5, fontWeight: 700 }}>
                  ★ EXECUTIVE EDITOR NOTE ({c.editorial_note.conviction.toUpperCase()})
                </div>
                {c.editorial_note.headline && <div><strong>{c.editorial_note.headline}</strong></div>}
                {c.editorial_note.note_body && <div>{c.editorial_note.note_body}</div>}
              </div>
            )}
            {c.analyst_debate && (
              <>
                <div className="print-debate-cols">
                  <div className="print-box">
                    <div className="mono" style={{ fontSize: 8.5, fontWeight: 700 }}>BULL ANALYST</div>
                    <p style={{ margin: '3px 0' }}><strong>{c.analyst_debate.bull_thesis}</strong></p>
                    <ul style={{ margin: 0, paddingLeft: 14 }}>
                      {c.analyst_debate.bull_points.map((pt, i) => <li key={i}>{pt}</li>)}
                    </ul>
                  </div>
                  <div className="print-box">
                    <div className="mono" style={{ fontSize: 8.5, fontWeight: 700 }}>BEAR ANALYST</div>
                    <p style={{ margin: '3px 0' }}><strong>{c.analyst_debate.bear_thesis}</strong></p>
                    <ul style={{ margin: 0, paddingLeft: 14 }}>
                      {c.analyst_debate.bear_points.map((pt, i) => <li key={i}>{pt}</li>)}
                    </ul>
                  </div>
                </div>
                <div className="print-box">
                  <div className="mono" style={{ fontSize: 8.5, fontWeight: 700 }}>FILING STRESS-TEST SYNTHESIS</div>
                  <p style={{ margin: '3px 0' }}>{c.analyst_debate.editor_verdict}</p>
                  <div><strong>90-Day Watch Metric:</strong> {c.analyst_debate.key_watch_metric}</div>
                </div>
              </>
            )}
          </article>
        );
      })}
    </section>
    </>
  );
};
