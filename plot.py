"""Quick plots from the tracker.

    python plot.py roadmap                       # milestone timeline, one lane per company
    python plot.py qubits [--physical]           # logical (or physical) qubit targets over time, log scale
    python plot.py metric revenue [--tickers IONQ RGTI]   # any column of v_quarterly or v_health
    python plot.py runway                        # years of cash left at latest quarterly burn

PNG files go to out/. Add --show to open a window as well.
"""
from __future__ import annotations

import argparse
import datetime as dt
import sqlite3
from pathlib import Path

import matplotlib
import matplotlib.pyplot as plt

import roadmaps

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"
COLORS = ["#2a6fdb", "#d1495b", "#00798c", "#edae49", "#6c4f9e", "#3d9970", "#8d6a3f", "#e07a5f", "#555555"]


def db() -> sqlite3.Connection:
    return sqlite3.connect(ROOT / "quantum_tracker.db")


def ticker_filter(docs: dict, tickers: list[str] | None) -> list[dict]:
    items = sorted(docs.values(), key=lambda d: d["ticker"])
    return [d for d in items if not tickers or d["ticker"] in tickers]


def x_of(m: dict) -> float | None:
    when = m.get("achieved_on") if m.get("status") == "achieved" and m.get("achieved_on") else m.get("target")
    span = roadmaps.parse_target(when)
    return span[0] if span else None


def plot_roadmap(args) -> Path:
    docs = ticker_filter(roadmaps.load_all(ROOT), args.tickers)
    today = roadmaps.decimal_year(dt.date.today())
    lo, hi = args.start, args.end
    undated_x = hi + 0.6
    styles = {"achieved": dict(marker="o", color="#222222", mfc="#222222"),
              "planned": dict(marker="o", color="#2a6fdb", mfc="white"),
              "slipped": dict(marker="X", color="#d1495b", mfc="#d1495b"),
              "dropped": dict(marker="x", color="#999999", mfc="#999999")}
    tiers = [1, -1, 2, -2, 3, -3]           # label rows above (+) and below (-) the lane
    label_width = (hi - lo) / 9.5           # years one label covers at this scale
    fig, ax = plt.subplots(figsize=(15, 1.35 * len(docs) + 1.8))
    for lane, d in enumerate(docs):
        y = len(docs) - lane
        ax.axhline(y, color="#e4e4e4", lw=0.8, zorder=0)
        used: dict[int, list[float]] = {t: [] for t in tiers}
        dated = [m for m in d["milestones"] if x_of(m) is not None and x_of(m) >= lo]
        for m in sorted(dated, key=x_of):
            x = x_of(m)
            ax.plot(x, y, ms=7, mew=1.6, ls="none", zorder=3, **styles[m["status"]])
            tier = next((t for t in tiers if all(abs(x - u) > label_width for u in used[t])), tiers[-1])
            used[tier].append(x)
            label = m["title"] if len(m["title"]) <= 30 else m["title"][:28] + "…"
            ax.annotate(label, (x, y), xytext=(0, 8.5 * tier), textcoords="offset points",
                        ha="center", va="center", fontsize=6.3, color="#333333",
                        arrowprops=dict(arrowstyle="-", color="#cccccc", lw=0.5) if abs(tier) > 1 else None)
        undated = [m for m in d["milestones"] if x_of(m) is None]
        if undated:
            ax.plot(undated_x, y, ms=7, mew=1.6, ls="none", zorder=3, **styles["planned"])
            ax.annotate(f"{len(undated)} undated", (undated_x, y), xytext=(0, 9), textcoords="offset points",
                        ha="center", fontsize=6.3, color="#888888")
    ax.axvline(today, color="#d1495b", lw=1, ls="--", zorder=1)
    ax.text(today, len(docs) + 0.75, "today", color="#d1495b", fontsize=8, ha="center")
    ax.axvspan(hi + 0.2, undated_x + 0.5, color="#f3f3f3", zorder=0)
    ax.text(undated_x, 0.35, "no date\ngiven", ha="center", fontsize=7, color="#888888")
    ax.set_yticks(range(len(docs), 0, -1), [d["company"] for d in docs])
    ax.set_xlim(lo - 0.3, undated_x + 0.5)
    ax.set_ylim(0.2, len(docs) + 1)
    ax.set_xticks(range(lo, hi + 1))
    ax.set_title("Quantum roadmaps: achieved (filled) vs planned (open)", loc="left", fontsize=12)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    return save(fig, "roadmap.png", args)


def plot_qubits(args) -> Path:
    key = "physical_qubits" if args.physical else "logical_qubits"
    docs = ticker_filter(roadmaps.load_all(ROOT), args.tickers)
    fig, ax = plt.subplots(figsize=(11, 6))
    for i, d in enumerate(docs):
        pts = sorted((x_of(m), m[ "metrics"][key], m["status"]) for m in d["milestones"]
                     if key in (m.get("metrics") or {}) and x_of(m) is not None)
        if not pts:
            continue
        c = COLORS[i % len(COLORS)]
        xs, ys, sts = zip(*pts)
        ax.plot(xs, ys, color=c, lw=1.4, ls="--", alpha=0.7)
        for x, yv, st in pts:
            ax.plot(x, yv, "o", color=c, mfc=c if st == "achieved" else "white", ms=7, mew=1.6)
        ax.annotate(d["company"], (xs[-1], ys[-1]), xytext=(6, 0), textcoords="offset points",
                    fontsize=8, color=c, va="center")
    ax.axvline(roadmaps.decimal_year(dt.date.today()), color="#999999", lw=1, ls=":")
    ax.set_yscale("log")
    ax.set_ylabel(key.replace("_", " "))
    ax.set_title(f"{key.replace('_', ' ').capitalize()} by year: achieved (filled) vs targets (open)", loc="left")
    ax.grid(axis="y", color="#eeeeee")
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    return save(fig, f"{key}.png", args)


def plot_metric(args) -> Path:
    con = db()
    cols = {}
    for view in ("v_quarterly", "v_health"):
        cols[view] = [r[1] for r in con.execute(f"PRAGMA table_info({view})")]
    view = next((v for v in cols if args.name in cols[v]), None)
    if view is None:
        raise SystemExit(f"unknown metric {args.name}; choose from {sorted(set(cols['v_quarterly'] + cols['v_health']))}")
    rows = con.execute(f"SELECT ticker, period_end, {args.name} FROM {view} WHERE {args.name} IS NOT NULL "
                       f"AND period_end >= ? ORDER BY ticker, period_end", (f"{args.start}-01-01",)).fetchall()
    series: dict[str, list] = {}
    for t, p, v in rows:
        if not args.tickers or t in args.tickers:
            series.setdefault(t, []).append((dt.date.fromisoformat(p), v))
    money = args.name not in {"revenue_growth_yoy", "gross_margin", "operating_margin", "runway_quarters",
                              "share_count_growth_yoy", "sbc_to_revenue", "rd_to_revenue", "rpo_to_revenue_ttm",
                              "shares_diluted_wavg", "shares_outstanding"}
    fig, ax = plt.subplots(figsize=(11, 6))
    for i, (t, pts) in enumerate(sorted(series.items())):
        xs, ys = zip(*pts)
        ys = [y / 1e6 for y in ys] if money else ys
        ax.plot(xs, ys, marker="o", ms=4, lw=1.6, color=COLORS[i % len(COLORS)], label=t)
    ax.set_title(f"{args.name}{' ($M)' if money else ''} by quarter", loc="left")
    ax.legend(frameon=False, ncol=4)
    ax.grid(axis="y", color="#eeeeee")
    if args.log:
        ax.set_yscale("log")
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    return save(fig, f"metric_{args.name}.png", args)


def plot_runway(args) -> Path:
    rows = db().execute("SELECT ticker, period_end, runway_quarters, liquidity, burn FROM v_latest "
                        "WHERE runway_quarters IS NOT NULL ORDER BY runway_quarters").fetchall()
    rows = [r for r in rows if not args.tickers or r[0] in args.tickers]
    fig, ax = plt.subplots(figsize=(9, 0.5 * len(rows) + 1.5))
    years = [r[2] / 4 for r in rows]
    ax.barh([f"{r[0]}  ({r[1]})" for r in rows], years,
            color=["#2a6fdb" if y < 3 else "#bbbbbb" for y in years])
    for i, (y, r) in enumerate(zip(years, rows)):
        ax.text(y + 0.1, i, f"{y:.1f} yrs  (${r[3]/1e6:,.0f}M / ${r[4]/1e6:,.0f}M per qtr)", va="center", fontsize=8)
    ax.axvline(3, color="#999999", ls="--", lw=1)
    ax.set_title("Years of cash at latest quarterly burn (operating cash use + capex)", loc="left")
    ax.set_xlim(0, max(years) * 1.45)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    return save(fig, "runway.png", args)


def save(fig, name: str, args) -> Path:
    OUT.mkdir(exist_ok=True)
    path = OUT / name
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    if args.show:
        plt.show()
    plt.close(fig)
    print(path)
    return path


def main() -> None:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--show", action="store_true", help="also open a window")
    common.add_argument("--tickers", nargs="+", help="limit to these tickers, e.g. IONQ RGTI IBM")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("roadmap", parents=[common])
    r.add_argument("--start", type=int, default=2023); r.add_argument("--end", type=int, default=2033)
    q = sub.add_parser("qubits", parents=[common]); q.add_argument("--physical", action="store_true")
    m = sub.add_parser("metric", parents=[common]); m.add_argument("name")
    m.add_argument("--start", type=int, default=2024); m.add_argument("--log", action="store_true")
    sub.add_parser("runway", parents=[common])
    args = ap.parse_args()
    if not args.show:
        matplotlib.use("Agg")
    {"roadmap": plot_roadmap, "qubits": plot_qubits, "metric": plot_metric, "runway": plot_runway}[args.cmd](args)


if __name__ == "__main__":
    main()
