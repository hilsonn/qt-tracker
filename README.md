# qt-tracker
quantum stonks tracker

Tracks long-term growth numbers for IONQ, QNT, INFQ, QBTS, QUBT, RGTI and XNDU, plus roadmaps for all of them and for IBM and Google Quantum AI (roadmap only).

## Files

| Path | What it is |
| --- | --- |
| `quantum_tracker.db` | SQLite database (rebuilt by `update.py`) |
| `schema.sql` | Tables and views |
| `config/companies.json` | Companies, SEC CIKs, roadmap file links |
| `roadmaps/*.json` | One roadmap per company: milestones, targets, status, metrics, sources, history of date changes |
| `data/manual/*.json` | Numbers that aren't in SEC XBRL (Xanadu's 6-K quarters, bookings, backlog, guidance, market caps) |
| `update.py` | Pulls SEC XBRL, rebuilds the facts, applies manual files, validates roadmaps, prints what changed |
| `plot.py` | Quick charts into `out/` |
| `interactive.py` | Interactive dashboard `out/dashboard.html`: hover a milestone for detail, click it for its source, filterable milestone table, metric explorer |

## Run

```
pip install matplotlib
export SEC_USER_AGENT="Your Name your@email"   # SEC asks for contact details
python update.py
python plot.py roadmap
python plot.py qubits            # logical qubits; add --physical
python plot.py metric revenue --tickers IONQ QNT RGTI --log
python plot.py runway
pip install plotly
python interactive.py         # then open out/dashboard.html in a browser
```

## Database

- `facts`: one number per company, quarter, metric and source. SEC numbers win over press-release numbers.
- `v_quarterly`: one row per company-quarter (revenue, gross profit, operating income, cash flow, capex, SBC, R&D, cash and investments, RPO, backlog, bookings, share counts).
- `v_health`: derived signals: TTM revenue, YoY growth, gross and operating margin, burn, runway in quarters, share-count growth (dilution), SBC/revenue, R&D/revenue, RPO/TTM revenue.
- `v_latest`: latest quarter per company, with market cap and `roadmap_json` / `roadmap_url`.
- `guidance`: revenue guides by issue date, so raises and cuts show up.
- `market`: price and market-cap snapshots.
- `runs`: one row per update with a JSON summary of changes.

Example:
```sql
SELECT ticker, period_end, revenue_growth_yoy, burn/1e6, runway_quarters/4.0 AS runway_years, roadmap_json
FROM v_latest ORDER BY runway_years;
```

## Roadmap JSON

```json
{"id": "ibm-2029-starling", "target": "2029", "status": "planned", "category": "error_correction",
 "title": "Starling: 200 logical qubits, 100M operations",
 "metrics": {"logical_qubits": 200, "operations": 1e8},
 "source": "https://...", "verified": true,
 "history": [{"recorded": "2026-12-15", "target": "2029", "status": "planned"}]}
```
`target` is `YYYY`, `YYYY-H1`, `YYYY-Q3`, `YYYY-MM`, `YYYY-MM-DD` or `null`. When a target moves, the update appends to `history` instead of overwriting it, so slips stay visible. `verified: false` marks items not yet checked against a primary source.

## Known limits

- Xanadu is a foreign private issuer: its XBRL stops at Q1 2026; later quarters come from `data/manual`. Its operating cash flow isn't filled yet, so it has no runway figure.
- Quantinuum has dual-class shares; XBRL share counts are Class A only, so its dilution figure is blank or misleading.
- Infleqtion's share-count growth (~1,276%) reflects its SPAC recapitalization, not ordinary dilution.
- Infleqtion capex and IonQ/Quantinuum gross profit aren't tagged in XBRL.
- D-Wave liquidity includes a $5M long-term investment that its press release leaves out ($508.5M vs $503.4M).
