#!/usr/bin/env python3
"""
Org-Health Atlas — Stage 3 Printable HTML & PDF Executive Board Dossier Exporter

Generates a client-ready, broadsheet-grade Board Dossier (`board_dossier.html` + `board_dossier.pdf`)
from either the 25-company flagship Atlas or any isolated client pack (`--roster rosters/<pack>.json`).

Usage:
  python3 pipeline/export_board_dossier.py
  python3 pipeline/export_board_dossier.py --roster rosters/consumer_board_pack.json --from-flagship
"""

from __future__ import annotations

import argparse
import html
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))

from roster_config import resolve_roster, slice_roster_from_flagship

CHROME_CANDIDATES = [
    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
    Path("/usr/bin/google-chrome"),
    Path("/usr/bin/chromium"),
]


def esc(val: object) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def safe_url(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    u = raw.strip()
    if not u:
        return None
    parsed = urlparse(u)
    if parsed.scheme in ("https", "http") and parsed.netloc:
        return html.escape(u, quote=True)
    return None


def fmt_usd(val: float | int | None) -> str:
    if val is None:
        return "—"
    v = float(val)
    if abs(v) >= 1e9:
        return f"${v / 1e9:.2f}B"
    if abs(v) >= 1e6:
        return f"${v / 1e6:.1f}M"
    if abs(v) >= 1e3:
        return f"${v / 1e3:.0f}K"
    return f"${v:,.0f}"


def fmt_int(val: int | float | None) -> str:
    if val is None:
        return "—"
    return f"{int(round(float(val))):,}"


def fmt_pct(val: float | None, signed: bool = False) -> str:
    if val is None:
        return "—"
    sign = "+" if signed and val > 0 else ""
    return f"{sign}{val:.1f}%"


def tax_badge_class(tax: str | None) -> str:
    mapping = {
        "Structural Rot": "badge-rot",
        "Acute Strain": "badge-strain",
        "Managed Transition": "badge-trans",
        "Healthy Reset": "badge-healthy",
    }
    return mapping.get(tax or "", "badge-neutral")


def render_board_dossier_html(atlas: dict) -> str:
    """Render a self-contained, XSS-safe, print-calibrated HTML Board Dossier."""
    roster = atlas.get("roster") or {}
    title = roster.get("title") or "The Org-Health Atlas — Executive Board Dossier"
    subtitle = roster.get("subtitle") or "Primary-Source Corporate Turbulence & Culture Intelligence"
    client_label = roster.get("client_label") or "Executive Briefing"
    gen_date = str(atlas.get("generated_at") or "")[:10] or "Snapshot"
    summary = atlas.get("summary") or {}
    companies: list[dict] = atlas.get("companies") or []
    tax_counts = summary.get("taxonomy_counts") or {}

    # Top high-severity contradictions across the pack (max 10 on executive cover)
    all_contras: list[tuple[dict, dict]] = []
    for c in companies:
        for ct in c.get("contradictions") or []:
            all_contras.append((c, ct))
    all_contras.sort(
        key=lambda pair: (
            0 if pair[1].get("severity") == "high" else 1,
            -(pair[0].get("metrics") or {}).get("turbulence_index", 0),
        )
    )

    leaderboard_rows: list[str] = []
    for c in companies:
        m = c.get("metrics") or {}
        hc = c.get("human_capital_diff") or {}
        pg = c.get("proxy_governance") or {}
        note = c.get("editorial_note") or {}
        deb = c.get("analyst_debate") or {}
        eff_tax = note.get("taxonomy") or deb.get("suggested_taxonomy") or "—"
        is_editor = bool(note.get("taxonomy"))
        tax_prefix = "★ Editor: " if is_editor else "AI Draft: "
        hc_str = fmt_pct(hc.get("headcount_delta_pct"), signed=True) if hc.get("headcount_delta_pct") is not None else "—"
        pay_str = f"{int(pg['ceo_pay_ratio_latest']):,}:1" if pg.get("ceo_pay_ratio_latest") else "—"
        warn_str = fmt_int(m.get("warn_workers_36m")) if (m.get("warn_workers_36m") or 0) > 0 else "0"
        leaderboard_rows.append(
            f"""<tr>
              <td><strong>{esc(c.get('name'))}</strong> <span class="mono muted">{esc(c.get('ticker'))}</span></td>
              <td class="muted">{esc(c.get('sector'))}</td>
              <td class="mono num"><strong>{esc(m.get('turbulence_index', 0))}</strong></td>
              <td><span class="badge {tax_badge_class(eff_tax)}">{esc(tax_prefix + eff_tax)}</span></td>
              <td class="mono num">{esc(m.get('restructuring_36m', 0))}</td>
              <td class="mono num">{esc(m.get('departures_12m', 0))}</td>
              <td class="mono num">{esc(warn_str)}</td>
              <td class="mono num">{esc(hc_str)}</td>
              <td class="mono num">{esc(pay_str)}</td>
              <td class="mono num">{len(c.get('contradictions') or [])}</td>
            </tr>"""
        )

    top_contra_items: list[str] = []
    for c, ct in all_contras[:8]:
        sev = str(ct.get("severity") or "medium").upper()
        sev_cls = "sev-high" if sev == "HIGH" else "sev-med"
        top_contra_items.append(
            f"""<div class="contra-row">
              <div class="contra-head">
                <span class="mono"><strong>{esc(c.get('ticker'))}</strong> · {esc(c.get('name'))}</span>
                <span class="pill {sev_cls}">{esc(sev)} · {esc(ct.get('title'))}</span>
              </div>
              <div class="contra-grid">
                <div><span class="label">Signal A:</span> {esc(ct.get('claim_side'))}</div>
                <div><span class="label">Signal B:</span> {esc(ct.get('reality_side'))}</div>
              </div>
            </div>"""
        )

    company_pages: list[str] = []
    for idx, c in enumerate(companies, start=1):
        m = c.get("metrics") or {}
        hc = c.get("human_capital_diff") or {}
        pg = c.get("proxy_governance") or {}
        ats = c.get("ats_pulse") or {}
        f4 = c.get("form4_insider") or {}
        nlrb = c.get("nlrb_labor") or {}
        lca = c.get("dol_lca") or {}
        lp = c.get("leadership_page_snapshot") or {}
        deb = c.get("analyst_debate") or {}
        note = c.get("editorial_note") or {}
        contras = c.get("contradictions") or []

        eff_tax = note.get("taxonomy") or deb.get("suggested_taxonomy") or "Unclassified"
        is_editor = bool(note.get("taxonomy"))
        tax_label = f"★ Editor: {eff_tax}" if is_editor else f"AI Draft: {eff_tax}"

        # Top verified SEC/WARN primary sources for citations (max 5)
        verified_evs = [
            e
            for e in (c.get("events") or [])
            if e.get("skeptic_status") in ("verified_turbulence", "verified_transition")
        ][:5]
        source_lis: list[str] = []
        for ev in verified_evs:
            u = safe_url(ev.get("primary_source_url"))
            title_txt = f"{ev.get('occurred_at', '')} — {ev.get('title', '')}"
            if u:
                source_lis.append(f'<li><a href="{u}">{esc(title_txt)}</a></li>')
            else:
                source_lis.append(f"<li>{esc(title_txt)}</li>")
        if lca.get("latest_source_url"):
            u = safe_url(lca.get("latest_source_url"))
            if u:
                source_lis.append(
                    f'<li><a href="{u}">DOL OFLC LCA {esc(lca.get("latest_quarter"))}: {fmt_int(lca.get("latest_certified_lcas"))} certified H-1B filings</a></li>'
                )

        editor_note_html = ""
        if note and (note.get("headline") or note.get("note_body") or note.get("taxonomy")):
            editor_note_html = f"""
            <div class="editor-box">
              <div class="box-kicker">★ EXECUTIVE EDITOR NOTE · CONVICTION: {esc(str(note.get('conviction') or 'medium').upper())}</div>
              {f'<div class="editor-headline">{esc(note.get("headline"))}</div>' if note.get("headline") else ''}
              {f'<p class="editor-body">{esc(note.get("note_body"))}</p>' if note.get("note_body") else ''}
            </div>"""

        bull_pts = "".join(f"<li>{esc(p)}</li>" for p in (deb.get("bull_points") or []))
        bear_pts = "".join(f"<li>{esc(p)}</li>" for p in (deb.get("bear_points") or []))

        contra_block = ""
        if contras:
            c_rows = "".join(
                f"<li><strong>[{esc(str(ct.get('severity','')).upper())}] {esc(ct.get('title'))}:</strong> {esc(ct.get('claim_side'))} <em>vs.</em> {esc(ct.get('reality_side'))}</li>"
                for ct in contras[:4]
            )
            contra_block = f"""
            <div class="section-block">
              <div class="section-kicker">CROSS-SIGNAL CONTRADICTIONS ({len(contras)})</div>
              <ul class="tight-list">{c_rows}</ul>
            </div>"""

        # Stage 3 longitudinal cells (DOL LCA & /leadership snapshot)
        lca_summary = "No matched H-1B LCAs"
        if lca and (lca.get("latest_certified_lcas") or 0) > 0:
            shift_txt = (
                f"HQ ({lca.get('hq_state')}) {lca.get('hq_share_latest_pct'):.1f}% ({lca.get('hq_share_shift_pp'):+.1f} pp YoY)"
                if lca.get("hq_share_latest_pct") is not None and lca.get("hq_share_shift_pp") is not None
                else f"HQ ({lca.get('hq_state')})"
            )
            lca_summary = (
                f"{fmt_int(lca.get('latest_certified_lcas'))} certified ({esc(lca.get('latest_quarter'))}, "
                f"{fmt_pct(lca.get('lca_delta_pct'), signed=True)} YoY) · Med {fmt_usd(lca.get('median_wage_latest_usd'))} · {shift_txt}"
            )

        lp_summary = "Not snapshotted"
        if lp:
            if lp.get("status") == "live":
                chg = len(lp.get("added") or []) + len(lp.get("removed") or [])
                lp_summary = (
                    f"Live ({lp.get('executive_count', 0)} execs · {lp.get('snapshot_date')})"
                    + (f" · {chg} diff(s)" if not lp.get("baseline_locked") else " · T0 baseline locked")
                )
            else:
                lp_summary = f"{lp.get('status')} ({lp.get('snapshot_date')})"

        company_pages.append(
            f"""<section class="company-page">
              <header class="co-header">
                <div>
                  <div class="co-kicker">{esc(c.get('sector'))} · {esc(c.get('subsector'))} · {esc(c.get('hq_location'))} · Dossier {idx}/{len(companies)}</div>
                  <h2>{esc(c.get('name'))} <span class="mono ticker">({esc(c.get('ticker'))})</span></h2>
                </div>
                <div class="co-score-stack">
                  <div class="score-pill">Turbulence Index <strong>{esc(m.get('turbulence_index', 0))}</strong>/100</div>
                  <span class="badge {tax_badge_class(eff_tax)}">{esc(tax_label)}</span>
                </div>
              </header>

              <div class="kpi-strip">
                <div class="kpi"><div class="kpi-l">Item 2.05 (36m / 12m)</div><div class="kpi-v mono">{esc(m.get('restructuring_36m',0))} / {esc(m.get('restructuring_12m',0))}</div></div>
                <div class="kpi"><div class="kpi-l">Exec Exits (12m / 36m)</div><div class="kpi-v mono">{esc(m.get('departures_12m',0))} / {esc(m.get('departures_36m',0))}</div></div>
                <div class="kpi"><div class="kpi-l">6-State WARN (36m)</div><div class="kpi-v mono">{fmt_int(m.get('warn_workers_36m',0))} workers</div></div>
                <div class="kpi"><div class="kpi-l">10-K Headcount YoY</div><div class="kpi-v mono">{fmt_int(hc.get('latest_headcount'))} ({fmt_pct(hc.get('headcount_delta_pct'), signed=True)})</div></div>
                <div class="kpi"><div class="kpi-l">CEO Pay / Dissent</div><div class="kpi-v mono">{f"{int(pg['ceo_pay_ratio_latest']):,}:1" if pg.get('ceo_pay_ratio_latest') else '—'} · {fmt_pct(pg.get('say_on_pay_dissent_pct'))}</div></div>
                <div class="kpi"><div class="kpi-l">Officer Form 4 / NLRB</div><div class="kpi-v mono">{fmt_usd(f4.get('discretionary_sale_usd'))} · {esc(fmt_int(nlrb.get('open_cases_count', 0) if nlrb else 0))} open</div></div>
              </div>

              <div class="meta-strip">
                <span><strong>ATS Pulse:</strong> {f"{fmt_int(ats.get('total_open_roles'))} open roles ({fmt_pct(ats.get('ai_role_pct'))} AI)" if ats and ats.get('status')=='live' else 'Unavailable / private ATS'}</span>
                <span><strong>DOL H-1B/LCA:</strong> {esc(lca_summary)}</span>
                <span><strong>/leadership Page:</strong> {esc(lp_summary)}</span>
              </div>

              {editor_note_html}

              <div class="debate-grid">
                <div class="debate-col bull-col">
                  <div class="col-kicker bull-kicker">BULL ANALYST · DISCIPLINE &amp; RENEWAL</div>
                  <p class="thesis">{esc(deb.get('bull_thesis') or 'No cached debate available.')}</p>
                  <ul class="tight-list">{bull_pts}</ul>
                </div>
                <div class="debate-col bear-col">
                  <div class="col-kicker bear-kicker">BEAR ANALYST · ORG-HEALTH SKEPTIC</div>
                  <p class="thesis">{esc(deb.get('bear_thesis') or 'No cached debate available.')}</p>
                  <ul class="tight-list">{bear_pts}</ul>
                </div>
              </div>

              <div class="verdict-box">
                <div class="box-kicker">CHIEF EX EDITOR SYNTHESIS ({esc(str(deb.get('confidence') or 'medium').upper())} CONFIDENCE · HASH {esc(deb.get('input_hash') or '—')})</div>
                <p>{esc(deb.get('editor_verdict') or c.get('executive_read') or '')}</p>
                {f'<div class="watch-line"><strong>90-Day Watch Metric:</strong> {esc(deb.get("key_watch_metric"))}</div>' if deb.get('key_watch_metric') else ''}
              </div>

              {contra_block}

              <div class="sources-block">
                <div class="section-kicker">PRIMARY-SOURCE CITATIONS</div>
                <ul class="source-list">{''.join(source_lis) if source_lis else '<li>No high-severity verified 8-K/WARN events in 36m window.</li>'}</ul>
              </div>
            </section>"""
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>{esc(title)} ({esc(gen_date)})</title>
  <style>
    @page {{
      size: letter;
      margin: 0.5in 0.55in;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", sans-serif;
      color: #1c1917;
      background: #faf8f5;
      margin: 0;
      padding: 24px;
      font-size: 11px;
      line-height: 1.42;
    }}
    @media print {{
      body {{ background: #ffffff; padding: 0; }}
    }}
    h1, h2, h3 {{
      font-family: Georgia, "Times New Roman", serif;
      margin: 0;
      font-weight: 700;
      color: #141210;
    }}
    .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 10px; }}
    .muted {{ color: #645e56; }}
    .num {{ text-align: right; font-variant-numeric: tabular-nums; }}
    .cover-page {{
      max-width: 820px;
      margin: 0 auto 24px auto;
      background: #ffffff;
      border: 1px solid #d9d2c7;
      padding: 28px 32px;
    }}
    @media print {{
      .cover-page {{ border: none; padding: 0; max-width: none; margin: 0; }}
    }}
    .masthead {{
      border-top: 3px solid #141210;
      border-bottom: 1px solid #141210;
      padding: 12px 0;
      margin-bottom: 16px;
      display: flex;
      justify-content: space-between;
      align-items: flex-end;
      gap: 16px;
    }}
    .masthead-kicker {{
      font-size: 9px;
      letter-spacing: 0.14em;
      text-transform: uppercase;
      color: #8f2d1f;
      font-weight: 700;
      margin-bottom: 4px;
    }}
    .masthead h1 {{ font-size: 24px; letter-spacing: -0.02em; }}
    .masthead-sub {{ font-size: 11.5px; color: #524c44; margin-top: 3px; }}
    .masthead-meta {{ text-align: right; font-size: 10px; color: #524c44; }}
    .summary-grid {{
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 8px;
      margin-bottom: 16px;
    }}
    .stat-card {{
      border: 1px solid #dfd8cc;
      background: #fbf9f6;
      padding: 8px 10px;
    }}
    .stat-label {{ font-size: 9px; text-transform: uppercase; letter-spacing: 0.08em; color: #645e56; }}
    .stat-val {{ font-family: Georgia, serif; font-size: 18px; font-weight: 700; margin-top: 2px; }}
    table {{ width: 100%; border-collapse: collapse; margin-bottom: 16px; font-size: 10px; }}
    th {{
      text-align: left;
      font-size: 8.5px;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: #524c44;
      border-bottom: 1.5px solid #141210;
      padding: 5px 6px;
    }}
    td {{ border-bottom: 1px solid #e6dfd5; padding: 5px 6px; vertical-align: middle; }}
    .badge {{
      display: inline-block;
      font-size: 8.5px;
      font-weight: 700;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      padding: 2px 6px;
      border: 1px solid #d5cdc0;
      white-space: nowrap;
    }}
    .badge-rot {{ background: #fce8e6; color: #8c1d18; border-color: #e4b5b0; }}
    .badge-strain {{ background: #fdf0ec; color: #9c2b1d; border-color: #e9c1b8; }}
    .badge-trans {{ background: #fdf6e7; color: #8a5a12; border-color: #e6cfa0; }}
    .badge-healthy {{ background: #ebf5ef; color: #1c5c3a; border-color: #b4d8c2; }}
    .badge-neutral {{ background: #f3f0ea; color: #524c44; }}
    .section-kicker {{
      font-size: 9px;
      font-weight: 700;
      letter-spacing: 0.12em;
      text-transform: uppercase;
      color: #524c44;
      border-bottom: 1px solid #d9d2c7;
      padding-bottom: 3px;
      margin: 12px 0 6px 0;
    }}
    .contra-row {{
      border-left: 2.5px solid #9c2b1d;
      padding: 4px 8px;
      margin-bottom: 6px;
      background: #fbf9f6;
    }}
    .contra-head {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 2px; }}
    .pill {{ font-size: 8.5px; font-weight: 700; padding: 1px 6px; text-transform: uppercase; letter-spacing: 0.05em; }}
    .sev-high {{ background: #fce8e6; color: #8c1d18; }}
    .sev-med {{ background: #fdf6e7; color: #8a5a12; }}
    .contra-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; font-size: 10px; }}
    .label {{ font-weight: 700; color: #524c44; }}
    .company-page {{
      max-width: 820px;
      margin: 0 auto 24px auto;
      background: #ffffff;
      border: 1px solid #d9d2c7;
      padding: 24px 28px;
      page-break-before: always;
      break-before: page;
    }}
    @media print {{
      .company-page {{ border: none; padding: 0; max-width: none; margin: 0; }}
    }}
    .co-header {{
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      border-top: 2.5px solid #141210;
      border-bottom: 1px solid #d9d2c7;
      padding: 10px 0 8px 0;
      margin-bottom: 10px;
    }}
    .co-kicker {{ font-size: 9px; text-transform: uppercase; letter-spacing: 0.1em; color: #645e56; margin-bottom: 2px; }}
    .co-header h2 {{ font-size: 19px; }}
    .ticker {{ font-size: 13px; color: #645e56; font-weight: 500; }}
    .co-score-stack {{ text-align: right; display: flex; flex-direction: column; align-items: flex-end; gap: 4px; }}
    .score-pill {{ font-size: 10.5px; background: #141210; color: #ffffff; padding: 3px 8px; }}
    .kpi-strip {{
      display: grid;
      grid-template-columns: repeat(6, 1fr);
      gap: 6px;
      margin-bottom: 8px;
    }}
    .kpi {{ border: 1px solid #e6dfd5; background: #fbf9f6; padding: 5px 6px; }}
    .kpi-l {{ font-size: 8px; text-transform: uppercase; letter-spacing: 0.06em; color: #645e56; }}
    .kpi-v {{ font-size: 10px; font-weight: 700; margin-top: 2px; }}
    .meta-strip {{
      display: flex;
      flex-wrap: wrap;
      gap: 12px;
      font-size: 9.5px;
      color: #443f38;
      background: #f5f1ea;
      padding: 5px 8px;
      margin-bottom: 10px;
      border: 1px solid #e6dfd5;
    }}
    .editor-box {{
      border: 1.5px solid #8a5a12;
      background: #fffaf0;
      padding: 8px 10px;
      margin-bottom: 10px;
    }}
    .editor-headline {{ font-family: Georgia, serif; font-size: 12.5px; font-weight: 700; margin-top: 2px; }}
    .editor-body {{ margin: 4px 0 0 0; font-size: 10.5px; }}
    .debate-grid {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
      margin-bottom: 10px;
    }}
    .debate-col {{
      border: 1px solid #ded7cb;
      padding: 8px 10px;
      background: #ffffff;
    }}
    .bull-col {{ border-top: 2.5px solid #1c5c3a; }}
    .bear-col {{ border-top: 2.5px solid #9c2b1d; }}
    .col-kicker {{ font-size: 8.5px; font-weight: 700; letter-spacing: 0.1em; text-transform: uppercase; margin-bottom: 4px; }}
    .bull-kicker {{ color: #1c5c3a; }}
    .bear-kicker {{ color: #9c2b1d; }}
    .thesis {{ font-family: Georgia, serif; font-size: 11px; font-weight: 600; margin: 0 0 6px 0; }}
    .tight-list {{ margin: 0; padding-left: 15px; font-size: 10px; }}
    .tight-list li {{ margin-bottom: 3px; }}
    .verdict-box {{
      border: 1px solid #d9d2c7;
      background: #faf8f4;
      padding: 8px 10px;
      margin-bottom: 8px;
    }}
    .verdict-box p {{ margin: 4px 0 6px 0; font-size: 10.5px; }}
    .box-kicker {{ font-size: 8.5px; font-weight: 700; letter-spacing: 0.1em; text-transform: uppercase; color: #524c44; }}
    .watch-line {{ font-size: 10px; border-top: 1px dashed #d5cdc0; padding-top: 5px; }}
    .sources-block {{ margin-top: 8px; }}
    .source-list {{ margin: 0; padding-left: 15px; font-size: 9.5px; color: #443f38; }}
    .source-list a {{ color: #2b4c7e; text-decoration: none; }}
    .footer-note {{
      margin-top: 16px;
      border-top: 1px solid #d9d2c7;
      padding-top: 8px;
      font-size: 9px;
      color: #645e56;
      display: flex;
      justify-content: space-between;
    }}
  </style>
</head>
<body>
  <section class="cover-page">
    <div class="masthead">
      <div>
        <div class="masthead-kicker">{esc(client_label)} · Board Intelligence Dossier</div>
        <h1>{esc(title)}</h1>
        <div class="masthead-sub">{esc(subtitle)}</div>
      </div>
      <div class="masthead-meta">
        <div><strong>Snapshot:</strong> {esc(gen_date)}</div>
        <div><strong>Window:</strong> Rolling {esc(atlas.get('window_months', 36))} Months</div>
        <div><strong>Coverage:</strong> {len(companies)} Companies</div>
      </div>
    </div>

    <div class="summary-grid">
      <div class="stat-card">
        <div class="stat-label">Verified Signals</div>
        <div class="stat-val">{fmt_int(summary.get('verified_signals', 0))}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">6-State WARN Workers</div>
        <div class="stat-val">{fmt_int(summary.get('warn_workers_affected', 0))}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">Cross-Signal Contradictions</div>
        <div class="stat-val">{fmt_int(summary.get('contradictions_detected', 0))} <span class="mono muted">({fmt_int(summary.get('high_contradictions_detected', 0))} high)</span></div>
      </div>
      <div class="stat-card">
        <div class="stat-label">EX Taxonomy Split</div>
        <div class="stat-val" style="font-size:12px;line-height:1.45;">
          Rot {esc(fmt_int(tax_counts.get('Structural Rot',0)))} · Strain {esc(fmt_int(tax_counts.get('Acute Strain',0)))}<br/>
          Trans {esc(fmt_int(tax_counts.get('Managed Transition',0)))} · Healthy {esc(fmt_int(tax_counts.get('Healthy Reset',0)))}
        </div>
      </div>
    </div>

    <div class="section-kicker">EXECUTIVE LEADERBOARD &amp; EX TAXONOMY (SORTED BY TURBULENCE INDEX)</div>
    <table>
      <thead>
        <tr>
          <th>Company</th>
          <th>Sector</th>
          <th class="num">Index</th>
          <th>EX Classification</th>
          <th class="num">2.05</th>
          <th class="num">Exits 12m</th>
          <th class="num">WARN</th>
          <th class="num">HC YoY</th>
          <th class="num">Pay Ratio</th>
          <th class="num">Flags</th>
        </tr>
      </thead>
      <tbody>
        {''.join(leaderboard_rows)}
      </tbody>
    </table>

    <div class="section-kicker">TOP CROSS-SIGNAL CONTRADICTIONS</div>
    {''.join(top_contra_items) if top_contra_items else '<p class="muted">No cross-signal contradictions detected for this pack.</p>'}

    <div class="footer-note">
      <span>Methodology: Primary public filings (SEC EDGAR 8-K/10-K/DEF 14A/Form 4, 6-State WARN, Public ATS, NLRB, DOL OFLC LCA, Corporate Leadership Pages). Zero anonymous sentiment.</span>
      <span>★ Editor = Human EX Override · AI Draft = Cached Grounded Synthesis</span>
    </div>
  </section>

  {''.join(company_pages)}
</body>
</html>
"""


def find_chrome_binary() -> Path | None:
    for cand in CHROME_CANDIDATES:
        if cand.exists() and os.access(cand, os.X_OK):
            return cand
    return None


def export_board_dossier(
    atlas_path: Path,
    out_dir: Path,
    render_pdf: bool = True,
) -> dict:
    atlas = json.loads(atlas_path.read_text(encoding="utf-8"))
    out_dir.mkdir(parents=True, exist_ok=True)
    html_text = render_board_dossier_html(atlas)
    html_path = out_dir / "board_dossier.html"
    # Keep .html suffix on temp file so headless Chrome renders text/html (not text/plain!)
    tmp_html = out_dir / f".board_dossier.{os.getpid()}.tmp.html"
    tmp_html.write_text(html_text, encoding="utf-8")

    pdf_path: Path | None = None
    pdf_bytes = 0
    tmp_pdf: Path | None = None
    try:
        if render_pdf:
            chrome = find_chrome_binary()
            if chrome is None:
                raise RuntimeError("Headless Chrome/Chromium binary not found for PDF rendering")
            target_pdf = out_dir / "board_dossier.pdf"
            tmp_pdf = out_dir / f".board_dossier.{os.getpid()}.pdf.tmp"
            if tmp_pdf.exists():
                tmp_pdf.unlink()
            # Render Chrome PDF from the PID-scoped temp HTML BEFORE publishing final HTML + PDF together!
            cmd = [
                str(chrome),
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--no-pdf-header-footer",
                f"--print-to-pdf={tmp_pdf}",
                tmp_html.resolve().as_uri(),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
            if res.returncode != 0 or not tmp_pdf.exists():
                raise RuntimeError(f"Chrome PDF export failed (code {res.returncode}): {res.stderr[:250]}")
            pdf_raw = tmp_pdf.read_bytes()
            if not pdf_raw.startswith(b"%PDF-") or b"%%EOF" not in pdf_raw[-1024:] or len(pdf_raw) < 2000:
                raise RuntimeError("Generated PDF failed structural header/EOF/size verification")
            # Publish PDF FIRST so a PDF rename error NEVER leaves new HTML beside a stale PDF!
            os.replace(tmp_pdf, target_pdf)
            os.replace(tmp_html, html_path)
            pdf_path = target_pdf
            pdf_bytes = target_pdf.stat().st_size
        else:
            os.replace(tmp_html, html_path)
    finally:
        tmp_html.unlink(missing_ok=True)
        if tmp_pdf is not None:
            tmp_pdf.unlink(missing_ok=True)

    return {
        "html_path": str(html_path),
        "pdf_path": str(pdf_path) if pdf_path else None,
        "pdf_bytes": pdf_bytes,
        "companies": len(atlas.get("companies") or []),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Export a printable HTML + PDF Board Dossier.")
    parser.add_argument("--roster", default=None, help="Optional client roster JSON path (defaults to flagship)")
    parser.add_argument("--from-flagship", action="store_true", help="Slice isolated client roster directly from flagship SQLite DB")
    parser.add_argument("--atlas", default=None, help="Explicit atlas.json path (overrides --roster atlas path)")
    parser.add_argument("--out-dir", default=None, help="Output directory for board_dossier.html & .pdf")
    parser.add_argument("--no-pdf", action="store_true", help="Write HTML only without invoking headless Chrome PDF")
    args = parser.parse_args()

    ctx = resolve_roster(args.roster)
    if not ctx.is_flagship and args.from_flagship:
        info = slice_roster_from_flagship(ctx)
        print(f"✓ Sliced isolated client pack '{ctx.slug}' ({info['companies']} companies) -> {info['atlas_json_path']}")

    atlas_path = Path(args.atlas).expanduser().resolve() if args.atlas else ctx.atlas_json_path
    if not atlas_path.exists():
        raise FileNotFoundError(
            f"Atlas JSON not found at {atlas_path}. Run with --from-flagship or run pipeline first."
        )
    out_dir = Path(args.out_dir).expanduser().resolve() if args.out_dir else ctx.exports_dir
    result = export_board_dossier(atlas_path, out_dir, render_pdf=not args.no_pdf)
    print(f"✓ Exported Board Dossier HTML ({result['companies']} companies): {result['html_path']}")
    if result["pdf_path"]:
        print(f"✓ Rendered Board Dossier PDF ({result['pdf_bytes']:,} bytes): {result['pdf_path']}")


if __name__ == "__main__":
    main()
