"""Interactive dashboard: one HTML page with the roadmap timeline, qubit targets,
a metric explorer and cash runway.

    python interactive.py                  # writes out/dashboard.html
    python interactive.py --tickers IONQ QNT IBM

Hover a milestone for its full details, click it to open its source, drag to zoom,
double-click to reset. The table under the timeline lists every milestone and can be filtered.
Needs: pip install plotly. Opening the page needs internet (Plotly loads from its CDN).
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import sqlite3
from pathlib import Path

import plotly.graph_objects as go
from plotly.offline import get_plotlyjs_version

import roadmaps

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"
COLORS = ["#2a6fdb", "#d1495b", "#00798c", "#edae49", "#6c4f9e", "#3d9970", "#8d6a3f", "#e07a5f", "#555555"]
STATUS_STYLE = {
    "achieved": dict(symbol="circle", color="#222222", line=dict(color="#222222", width=1.5)),
    "planned": dict(symbol="circle-open", color="#2a6fdb", line=dict(color="#2a6fdb", width=2)),
    "slipped": dict(symbol="x", color="#d1495b", line=dict(color="#d1495b", width=1)),
    "dropped": dict(symbol="x-thin-open", color="#999999", line=dict(color="#999999", width=2)),
}
METRIC_LABELS = {
    "physical_qubits": "Physical qubits", "logical_qubits": "Logical qubits",
    "two_qubit_fidelity": "2-qubit fidelity", "logical_fidelity": "Logical fidelity",
    "logical_error_rate": "Logical error rate", "operations": "Operations",
    "revenue_usd": "Revenue", "funding_usd": "Funding", "systems": "Systems",
}
LAYOUT = dict(template="plotly_white", font=dict(family="Inter, Segoe UI, Arial, sans-serif", size=13),
              margin=dict(l=10, r=10, t=60, b=40), hoverlabel=dict(align="left", font_size=12))


def to_date(year: float) -> dt.date:
    y = int(year)
    return dt.date(y, 1, 1) + dt.timedelta(days=round((year - y) * 365.25))


def fmt_metric(k: str, v: float) -> str:
    if k.endswith("_usd"):
        return f"${v/1e9:,.2f}B" if v >= 1e9 else f"${v/1e6:,.1f}M"
    if "fidelity" in k:
        return f"{v*100:.4g}%"
    if k == "logical_error_rate":
        return f"{v:.0e}"
    return f"{v:,.0f}"


def when_of(m: dict) -> str | None:
    return m.get("achieved_on") if m.get("status") == "achieved" and m.get("achieved_on") else m.get("target")


def x_of(m: dict) -> float | None:
    span = roadmaps.parse_target(when_of(m))
    return span[0] if span else None


def hover_of(d: dict, m: dict) -> str:
    e = html.escape
    lines = [f"<b>{e(d['company'])}</b>", f"<b>{e(m['title'])}</b>", ""]
    lines.append(f"Status: {e(m['status'])}" + ("" if m.get("verified", True) else "  (not yet verified)"))
    lines.append(f"Target: {e(m.get('target') or 'no date given')}")
    if m.get("achieved_on"):
        lines.append(f"Achieved: {e(m['achieved_on'])}")
    lines.append(f"Category: {e(m['category'].replace('_', ' '))}")
    for k, v in (m.get("metrics") or {}).items():
        lines.append(f"{METRIC_LABELS.get(k, k)}: {fmt_metric(k, v)}")
    moves = [h for h in m.get("history", [])]
    if len(moves) > 1:
        lines.append("Target history: " + " → ".join(e(f"{h['target']} ({h['recorded']})") for h in moves))
    if m.get("note"):
        lines.append(f"Note: {e(m['note'])}")
    if m.get("source"):
        st = (m.get("source_type") or "unknown").replace("_", " ")
        lines.append(f"<i>Source: {e(st)}, {e(m['source'].split('/')[2])} (click to open)</i>")
    return "<br>".join(lines)


def roadmap_figure(docs: list[dict], start: int, end: int) -> go.Figure:
    names = [d["company"] for d in docs]
    undated_x = end + 0.75
    traces = {s: dict(x=[], y=[], text=[], hover=[], url=[]) for s in STATUS_STYLE}
    for d in docs:
        slots: dict[float, int] = {}
        for m in sorted(d["milestones"], key=lambda m: x_of(m) or 9e9):
            x = x_of(m)
            x = undated_x if x is None else x
            if x < start:
                continue
            key = round(x * 4) / 4                 # milestones within ~a quarter share a slot
            n = slots.get(key, 0); slots[key] = n + 1
            offset = (0, 0.22, -0.22, 0.44, -0.44)[n % 5]
            t = traces[m["status"]]
            t["x"].append(to_date(x)); t["y"].append(names.index(d["company"]) + offset)
            t["text"].append(m["title"] if len(m["title"]) <= 28 else m["title"][:26] + "…")
            t["hover"].append(hover_of(d, m)); t["url"].append(m.get("source") or "")
    fig = go.Figure()
    for status, t in traces.items():
        if not t["x"]:
            continue
        st = STATUS_STYLE[status]
        fig.add_trace(go.Scatter(
            x=t["x"], y=t["y"], mode="markers", name=status, text=t["text"], customdata=t["url"],
            hovertext=t["hover"], hovertemplate="%{hovertext}<extra></extra>",
            textposition="top center", textfont=dict(size=10, color="#444"),
            marker=dict(size=12, symbol=st["symbol"], color=st["color"], line=st["line"])))
    today = dt.date.today()
    fig.add_vline(x=today, line=dict(color="#d1495b", dash="dash", width=1))
    fig.add_annotation(x=today, y=1.02, yref="paper", text="today", showarrow=False, font=dict(color="#d1495b", size=11))
    fig.add_vrect(x0=to_date(end + 0.35), x1=to_date(undated_x + 0.4), fillcolor="#f2f2f2", line_width=0, layer="below")
    fig.add_annotation(x=to_date(undated_x), y=-0.06, yref="paper", text="no date given", showarrow=False,
                       font=dict(size=11, color="#888"))
    for i in range(len(names)):
        fig.add_hline(y=i, line=dict(color="#e6e6e6", width=1), layer="below")
    n_marks = sum(len(t["x"]) for t in traces.values())
    fig.update_layout(
        **{k: v for k, v in LAYOUT.items() if k != 'margin'}, height=110 * len(names) + 200, hovermode="closest",
        title=dict(y=0.985, yanchor="top", yref="container", text=f"Roadmaps: {n_marks} milestones across {len(names)} companies "
                        "<span style='font-size:12px;color:#777'>(filled = achieved, open = planned; "
                        "hover for detail, click for source)</span>", x=0.01),
        legend=dict(orientation="h", y=1.015, yanchor="bottom", x=1, xanchor="right", title_text="Status:"),
        xaxis=dict(range=[to_date(start - 0.3), to_date(undated_x + 0.4)], dtick="M12", tickformat="%Y",
                   showgrid=True, gridcolor="#f0f0f0"),
        yaxis=dict(tickvals=list(range(len(names))), ticktext=names, autorange="reversed",
                   range=[len(names) - 0.4, -0.6], showgrid=False, zeroline=False, fixedrange=True),
        margin=dict(l=10, r=10, t=120, b=40),
        updatemenus=[dict(type="buttons", direction="left", x=0, y=1.015, yanchor="bottom", xanchor="left", showactive=True,
                          buttons=[dict(label="Hide labels", method="restyle", args=[{"mode": "markers"}]),
                                   dict(label="Show labels", method="restyle", args=[{"mode": "markers+text"}])])])
    return fig


def qubits_figure(docs: list[dict], key: str) -> go.Figure | None:
    fig = go.Figure()
    for i, d in enumerate(docs):
        pts = sorted(((x_of(m), m) for m in d["milestones"]
                      if key in (m.get("metrics") or {}) and x_of(m) is not None), key=lambda p: p[0])
        if not pts:
            continue
        c = COLORS[i % len(COLORS)]
        fig.add_trace(go.Scatter(
            x=[to_date(x) for x, _ in pts], y=[m["metrics"][key] for _, m in pts], name=d["company"],
            mode="lines+markers", line=dict(color=c, dash="dot", width=1.5),
            marker=dict(size=11, color=[c if m["status"] == "achieved" else "white" for _, m in pts],
                        line=dict(color=c, width=2)),
            customdata=[m.get("source") or "" for _, m in pts],
            hovertext=[hover_of(d, m) for _, m in pts], hovertemplate="%{hovertext}<extra></extra>"))
    if not fig.data:
        return None
    fig.add_vline(x=dt.date.today(), line=dict(color="#999", dash="dot", width=1))
    label = METRIC_LABELS[key]
    fig.update_layout(**LAYOUT, height=520, title=dict(text=f"{label}: achieved (filled) and targets (open), log scale", x=0.01),
                      yaxis=dict(type="log", title=label, gridcolor="#eee"), xaxis=dict(dtick="M12", tickformat="%Y"),
                      legend=dict(title_text="Click to hide/show:"))
    return fig


MONEY = {"revenue", "revenue_ttm", "gross_profit", "operating_income", "net_income", "operating_cash_flow", "capex",
         "sbc", "rd_expense", "cash", "liquidity", "rpo", "backlog", "bookings", "burn"}
PCT = {"revenue_growth_yoy", "gross_margin", "operating_margin", "share_count_growth_yoy", "sbc_to_revenue",
       "rd_to_revenue"}
EXPLORER = ["revenue", "revenue_ttm", "revenue_growth_yoy", "gross_margin", "operating_margin", "burn", "liquidity",
            "runway_quarters", "share_count_growth_yoy", "sbc_to_revenue", "rd_to_revenue", "rpo"]


def metric_explorer(con: sqlite3.Connection, tickers: list[str] | None, start: int) -> go.Figure:
    rows = con.execute(f"SELECT ticker, period_end, {', '.join(EXPLORER)} FROM v_health WHERE period_end >= ? "
                       "ORDER BY ticker, period_end", (f"{start}-01-01",)).fetchall()
    data: dict[str, list] = {}
    for r in rows:
        if not tickers or r[0] in tickers:
            data.setdefault(r[0], []).append(r)
    fig = go.Figure()
    order = sorted(data)
    for mi, metric in enumerate(EXPLORER):
        for ti, t in enumerate(order):
            pts = [(r[1], r[2 + mi]) for r in data[t] if r[2 + mi] is not None]
            scale = 1e6 if metric in MONEY else (100 if metric in PCT else 1)
            unit = "$M" if metric in MONEY else ("%" if metric in PCT else ("quarters" if metric == "runway_quarters" else ""))
            fig.add_trace(go.Scatter(
                x=[p[0] for p in pts], y=[p[1] / scale if metric in MONEY else p[1] * scale for p in pts],
                name=t, legendgroup=t, visible=(mi == 0), mode="lines+markers",
                line=dict(color=COLORS[ti % len(COLORS)], width=2), marker=dict(size=7),
                hovertemplate=f"<b>{t}</b><br>%{{x|%b %Y}}<br>{metric}: %{{y:,.1f}} {unit}<extra></extra>"))
    n = len(order)
    buttons = []
    for mi, metric in enumerate(EXPLORER):
        vis = [mi == k for k in range(len(EXPLORER)) for _ in range(n)]
        unit = " ($M)" if metric in MONEY else (" (%)" if metric in PCT else "")
        buttons.append(dict(label=metric.replace("_", " "), method="update",
                            args=[{"visible": vis}, {"title.text": f"{metric.replace('_', ' ')}{unit} by quarter"}]))
    fig.update_layout(**LAYOUT, height=520, title=dict(text="revenue ($M) by quarter", x=0.01),
                      updatemenus=[dict(buttons=buttons, x=1, xanchor="right", y=1.14, direction="down")],
                      yaxis=dict(gridcolor="#eee"), legend=dict(title_text="Click to hide/show:"))
    return fig


def runway_figure(con: sqlite3.Connection, tickers: list[str] | None) -> go.Figure:
    rows = con.execute("SELECT ticker, period_end, runway_quarters, liquidity, burn FROM v_latest "
                       "WHERE runway_quarters IS NOT NULL ORDER BY runway_quarters DESC").fetchall()
    rows = [r for r in rows if not tickers or r[0] in tickers]
    yrs = [r[2] / 4 for r in rows]
    fig = go.Figure(go.Bar(
        x=yrs, y=[r[0] for r in rows], orientation="h", text=[f"{y:.1f} yrs" for y in yrs], textposition="outside",
        marker_color=["#2a6fdb" if y < 3 else "#bbbbbb" for y in yrs],
        hovertext=[f"<b>{r[0]}</b> (quarter ending {r[1]})<br>Cash + investments: ${r[3]/1e6:,.0f}M"
                   f"<br>Burn: ${r[4]/1e6:,.1f}M per quarter (operating cash use + capex)<br>Runway: {r[2]/4:.1f} years"
                   for r in rows], hovertemplate="%{hovertext}<extra></extra>"))
    fig.add_vline(x=3, line=dict(color="#999", dash="dash"))
    fig.update_layout(**LAYOUT, height=60 * len(rows) + 140, showlegend=False,
                      title=dict(text=f"Years of cash at latest quarterly burn: {sum(y < 3 for y in yrs)} of {len(rows)} under 3 years", x=0.01),
                      xaxis=dict(title="years", range=[0, max(yrs) * 1.2], gridcolor="#eee"))
    return fig


def milestone_table(docs: list[dict]) -> str:
    e = html.escape
    rows = []
    for d in docs:
        for m in d["milestones"]:
            x = x_of(m)
            metrics = ", ".join(f"{METRIC_LABELS.get(k, k)} {fmt_metric(k, v)}" for k, v in (m.get("metrics") or {}).items())
            hist = " → ".join(h["target"] or "none" for h in m.get("history", []))
            src = f"<a href='{e(m['source'])}' target='_blank' rel='noopener'>{e(m['source'].split('/')[2])}</a>" if m.get("source") else ""
            rows.append((x if x is not None else 9e9,
                f"<tr class='st-{e(m['status'])}'><td>{e(d['company'])}</td><td>{e(when_of(m) or 'no date')}</td>"
                f"<td>{e(m['status'])}{'' if m.get('verified', True) else ' <span class=uv>unverified</span>'}</td>"
                f"<td>{e(m['category'].replace('_', ' '))}</td><td>{e(m['title'])}"
                f"{'<div class=note>' + e(m['note']) + '</div>' if m.get('note') else ''}</td>"
                f"<td>{e(metrics)}</td><td>{e(hist) if len(m.get('history', [])) > 1 else ''}</td>"
                f"<td class='src-{e(m.get('source_type') or 'unknown')}'>{e((m.get('source_type') or 'unknown').replace('_', ' '))}<br>{src}</td></tr>"))
    body = "\n".join(r for _, r in sorted(rows, key=lambda r: r[0]))
    return ("<div class='tbl'><input id='q' placeholder='Filter milestones (company, word, year, status, official roadmap, third party)…' "
            "oninput='filt()'><table id='ms'><thead><tr><th>Company</th><th>When</th><th>Status</th><th>Category</th>"
            "<th>Milestone</th><th>Metrics</th><th>Target history</th><th>Source</th></tr></thead><tbody>"
            f"{body}</tbody></table></div>")


PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Quantum tracker</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<script src="https://cdn.plot.ly/plotly-{plotly_v}.min.js"></script>
<style>
 body{{font-family:Inter,'Segoe UI',Arial,sans-serif;margin:24px auto;max-width:1400px;padding:0 16px;color:#222}}
 h1{{font-size:22px;margin:0 0 4px}} .sub{{color:#777;font-size:13px;margin-bottom:18px}}
 section{{margin:26px 0}} .tbl input{{width:100%;padding:8px 10px;font-size:14px;border:1px solid #ccc;border-radius:6px;margin:8px 0}}
 table{{border-collapse:collapse;width:100%;font-size:13px}} th,td{{text-align:left;padding:6px 8px;border-bottom:1px solid #eee;vertical-align:top}}
 th{{background:#fafafa;position:sticky;top:0}} tr.st-achieved td:nth-child(3){{font-weight:600}}
 tr.st-slipped td:nth-child(3){{color:#d1495b;font-weight:600}} .uv{{font-size:11px;color:#b36b00;border:1px solid #e9c98d;border-radius:4px;padding:0 4px}}
 .note{{color:#777;font-size:12px;margin-top:2px}} td.src-third_party{{color:#b36b00}} tr.flash{{background:#fff6d6}}
</style></head><body>
<h1>Quantum tracker</h1><div class="sub">Built {built} from quantum_tracker.db and roadmaps/*.json</div>
{sections}
<script>
function filt(){{const q=document.getElementById('q').value.toLowerCase();
 document.querySelectorAll('#ms tbody tr').forEach(r=>r.style.display=r.innerText.toLowerCase().includes(q)?'':'none');}}
document.querySelectorAll('.js-plotly-plot').forEach(p=>p.on('plotly_click',ev=>{{
 const u=ev.points[0].customdata; if(u) window.open(u,'_blank','noopener');}}));
</script></body></html>"""


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tickers", nargs="+")
    ap.add_argument("--start", type=int, default=2023)
    ap.add_argument("--end", type=int, default=2033)
    ap.add_argument("--out", default=str(OUT / "dashboard.html"))
    args = ap.parse_args()

    docs = sorted(roadmaps.load_all(ROOT).values(), key=lambda d: d["company"])
    docs = [d for d in docs if not args.tickers or d["ticker"] in args.tickers]
    con = sqlite3.connect(ROOT / "quantum_tracker.db")
    figs = [roadmap_figure(docs, args.start, args.end), "TABLE",
            qubits_figure(docs, "logical_qubits"), qubits_figure(docs, "physical_qubits"),
            metric_explorer(con, args.tickers, 2024), runway_figure(con, args.tickers)]
    parts = []
    for f in figs:
        if f == "TABLE":
            parts.append(f"<section>{milestone_table(docs)}</section>")
        elif f is not None:
            parts.append("<section>" + f.to_html(full_html=False, include_plotlyjs=False,
                                                 config={"displaylogo": False, "responsive": True}) + "</section>")
    page = PAGE.format(plotly_v=get_plotlyjs_version(), built=dt.date.today().isoformat(), sections="\n".join(parts))
    out = Path(args.out); out.parent.mkdir(exist_ok=True); out.write_text(page, encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
