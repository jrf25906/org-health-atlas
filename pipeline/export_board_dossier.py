#!/usr/bin/env python3
"""
Org-Health Atlas — Stage 3B Boardroom-Ready HTML & PDF Executive Diligence Brief Exporter

Generates a crisp, client-ready Executive Diligence Brief (`board_dossier.html` + `board_dossier.pdf`):
  - Page 1: Management-Meeting Agenda (Executive Verdict, 3 Material Findings with Credible
    Alternative Explanations, 5 Questions for Management/Board Chair + Internal Records to Request,
    and Peer Benchmark Snapshot — zero internal engineering jargon or debug hashes!)
  - Pages 2..N: 1-Page Company Briefs with primary-source Divergences cleanly separated from
    Operating Context, extreme-ratio proxy footnotes, and verified SEC/WARN/DOL citations.

Usage:
  python3 pipeline/export_board_dossier.py
  python3 pipeline/export_board_dossier.py --roster rosters/examples/consumer_board_pack.example.json --from-flagship
  python3 pipeline/export_board_dossier.py --roster rosters/my_client.json --from-flagship --signed-by "James Farmer"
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

DIVERGENCE_CODES = {"silent_shrink", "quiet_bench_drain", "insider_divergence", "shareholder_pay_revolt"}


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


def _pay_ratio_display(ratio: int | float | None) -> tuple[str, bool]:
    if not ratio:
        return "—", False
    r = int(round(float(ratio)))
    if r >= 10_000:
        return f"{r:,}:1*", True
    return f"{r:,}:1", False


def _disclosure_status_label(m: dict) -> tuple[str, str]:
    """Neutral, boardroom-safe filing-activity classification (avoids legal risk of unverified AI health labels)."""
    idx = int(m.get("turbulence_index") or 0)
    if idx >= 68:
        return "Elevated Filing Activity", "badge-strain"
    if idx >= 40:
        return "Active Transition", "badge-trans"
    return "Routine Disclosure", "badge-healthy"


def _human_readable_lp_status(lp: dict | None) -> str:
    if not lp:
        return "Not monitored"
    st = lp.get("status")
    if st == "live":
        chg = len(lp.get("added") or []) + len(lp.get("removed") or [])
        suffix = "baseline locked" if lp.get("baseline_locked") else f"{chg} week-over-week change(s)"
        return f"{lp.get('executive_count', 0)} executives tracked ({suffix})"
    return "Not machine-readable via public HTML (monitored via SEC 8-K & 10-K officer rosters)"


def render_board_dossier_html(
    atlas: dict,
    brief_agenda: dict | None = None,
    signed_by: str | None = None,
) -> str:
    """Render a boardroom-ready, XSS-safe, print-calibrated HTML Executive Diligence Brief."""
    roster = atlas.get("roster") or {}
    title = roster.get("title") or "The Org-Health Atlas — Executive Diligence Brief"
    subtitle = roster.get("subtitle") or "Filing-Driven Leadership, Governance & Workforce Assessment"
    client_label = roster.get("client_label") or "Executive Diligence Brief"
    gen_date = str(atlas.get("generated_at") or "")[:10] or "Snapshot"
    summary = atlas.get("summary") or {}
    companies: list[dict] = atlas.get("companies") or []
    any_extreme_pay = False

    if signed_by:
        reviewer_banner = f"Signed Executive Brief — {signed_by}"
    elif brief_agenda and brief_agenda.get("reviewer_status"):
        reviewer_banner = str(brief_agenda["reviewer_status"])
    else:
        reviewer_banner = "Research Synthesis — Pending Partner Sign-Off"

    leaderboard_rows: list[str] = []
    for c in companies:
        m = c.get("metrics") or {}
        hc = c.get("human_capital_diff") or {}
        pg = c.get("proxy_governance") or {}
        note = c.get("editorial_note") or {}
        status_txt, status_cls = _disclosure_status_label(m)
        if note.get("taxonomy"):
            status_txt = f"★ {note['taxonomy']}"
        hc_str = fmt_pct(hc.get("headcount_delta_pct"), signed=True) if hc.get("headcount_delta_pct") is not None else "—"
        pay_str, is_ext = _pay_ratio_display(pg.get("ceo_pay_ratio_latest"))
        if is_ext:
            any_extreme_pay = True
        warn_str = fmt_int(m.get("warn_workers_36m")) if (m.get("warn_workers_36m") or 0) > 0 else "0"
        div_cnt = sum(
            1 for x in (c.get("contradictions") or [])
            if (x.get("signal_class") or ("divergence" if x.get("code") in DIVERGENCE_CODES else "context")) == "divergence"
        )
        leaderboard_rows.append(
            f"""<tr>
              <td><strong>{esc(c.get('name'))}</strong> <span class="mono muted">{esc(c.get('ticker'))}</span></td>
              <td><span class="badge {status_cls}">{esc(status_txt)}</span></td>
              <td class="mono num">{esc(m.get('restructuring_36m', 0))} ({esc(m.get('restructuring_12m', 0))})</td>
              <td class="mono num">{esc(m.get('departures_12m', 0))} / {esc(m.get('departures_36m', 0))}</td>
              <td class="mono num">{esc(warn_str)}</td>
              <td class="mono num">{esc(hc_str)}</td>
              <td class="mono num">{esc(pay_str)}</td>
              <td class="mono num">{esc(fmt_int(div_cnt))}</td>
            </tr>"""
        )

    # Build Page 1: Management-Meeting Agenda (when provided) OR clean Executive Summary Cover
    if brief_agenda:
        findings_html = "".join(
            f"""<div class="finding-card">
              <div class="finding-title">{idx}. {esc(f.get('title'))}</div>
              <div class="finding-ev"><strong>Primary Record:</strong> {esc(f.get('evidence'))}</div>
              <div class="finding-alt"><strong>Credible Alternative Reading:</strong> {esc(f.get('alternative_reading'))}</div>
            </div>"""
            for idx, f in enumerate(brief_agenda.get("material_findings") or [], start=1)
        )
        questions_rows = "".join(
            f"""<tr>
              <td style="width:18%;"><strong>{esc(q.get('topic'))}</strong></td>
              <td style="width:49%;">{esc(q.get('question'))}</td>
              <td style="width:33%;" class="muted">{esc(q.get('record_to_request'))}</td>
            </tr>"""
            for q in (brief_agenda.get("management_questions") or [])
        )
        cover_body_html = f"""
        <div class="verdict-hero">
          <div class="box-kicker">{esc(reviewer_banner.upper())}</div>
          <p class="verdict-lead">{esc(brief_agenda.get('executive_verdict'))}</p>
        </div>

        <div class="section-kicker">THREE MATERIAL FINDINGS &amp; CREDIBLE ALTERNATIVE READINGS</div>
        {findings_html}

        <div class="section-kicker">MANAGEMENT &amp; BOARD CHAIR MEETING AGENDA (QUESTIONS + RECORDS TO REQUEST)</div>
        <table class="agenda-table">
          <thead>
            <tr>
              <th>Diligence Topic</th>
              <th>Question for CEO / CFO / Chair</th>
              <th>Internal Record to Request</th>
            </tr>
          </thead>
          <tbody>{questions_rows}</tbody>
        </table>

        <div class="section-kicker">PEER BENCHMARK SNAPSHOT (36-MONTH PRIMARY FILING RECORD)</div>
        <table>
          <thead>
            <tr>
              <th>Company</th>
              <th>Filing Profile</th>
              <th class="num">2.05 (12m)</th>
              <th class="num">Exits 12m/36m</th>
              <th class="num">WARN</th>
              <th class="num">HC YoY</th>
              <th class="num">Pay Ratio</th>
              <th class="num">Divergences</th>
            </tr>
          </thead>
          <tbody>{''.join(leaderboard_rows)}</tbody>
        </table>
        """
    else:
        # Flagship executive cover (demoting 4-tier health labels & debug jargon)
        all_divs: list[tuple[dict, dict]] = []
        for c in companies:
            for ct in c.get("contradictions") or []:
                scls = ct.get("signal_class") or ("divergence" if ct.get("code") in DIVERGENCE_CODES else "context")
                if scls == "divergence":
                    all_divs.append((c, ct))
        all_divs.sort(
            key=lambda pair: (
                0 if pair[1].get("severity") == "high" else 1,
                -(pair[0].get("metrics") or {}).get("turbulence_index", 0),
            )
        )
        top_div_items = "".join(
            f"""<div class="contra-row">
              <div class="contra-head">
                <span class="mono"><strong>{esc(c.get('ticker'))}</strong> · {esc(c.get('name'))}</span>
                <span class="pill {'sev-high' if str(ct.get('severity')).upper()=='HIGH' else 'sev-med'}">{esc(ct.get('title'))}</span>
              </div>
              <div class="contra-grid">
                <div><span class="label">Filing Record A:</span> {esc(ct.get('claim_side'))}</div>
                <div><span class="label">Filing Record B:</span> {esc(ct.get('reality_side'))}</div>
              </div>
            </div>"""
            for c, ct in all_divs[:6]
        )
        cover_body_html = f"""
        <div class="summary-grid">
          <div class="stat-card">
            <div class="stat-label">Tracked Companies</div>
            <div class="stat-val">{esc(fmt_int(len(companies)))}</div>
          </div>
          <div class="stat-card">
            <div class="stat-label">Verified Filing Events</div>
            <div class="stat-val">{esc(fmt_int(summary.get('verified_signals', 0)))}</div>
          </div>
          <div class="stat-card">
            <div class="stat-label">6-State WARN Workers</div>
            <div class="stat-val">{esc(fmt_int(summary.get('warn_workers_affected', 0)))}</div>
          </div>
          <div class="stat-card">
            <div class="stat-label">Primary Divergences</div>
            <div class="stat-val">{esc(fmt_int(len(all_divs)))}</div>
          </div>
        </div>

        <div class="section-kicker">PEER BENCHMARK SNAPSHOT</div>
        <table>
          <thead>
            <tr>
              <th>Company</th>
              <th>Filing Profile</th>
              <th class="num">2.05 (12m)</th>
              <th class="num">Exits 12m/36m</th>
              <th class="num">WARN</th>
              <th class="num">HC YoY</th>
              <th class="num">Pay Ratio</th>
              <th class="num">Divergences</th>
            </tr>
          </thead>
          <tbody>{''.join(leaderboard_rows)}</tbody>
        </table>

        <div class="section-kicker">TOP PRIMARY-SOURCE DIVERGENCES</div>
        {top_div_items or '<p class="muted">No primary-source divergences flagged in this snapshot.</p>'}
        """

    pay_footnote = (
        '<div class="pay-footnote">* Extreme CEO pay ratios (≥10,000:1, e.g. Tesla 2,522,203:1) reflect SEC proxy Summary Compensation Table multi-year equity grant valuations rather than annual cash salary.</div>'
        if any_extreme_pay
        else ""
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
        all_flags = c.get("contradictions") or []
        divergences = [
            x for x in all_flags
            if (x.get("signal_class") or ("divergence" if x.get("code") in DIVERGENCE_CODES else "context")) == "divergence"
        ]
        contexts = [
            x for x in all_flags
            if (x.get("signal_class") or ("divergence" if x.get("code") in DIVERGENCE_CODES else "context")) != "divergence"
        ]

        status_txt, status_cls = _disclosure_status_label(m)
        if note.get("taxonomy"):
            status_txt = f"★ {note['taxonomy']}"
        pay_str, is_ext = _pay_ratio_display(pg.get("ceo_pay_ratio_latest"))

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
        if lca.get("latest_source_url") and (lca.get("latest_certified_lcas") or 0) > 0:
            u = safe_url(lca.get("latest_source_url"))
            if u:
                source_lis.append(
                    f'<li><a href="{u}">DOL OFLC {esc(lca.get("latest_quarter"))} (decision dates {esc(lca.get("latest_date_range"))}): {fmt_int(lca.get("latest_certified_lcas"))} certified H-1B LCAs</a></li>'
                )

        editor_note_html = ""
        if note and (note.get("headline") or note.get("note_body") or note.get("taxonomy")):
            editor_note_html = f"""
            <div class="editor-box">
              <div class="box-kicker">★ SIGNED EXECUTIVE NOTE · CONVICTION: {esc(str(note.get('conviction') or 'medium').upper())}</div>
              {f'<div class="editor-headline">{esc(note.get("headline"))}</div>' if note.get("headline") else ''}
              {f'<p class="editor-body">{esc(note.get("note_body"))}</p>' if note.get("note_body") else ''}
            </div>"""

        bull_pts = "".join(f"<li>{esc(p)}</li>" for p in (deb.get("bull_points") or []))
        bear_pts = "".join(f"<li>{esc(p)}</li>" for p in (deb.get("bear_points") or []))

        div_block = ""
        if divergences:
            d_rows = "".join(
                f"<li><strong>{esc(ct.get('title'))}:</strong> {esc(ct.get('claim_side'))} <em>vs.</em> {esc(ct.get('reality_side'))}</li>"
                for ct in divergences[:3]
            )
            div_block = f"""
            <div class="section-block">
              <div class="section-kicker">PRIMARY-SOURCE DIVERGENCES ({len(divergences)})</div>
              <ul class="tight-list">{d_rows}</ul>
            </div>"""

        ctx_block = ""
        if contexts:
            c_rows = "".join(
                f"<li><strong>{esc(ct.get('title'))}:</strong> {esc(ct.get('reality_side'))}</li>"
                for ct in contexts[:2]
            )
            ctx_block = f"""
            <div class="section-block">
              <div class="section-kicker">OPERATING &amp; GOVERNANCE CONTEXT</div>
              <ul class="tight-list muted">{c_rows}</ul>
            </div>"""

        lca_summary = "No matched certified H-1B LCAs"
        if lca and (lca.get("latest_certified_lcas") or 0) > 0:
            shift_txt = (
                f"Primary worksite in HQ state ({lca.get('hq_state')}): {lca.get('hq_share_latest_pct'):.1f}% ({lca.get('hq_share_shift_pp'):+.1f} pp YoY)"
                if lca.get("hq_share_latest_pct") is not None and lca.get("hq_share_shift_pp") is not None
                else f"HQ ({lca.get('hq_state')})"
            )
            lca_summary = (
                f"{fmt_int(lca.get('latest_certified_lcas'))} certified ({esc(lca.get('latest_quarter'))} decision dates, "
                f"{fmt_pct(lca.get('lca_delta_pct'), signed=True)} YoY) · Med {fmt_usd(lca.get('median_wage_latest_usd'))} · {shift_txt}"
            )

        company_pages.append(
            f"""<section class="company-page">
              <header class="co-header">
                <div>
                  <div class="co-kicker">{esc(c.get('sector'))} · {esc(c.get('subsector'))} · {esc(c.get('hq_location'))} · Profile {idx}/{len(companies)}</div>
                  <h2>{esc(c.get('name'))} <span class="mono ticker">({esc(c.get('ticker'))})</span></h2>
                </div>
                <div class="co-score-stack">
                  <span class="badge {status_cls}">{esc(status_txt)}</span>
                  <div class="muted mono" style="font-size:9px;">Filing Activity Index: {esc(m.get('turbulence_index', 0))}/100</div>
                </div>
              </header>

              <div class="kpi-strip">
                <div class="kpi"><div class="kpi-l">Item 2.05 (36m / 12m)</div><div class="kpi-v mono">{esc(m.get('restructuring_36m',0))} / {esc(m.get('restructuring_12m',0))}</div></div>
                <div class="kpi"><div class="kpi-l">Exec Exits (12m / 36m)</div><div class="kpi-v mono">{esc(m.get('departures_12m',0))} / {esc(m.get('departures_36m',0))}</div></div>
                <div class="kpi"><div class="kpi-l">6-State WARN (36m)</div><div class="kpi-v mono">{fmt_int(m.get('warn_workers_36m',0))} workers</div></div>
                <div class="kpi"><div class="kpi-l">10-K Headcount YoY</div><div class="kpi-v mono">{fmt_int(hc.get('latest_headcount'))} ({fmt_pct(hc.get('headcount_delta_pct'), signed=True)})</div></div>
                <div class="kpi"><div class="kpi-l">CEO Pay / Dissent</div><div class="kpi-v mono">{esc(pay_str)} · {fmt_pct(pg.get('say_on_pay_dissent_pct'))}</div></div>
                <div class="kpi"><div class="kpi-l">Officer Form 4 / NLRB</div><div class="kpi-v mono">{fmt_usd(f4.get('discretionary_sale_usd'))} · {esc(fmt_int(nlrb.get('open_cases_count', 0) if nlrb else 0))} open</div></div>
              </div>

              {editor_note_html}

              <div class="debate-grid">
                <div class="debate-col bull-col">
                  <div class="col-kicker bull-kicker">CONSTRUCTIVE READING (INNOCENT / TURNAROUND CASE)</div>
                  <p class="thesis">{esc(deb.get('bull_thesis') or 'No cached synthesis available.')}</p>
                  <ul class="tight-list">{bull_pts}</ul>
                </div>
                <div class="debate-col bear-col">
                  <div class="col-kicker bear-kicker">SKEPTICAL READING (EXECUTION &amp; GOVERNANCE RISK)</div>
                  <p class="thesis">{esc(deb.get('bear_thesis') or 'No cached synthesis available.')}</p>
                  <ul class="tight-list">{bear_pts}</ul>
                </div>
              </div>

              <div class="verdict-box">
                <div class="box-kicker">BALANCED RESEARCH SYNTHESIS &amp; 90-DAY WATCHPOINT</div>
                <p>{esc(deb.get('editor_verdict') or c.get('executive_read') or '')}</p>
                {f'<div class="watch-line"><strong>90-Day Diligence Watchpoint:</strong> {esc(deb.get("key_watch_metric"))}</div>' if deb.get('key_watch_metric') else ''}
              </div>

              {div_block}
              {ctx_block}

              <div class="meta-strip">
                <span><strong>Career Board:</strong> {f"{fmt_int(ats.get('total_open_roles'))} public roles ({fmt_pct(ats.get('ai_role_pct'))} AI)" if ats and ats.get('status')=='live' else 'Not publicly indexed via open ATS API'}</span>
                <span><strong>DOL H-1B Context:</strong> {esc(lca_summary)}</span>
                <span><strong>Leadership Roster Monitor:</strong> {esc(_human_readable_lp_status(lp))}</span>
              </div>

              <div class="sources-block">
                <div class="section-kicker">PRIMARY-SOURCE CITATIONS</div>
                <ul class="source-list">{''.join(source_lis) if source_lis else '<li>No high-severity verified 8-K/WARN filings in the active 36-month window.</li>'}</ul>
                {f'<div class="pay-footnote">* Proxy pay ratio reflects SEC Summary Compensation Table multi-year equity grant valuation.</div>' if is_ext else ''}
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
      margin: 0.34in 0.42in;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", sans-serif;
      color: #1c1917;
      background: #faf8f5;
      margin: 0;
      padding: 20px;
      font-size: 9.2px;
      line-height: 1.3;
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
    .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 9.5px; }}
    .muted {{ color: #645e56; }}
    .num {{ text-align: right; font-variant-numeric: tabular-nums; }}
    .cover-page {{
      max-width: 820px;
      margin: 0 auto 24px auto;
      background: #ffffff;
      border: 1px solid #d9d2c7;
      padding: 24px 28px;
    }}
    @media print {{
      .cover-page {{ border: none; padding: 0; max-width: none; margin: 0; }}
    }}
    .masthead {{
      border-top: 3px solid #141210;
      border-bottom: 1px solid #141210;
      padding: 6px 0;
      margin-bottom: 6px;
      display: flex;
      justify-content: space-between;
      align-items: flex-end;
      gap: 10px;
    }}
    .masthead-kicker {{
      font-size: 7.8px;
      letter-spacing: 0.12em;
      text-transform: uppercase;
      color: #8f2d1f;
      font-weight: 700;
      margin-bottom: 2px;
    }}
    .masthead h1 {{ font-size: 17px; letter-spacing: -0.02em; }}
    .masthead-sub {{ font-size: 9.5px; color: #524c44; margin-top: 1px; }}
    .masthead-meta {{ text-align: right; font-size: 8.8px; color: #524c44; white-space: nowrap; }}
    .verdict-hero {{
      border: 1.5px solid #141210;
      background: #fbf9f5;
      padding: 6px 9px;
      margin-bottom: 6px;
    }}
    .verdict-lead {{ margin: 2px 0 0 0; font-size: 9.1px; line-height: 1.32; }}
    .finding-card {{
      border-left: 2.5px solid #8f2d1f;
      background: #fbf9f6;
      padding: 3.5px 7px;
      margin-bottom: 4px;
    }}
    .finding-title {{ font-weight: 700; font-size: 9.3px; margin-bottom: 1px; }}
    .finding-ev {{ font-size: 8.6px; margin-bottom: 1px; line-height: 1.28; }}
    .finding-alt {{ font-size: 8.4px; color: #4a453e; line-height: 1.26; }}
    .summary-grid {{
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 8px;
      margin-bottom: 12px;
    }}
    .stat-card {{
      border: 1px solid #dfd8cc;
      background: #fbf9f6;
      padding: 7px 9px;
    }}
    .stat-label {{ font-size: 8.5px; text-transform: uppercase; letter-spacing: 0.08em; color: #645e56; }}
    .stat-val {{ font-family: Georgia, serif; font-size: 17px; font-weight: 700; margin-top: 2px; }}
    table {{ width: 100%; border-collapse: collapse; margin-bottom: 6px; font-size: 8.6px; }}
    .agenda-table td {{ vertical-align: top; padding: 3px 5px; font-size: 8.4px; line-height: 1.26; }}
    th {{
      text-align: left;
      font-size: 7.4px;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: #524c44;
      border-bottom: 1.5px solid #141210;
      padding: 2.5px 4px;
    }}
    td {{ border-bottom: 1px solid #e6dfd5; padding: 2.5px 4px; vertical-align: middle; }}
    .badge {{
      display: inline-block;
      font-size: 8px;
      font-weight: 700;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      padding: 2px 6px;
      border: 1px solid #d5cdc0;
      white-space: nowrap;
    }}
    .badge-strain {{ background: #fdf0ec; color: #9c2b1d; border-color: #e9c1b8; }}
    .badge-trans {{ background: #fdf6e7; color: #8a5a12; border-color: #e6cfa0; }}
    .badge-healthy {{ background: #ebf5ef; color: #1c5c3a; border-color: #b4d8c2; }}
    .section-kicker {{
      font-size: 7.8px;
      font-weight: 700;
      letter-spacing: 0.11em;
      text-transform: uppercase;
      color: #524c44;
      border-bottom: 1px solid #d9d2c7;
      padding-bottom: 1.5px;
      margin: 6px 0 4px 0;
    }}
    .contra-row {{
      border-left: 2.5px solid #9c2b1d;
      padding: 4px 8px;
      margin-bottom: 6px;
      background: #fbf9f6;
    }}
    .contra-head {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 2px; }}
    .pill {{ font-size: 8px; font-weight: 700; padding: 1px 6px; text-transform: uppercase; letter-spacing: 0.05em; }}
    .sev-high {{ background: #fce8e6; color: #8c1d18; }}
    .sev-med {{ background: #fdf6e7; color: #8a5a12; }}
    .contra-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; font-size: 9.5px; }}
    .label {{ font-weight: 700; color: #524c44; }}
    .company-page {{
      max-width: 820px;
      margin: 0 auto 24px auto;
      background: #ffffff;
      border: 1px solid #d9d2c7;
      padding: 22px 26px;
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
      padding: 8px 0 7px 0;
      margin-bottom: 9px;
    }}
    .co-kicker {{ font-size: 8.5px; text-transform: uppercase; letter-spacing: 0.1em; color: #645e56; margin-bottom: 2px; }}
    .co-header h2 {{ font-size: 18px; }}
    .ticker {{ font-size: 12px; color: #645e56; font-weight: 500; }}
    .co-score-stack {{ text-align: right; display: flex; flex-direction: column; align-items: flex-end; gap: 3px; }}
    .kpi-strip {{
      display: grid;
      grid-template-columns: repeat(6, 1fr);
      gap: 6px;
      margin-bottom: 9px;
    }}
    .kpi {{ border: 1px solid #e6dfd5; background: #fbf9f6; padding: 5px 6px; }}
    .kpi-l {{ font-size: 7.5px; text-transform: uppercase; letter-spacing: 0.06em; color: #645e56; }}
    .kpi-v {{ font-size: 9.8px; font-weight: 700; margin-top: 2px; }}
    .meta-strip {{
      display: flex;
      flex-direction: column;
      gap: 3px;
      font-size: 9px;
      color: #443f38;
      background: #f5f1ea;
      padding: 6px 8px;
      margin-top: 8px;
      border: 1px solid #e6dfd5;
    }}
    .editor-box {{
      border: 1.5px solid #8a5a12;
      background: #fffaf0;
      padding: 7px 10px;
      margin-bottom: 9px;
    }}
    .editor-headline {{ font-family: Georgia, serif; font-size: 12px; font-weight: 700; margin-top: 2px; }}
    .editor-body {{ margin: 3px 0 0 0; font-size: 10px; }}
    .debate-grid {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 9px;
      margin-bottom: 9px;
    }}
    .debate-col {{
      border: 1px solid #ded7cb;
      padding: 7px 9px;
      background: #ffffff;
    }}
    .bull-col {{ border-top: 2.5px solid #1c5c3a; }}
    .bear-col {{ border-top: 2.5px solid #9c2b1d; }}
    .col-kicker {{ font-size: 8px; font-weight: 700; letter-spacing: 0.09em; text-transform: uppercase; margin-bottom: 4px; }}
    .bull-kicker {{ color: #1c5c3a; }}
    .bear-kicker {{ color: #9c2b1d; }}
    .thesis {{ font-family: Georgia, serif; font-size: 10.5px; font-weight: 600; margin: 0 0 5px 0; }}
    .tight-list {{ margin: 0; padding-left: 14px; font-size: 9.5px; }}
    .tight-list li {{ margin-bottom: 3px; }}
    .verdict-box {{
      border: 1px solid #d9d2c7;
      background: #faf8f4;
      padding: 7px 9px;
      margin-bottom: 8px;
    }}
    .verdict-box p {{ margin: 3px 0 5px 0; font-size: 10px; }}
    .box-kicker {{ font-size: 8px; font-weight: 700; letter-spacing: 0.1em; text-transform: uppercase; color: #524c44; }}
    .watch-line {{ font-size: 9.5px; border-top: 1px dashed #d5cdc0; padding-top: 4px; }}
    .sources-block {{ margin-top: 8px; }}
    .source-list {{ margin: 0; padding-left: 14px; font-size: 9px; color: #443f38; }}
    .source-list a {{ color: #2b4c7e; text-decoration: none; }}
    .pay-footnote {{ font-size: 8.5px; color: #645e56; margin-top: 4px; font-style: italic; }}
    .footer-note {{
      margin-top: 10px;
      border-top: 1px solid #d9d2c7;
      padding-top: 6px;
      font-size: 8.5px;
      color: #645e56;
      display: flex;
      justify-content: space-between;
      gap: 12px;
    }}
  </style>
</head>
<body>
  <section class="cover-page">
    <div class="masthead">
      <div>
        <div class="masthead-kicker">{esc(client_label)} · {esc(reviewer_banner)}</div>
        <h1>{esc(title)}</h1>
        <div class="masthead-sub">{esc(subtitle)}</div>
      </div>
      <div class="masthead-meta">
        <div><strong>Snapshot:</strong> {esc(gen_date)}</div>
        <div><strong>Window:</strong> Rolling {esc(atlas.get('window_months', 36))} Months</div>
        <div><strong>Coverage:</strong> {len(companies)} Companies</div>
      </div>
    </div>

    {cover_body_html}
    {pay_footnote}

    <div class="footer-note">
      <span>Sources: Primary public filings (SEC EDGAR 8-K/10-K/DEF 14A/Form 4, 6-State WARN, Public ATS, NLRB, DOL OFLC LCA). Zero anonymous sentiment.</span>
      <span>Note: Item 2.05 applies only to qualifying plans with material charges; DOL LCA reflects decision dates &amp; primary listed worksite.</span>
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
    brief_agenda: dict | None = None,
    signed_by: str | None = None,
) -> dict:
    atlas = json.loads(atlas_path.read_text(encoding="utf-8"))
    out_dir.mkdir(parents=True, exist_ok=True)
    html_text = render_board_dossier_html(atlas, brief_agenda=brief_agenda, signed_by=signed_by)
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
    parser = argparse.ArgumentParser(description="Export a boardroom-ready HTML + PDF Executive Diligence Brief.")
    parser.add_argument("--roster", default=None, help="Optional client roster JSON path (defaults to flagship)")
    parser.add_argument("--from-flagship", action="store_true", help="Slice isolated client roster directly from flagship SQLite DB")
    parser.add_argument("--atlas", default=None, help="Explicit atlas.json path (overrides --roster atlas path)")
    parser.add_argument("--out-dir", default=None, help="Output directory for board_dossier.html & .pdf")
    parser.add_argument("--signed-by", default=None, help="Explicit partner signature stamp after human review (e.g. 'James Farmer')")
    parser.add_argument("--no-pdf", action="store_true", help="Write HTML only without invoking headless Chrome PDF")
    args = parser.parse_args()

    ctx = resolve_roster(args.roster)
    brief_agenda: dict | None = None
    if not ctx.is_flagship and ctx.roster_file.exists():
        raw_roster = json.loads(ctx.roster_file.read_text(encoding="utf-8"))
        if isinstance(raw_roster, dict) and isinstance(raw_roster.get("brief_agenda"), dict):
            brief_agenda = raw_roster["brief_agenda"]

    if not ctx.is_flagship and args.from_flagship:
        info = slice_roster_from_flagship(ctx)
        print(f"✓ Sliced isolated client pack '{ctx.slug}' ({info['companies']} companies) -> {info['atlas_json_path']}")

    atlas_path = Path(args.atlas).expanduser().resolve() if args.atlas else ctx.atlas_json_path
    if not atlas_path.exists():
        raise FileNotFoundError(
            f"Atlas JSON not found at {atlas_path}. Run with --from-flagship or run pipeline first."
        )
    out_dir = Path(args.out_dir).expanduser().resolve() if args.out_dir else ctx.exports_dir
    result = export_board_dossier(
        atlas_path,
        out_dir,
        render_pdf=not args.no_pdf,
        brief_agenda=brief_agenda,
        signed_by=args.signed_by,
    )
    print(f"✓ Exported Executive Diligence Brief HTML ({result['companies']} companies): {result['html_path']}")
    if result["pdf_path"]:
        print(f"✓ Rendered Executive Diligence Brief PDF ({result['pdf_bytes']:,} bytes): {result['pdf_path']}")


if __name__ == "__main__":
    main()
