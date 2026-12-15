"""Rebuild the quantum tracker database.

    python update.py                 # fetch SEC data, rebuild, apply data/manual/*.json, print a change summary
    python update.py --offline       # use cached SEC files only

SEC asks for a User-Agent with contact details: set SEC_USER_AGENT="your-name your@email".
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sqlite3
import sys
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

import roadmaps

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "quantum_tracker.db"
CACHE = ROOT / "cache"
MANUAL = ROOT / "data" / "manual"
HISTORY_START = "2021-01-01"
FORMS = {"10-Q", "10-K", "10-Q/A", "10-K/A", "10-KT", "S-1", "S-1/A", "S-4", "S-4/A",
         "F-1", "F-1/A", "F-4", "20-F", "40-F"}

# metric -> (kind, xbrl tags in order of preference, unit, additive)
#   flow tags: one tag is chosen per company (the one with the most recent data)
#   stock tags: first tag present for each balance-sheet date
METRICS = {
    "revenue":             ("flow",  ["RevenueFromContractWithCustomerExcludingAssessedTax",
                                      "RevenueFromContractWithCustomerIncludingAssessedTax", "Revenues"], "USD", True),
    "gross_profit":        ("flow",  ["GrossProfit"], "USD", True),
    "cost_of_revenue":     ("flow",  ["CostOfRevenue"], "USD", True),
    "operating_income":    ("flow",  ["OperatingIncomeLoss"], "USD", True),
    "net_income":          ("flow",  ["NetIncomeLoss"], "USD", True),
    "operating_cash_flow": ("flow",  ["NetCashProvidedByUsedInOperatingActivities"], "USD", True),
    "capex":               ("flow",  ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"], "USD", True),
    "sbc":                 ("flow",  ["ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"], "USD", True),
    "rd_expense":          ("flow",  ["ResearchAndDevelopmentExpense"], "USD", True),
    "shares_diluted_wavg": ("flow",  ["WeightedAverageNumberOfDilutedSharesOutstanding"], "shares", False),
    "cash":                ("stock", ["CashAndCashEquivalentsAtCarryingValue",
                                      "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"], "USD", None),
    "st_investments":      ("stock", ["ShortTermInvestments", "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
                                      "DebtSecuritiesAvailableForSaleExcludingAccruedInterestCurrent",
                                      "MarketableSecuritiesCurrent"], "USD", None),
    "lt_investments":      ("stock", ["LongTermInvestments", "AvailableForSaleSecuritiesDebtSecuritiesNoncurrent",
                                      "DebtSecuritiesAvailableForSaleExcludingAccruedInterestNoncurrent"], "USD", None),
    "rpo":                 ("stock", ["RevenueRemainingPerformanceObligation"], "USD", None),
    "deferred_revenue":    ("stock", ["ContractWithCustomerLiability", "ContractWithCustomerLiabilityCurrent"], "USD", None),
    "shares_outstanding":  ("stock", ["CommonStockSharesOutstanding"], "shares", None),
}
METRIC_DEFS = {
    "revenue": ("flow", "Revenue for the quarter"),
    "gross_profit": ("flow", "Revenue minus cost of revenue (tagged, or derived from CostOfRevenue)"),
    "operating_income": ("flow", "GAAP operating income (negative = loss)"),
    "net_income": ("flow", "GAAP net income; often distorted by warrant revaluation, prefer operating figures"),
    "operating_cash_flow": ("flow", "Net cash from operating activities (negative = cash used)"),
    "capex": ("flow", "Cash paid for property, plant and equipment"),
    "sbc": ("flow", "Stock-based compensation"),
    "rd_expense": ("flow", "Research and development expense"),
    "shares_diluted_wavg": ("flow", "Weighted average diluted shares in the quarter (dilution tracker)"),
    "bookings": ("flow", "New orders signed in the period (company-reported, press release)"),
    "cash": ("stock", "Cash and cash equivalents"),
    "st_investments": ("stock", "Short-term investments / marketable securities"),
    "lt_investments": ("stock", "Long-term investments"),
    "rpo": ("stock", "Remaining performance obligations (contracted, not yet recognized revenue)"),
    "backlog": ("stock", "Company-defined backlog when no RPO is reported (press release)"),
    "deferred_revenue": ("stock", "Contract liabilities: cash received before revenue is recognized"),
    "shares_outstanding": ("stock", "Common shares outstanding at the balance-sheet date"),
}


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


# ---------------------------------------------------------------- SEC fetch
def fetch_companyfacts(cik: int, offline: bool) -> dict | None:
    CACHE.mkdir(exist_ok=True)
    path = CACHE / f"cf_{cik}.json"
    fresh = path.exists() and dt.date.fromtimestamp(path.stat().st_mtime) == dt.date.today()
    if not offline and not fresh:
        ua = os.environ.get("SEC_USER_AGENT")
        if not ua:
            raise SystemExit("Set SEC_USER_AGENT to \"Your Name your@email\" (SEC requires a contact), or run with --offline.")
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
        req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "identity"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read()
            json.loads(body)  # SEC returns an HTML page when rate-limited
            path.write_bytes(body)
        except Exception as e:  # keep going with the cached copy
            log(f"  ! SEC fetch failed for CIK {cik}: {e}")
        time.sleep(0.25)
    if not path.exists():
        return None
    return json.loads(path.read_text())


# ---------------------------------------------------------------- XBRL -> quarters
def _days(start: str, end: str) -> int:
    return (dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days + 1


def _dedupe(facts: list[dict], key) -> dict:
    best = {}
    for f in facts:
        if f.get("form") not in FORMS or f["end"] < HISTORY_START:
            continue
        k = key(f)
        if k not in best or f.get("filed", "") > best[k].get("filed", ""):
            best[k] = f
    return best


def quarterly_flows(facts: list[dict], additive: bool) -> dict[str, dict]:
    """Turn quarter, year-to-date and annual facts into one value per quarter end."""
    by_span = _dedupe([f for f in facts if f.get("start")], key=lambda f: (f["start"], f["end"]))
    out: dict[str, dict] = {}
    for (start, end), f in by_span.items():          # facts that already cover one quarter
        if 80 <= _days(start, end) <= 100:
            out[end] = {"value": f["val"], "accn": f.get("accn"), "filed": f.get("filed")}
    if not additive:
        return out
    groups = defaultdict(list)                       # YTD facts share their start date
    for (start, end), f in by_span.items():
        groups[start].append(f)
    for start, fs in groups.items():
        fs.sort(key=lambda f: f["end"])
        for prev, cur in zip(fs, fs[1:]):
            gap = (dt.date.fromisoformat(cur["end"]) - dt.date.fromisoformat(prev["end"])).days
            if 80 <= gap <= 100 and cur["end"] not in out:
                out[cur["end"]] = {"value": cur["val"] - prev["val"], "accn": cur.get("accn"),
                                   "filed": cur.get("filed"), "derived": True}
    return out


def stocks(facts: list[dict]) -> dict[str, dict]:
    by_end = _dedupe([f for f in facts if not f.get("start")], key=lambda f: f["end"])
    return {end: {"value": f["val"], "accn": f.get("accn"), "filed": f.get("filed")}
            for end, f in by_end.items() if end[5:7] in {"03", "06", "09", "12"}}


def extract(cf: dict) -> list[tuple]:
    """Return rows (period_end, metric, value, unit, tag, accn, filed)."""
    gaap = cf.get("facts", {}).get("us-gaap", {})
    rows = []
    for metric, (kind, tags, unit, additive) in METRICS.items():
        present = [t for t in tags if t in gaap and unit in gaap[t]["units"]]
        if not present:
            continue
        if kind == "flow":
            tag = max(present, key=lambda t: max(f["end"] for f in gaap[t]["units"][unit]))
            for end, v in quarterly_flows(gaap[tag]["units"][unit], additive).items():
                if unit == "shares" and v["value"] <= 0:   # shell-company placeholders before a SPAC merger
                    continue
                rows.append((end, metric, float(v["value"]), unit, tag, v["accn"], v["filed"]))
        else:
            seen = set()
            for tag in present:
                for end, v in stocks(gaap[tag]["units"][unit]).items():
                    if end not in seen:
                        seen.add(end)
                        rows.append((end, metric, float(v["value"]), unit, tag, v["accn"], v["filed"]))
    # gross profit from cost of revenue where not tagged directly
    have_gp = {r[0] for r in rows if r[1] == "gross_profit"}
    rev = {r[0]: r for r in rows if r[1] == "revenue"}
    for r in [r for r in rows if r[1] == "cost_of_revenue"]:
        if r[0] in rev and r[0] not in have_gp:
            rows.append((r[0], "gross_profit", rev[r[0]][2] - r[2], "USD", "derived:revenue-CostOfRevenue", r[5], r[6]))
    return [r for r in rows if r[1] != "cost_of_revenue"]


# ---------------------------------------------------------------- database
def connect() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    for (view,) in con.execute("SELECT name FROM sqlite_master WHERE type='view'").fetchall():
        con.execute(f"DROP VIEW {view}")   # views are rebuilt from schema.sql every run
    con.executescript((ROOT / "schema.sql").read_text())
    return con


def load_companies(con: sqlite3.Connection) -> list[dict]:
    cfg = json.loads((ROOT / "config" / "companies.json").read_text())["companies"]
    for c in cfg:
        con.execute("""INSERT INTO companies (ticker,name,cik,modality,coverage,filer_type,roadmap_json,roadmap_url,ir_url,notes)
                       VALUES (:ticker,:name,:cik,:modality,:coverage,:filer_type,:roadmap_json,:roadmap_url,:ir_url,:notes)
                       ON CONFLICT(ticker) DO UPDATE SET name=excluded.name, cik=excluded.cik, modality=excluded.modality,
                         coverage=excluded.coverage, filer_type=excluded.filer_type, roadmap_json=excluded.roadmap_json,
                         roadmap_url=excluded.roadmap_url, ir_url=excluded.ir_url, notes=excluded.notes""",
                    {"roadmap_url": None, "notes": None, **c})
    for m, (kind, desc) in METRIC_DEFS.items():
        con.execute("INSERT OR REPLACE INTO metric_defs VALUES (?,?,?)", (m, kind, desc))
    return cfg


def snapshot(con: sqlite3.Connection) -> dict:
    rows = con.execute("SELECT ticker, period_end, revenue, liquidity, runway_quarters FROM v_latest").fetchall()
    filed = dict(con.execute("SELECT ticker, MAX(filed) FROM facts WHERE source='sec_xbrl' GROUP BY ticker").fetchall())
    return {r[0]: {"period_end": r[1], "revenue": r[2], "liquidity": r[3], "runway_q": r[4], "last_filed": filed.get(r[0])}
            for r in rows}


def apply_manual(con: sqlite3.Connection, tickers: set[str], now: str) -> list[str]:
    problems = []
    metrics = {m for (m,) in con.execute("SELECT metric FROM metric_defs")}
    for path in sorted(MANUAL.glob("*.json")):
        doc = json.loads(path.read_text())
        for f in doc.get("facts", []):
            if f["ticker"] not in tickers or f["metric"] not in metrics or not isinstance(f["value"], (int, float)):
                problems.append(f"{path.name}: skipped {f}")
                continue
            con.execute("""INSERT OR REPLACE INTO facts (ticker,period_end,metric,value,unit,source,source_ref,tag,filed,retrieved_at)
                           VALUES (?,?,?,?,?,?,?,NULL,?,?)""",
                        (f["ticker"], f["period_end"], f["metric"], float(f["value"]), f.get("unit", "USD"),
                         f.get("source", "press_release"), f.get("source_ref"), f.get("filed"), now))
        for g in doc.get("guidance", []):
            con.execute("INSERT OR REPLACE INTO guidance VALUES (?,?,?,?,?,?,?,?)",
                        (g["ticker"], g["recorded_on"], g["period"], g["metric"], g.get("low"), g.get("high"),
                         g.get("source_url"), g.get("note")))
        for m in doc.get("market", []):
            con.execute("INSERT OR REPLACE INTO market VALUES (?,?,?,?,?,?)",
                        (m["ticker"], m["date"], m.get("price"), m.get("market_cap"), m.get("basis"), m.get("source_url")))
    return problems


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true")
    args = ap.parse_args()
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")

    con = connect()
    companies = load_companies(con)
    before = snapshot(con)
    run_id = con.execute("INSERT INTO runs (started_at) VALUES (?)", (now,)).lastrowid

    for c in companies:
        if c["coverage"] != "financials+roadmap":
            continue
        cf = fetch_companyfacts(c["cik"], args.offline)
        if cf is None:
            log(f"  ! no SEC data for {c['ticker']}")
            continue
        rows = extract(cf)
        con.execute("DELETE FROM facts WHERE ticker=? AND source='sec_xbrl'", (c["ticker"],))
        con.executemany("""INSERT INTO facts (ticker,period_end,metric,value,unit,source,source_ref,tag,filed,retrieved_at)
                           VALUES (?,?,?,?,?,'sec_xbrl',?,?,?,?)""",
                        [(c["ticker"], e, m, v, u, a, t, f, now) for (e, m, v, u, t, a, f) in rows])
        log(f"  {c['ticker']:5s} {len(rows):4d} SEC facts")

    problems = apply_manual(con, {c["ticker"] for c in companies}, now)
    con.commit()
    after = snapshot(con)

    changes = []
    for t, a in after.items():
        b = before.get(t, {})
        if a.get("last_filed") and a["last_filed"] != b.get("last_filed"):
            changes.append(f"{t}: new SEC filing data (filed {a['last_filed']})")
        if a.get("period_end") and a["period_end"] != b.get("period_end"):
            changes.append(f"{t}: latest quarter now {a['period_end']} (was {b.get('period_end')})")

    today = dt.date.today()
    rm_errors, rm_notices = [], []
    for name, doc in roadmaps.load_all(ROOT).items():
        e, n = roadmaps.validate(doc, today)
        rm_errors += [f"{name}: {x}" for x in e]
        rm_notices += n

    summary = {"run_id": run_id, "changes": changes, "manual_problems": problems,
               "roadmap_errors": rm_errors, "roadmap_notices": rm_notices}
    con.execute("UPDATE runs SET finished_at=?, summary=? WHERE run_id=?",
                (dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), json.dumps(summary), run_id))
    con.commit()
    print(json.dumps(summary, indent=2))
    if rm_errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
