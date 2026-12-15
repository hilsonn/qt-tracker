-- Quantum tracker database. Long ("tidy") fact table + views that pivot and derive.
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS companies (
    ticker        TEXT PRIMARY KEY,           -- IONQ, QNT, ... ; IBM / GOOGL for roadmap-only
    name          TEXT NOT NULL,
    cik           INTEGER,                    -- SEC Central Index Key
    modality      TEXT,                       -- trapped-ion, neutral-atom, superconducting, photonic, annealing+gate
    coverage      TEXT NOT NULL,              -- 'financials+roadmap' | 'roadmap_only'
    filer_type    TEXT,                       -- 'domestic' (10-Q XBRL) | 'foreign' (6-K press releases)
    roadmap_json  TEXT NOT NULL,              -- relative path to the roadmap JSON, e.g. roadmaps/ionq.json
    roadmap_url   TEXT,                       -- absolute URL of that JSON once hosted (optional)
    ir_url        TEXT,
    notes         TEXT
);

-- One number per company, period, metric and source.
CREATE TABLE IF NOT EXISTS facts (
    ticker        TEXT NOT NULL REFERENCES companies(ticker),
    period_end    TEXT NOT NULL,              -- ISO date; quarter end for flows, balance-sheet date for stocks
    metric        TEXT NOT NULL,              -- canonical name, see metric_defs
    value         REAL NOT NULL,
    unit          TEXT NOT NULL DEFAULT 'USD',
    source        TEXT NOT NULL,              -- 'sec_xbrl' | 'press_release' | 'manual'
    source_ref    TEXT,                       -- SEC accession number or URL
    tag           TEXT,                       -- XBRL tag used (sec_xbrl only)
    filed         TEXT,                       -- filing / publication date
    retrieved_at  TEXT NOT NULL,
    PRIMARY KEY (ticker, period_end, metric, source)
);

CREATE TABLE IF NOT EXISTS metric_defs (
    metric        TEXT PRIMARY KEY,
    kind          TEXT NOT NULL,              -- 'flow' (per quarter) | 'stock' (point in time)
    description   TEXT NOT NULL
);

-- Revenue guidance as it changes over time (raised / cut guides are a growth signal).
CREATE TABLE IF NOT EXISTS guidance (
    ticker        TEXT NOT NULL REFERENCES companies(ticker),
    recorded_on   TEXT NOT NULL,              -- date the guide was issued
    period        TEXT NOT NULL,              -- e.g. FY2026
    metric        TEXT NOT NULL,              -- e.g. revenue
    low           REAL,
    high          REAL,
    source_url    TEXT,
    note          TEXT,
    PRIMARY KEY (ticker, recorded_on, period, metric)
);

CREATE TABLE IF NOT EXISTS market (
    ticker        TEXT NOT NULL REFERENCES companies(ticker),
    date          TEXT NOT NULL,
    price         REAL,
    market_cap    REAL,
    basis         TEXT,                       -- what the market cap counts, e.g. 'all share classes'
    source_url    TEXT,
    PRIMARY KEY (ticker, date)
);

CREATE TABLE IF NOT EXISTS runs (
    run_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    summary       TEXT
);

-- Prefer SEC numbers over press-release numbers for the same company/period/metric.
CREATE VIEW IF NOT EXISTS v_facts AS
SELECT ticker, period_end, metric, value, unit, source, source_ref FROM (
    SELECT f.*, ROW_NUMBER() OVER (
        PARTITION BY ticker, period_end, metric
        ORDER BY CASE source WHEN 'sec_xbrl' THEN 0 WHEN 'press_release' THEN 1 ELSE 2 END
    ) AS rn
    FROM facts f
) WHERE rn = 1;

-- One row per company-quarter, the core numbers side by side (USD unless noted).
CREATE VIEW IF NOT EXISTS v_quarterly AS
SELECT ticker, period_end,
    MAX(CASE WHEN metric='revenue'             THEN value END) AS revenue,
    MAX(CASE WHEN metric='gross_profit'        THEN value END) AS gross_profit,
    MAX(CASE WHEN metric='operating_income'    THEN value END) AS operating_income,
    MAX(CASE WHEN metric='net_income'          THEN value END) AS net_income,
    MAX(CASE WHEN metric='operating_cash_flow' THEN value END) AS operating_cash_flow,
    MAX(CASE WHEN metric='capex'               THEN value END) AS capex,
    MAX(CASE WHEN metric='sbc'                 THEN value END) AS sbc,
    MAX(CASE WHEN metric='rd_expense'          THEN value END) AS rd_expense,
    MAX(CASE WHEN metric='cash'                THEN value END) AS cash,
    MAX(CASE WHEN metric='st_investments'      THEN value END) AS st_investments,
    MAX(CASE WHEN metric='lt_investments'      THEN value END) AS lt_investments,
    COALESCE(MAX(CASE WHEN metric='cash' THEN value END), 0)
      + COALESCE(MAX(CASE WHEN metric='st_investments' THEN value END), 0)
      + COALESCE(MAX(CASE WHEN metric='lt_investments' THEN value END), 0) AS liquidity,
    MAX(CASE WHEN metric='rpo'                 THEN value END) AS rpo,
    MAX(CASE WHEN metric='backlog'             THEN value END) AS backlog,
    MAX(CASE WHEN metric='bookings'            THEN value END) AS bookings,
    MAX(CASE WHEN metric='shares_diluted_wavg' THEN value END) AS shares_diluted_wavg,
    MAX(CASE WHEN metric='shares_outstanding'  THEN value END) AS shares_outstanding
FROM v_facts
GROUP BY ticker, period_end;

-- Long-term health signals per company-quarter.
CREATE VIEW IF NOT EXISTS v_health AS
WITH q AS (   -- compare by calendar date, so a missing quarter never shifts the comparison
    SELECT a.*,
        (SELECT b.revenue FROM v_quarterly b
          WHERE b.ticker = a.ticker AND b.period_end = date(a.period_end, '-1 year'))             AS revenue_yoy_base,
        (SELECT b.shares_diluted_wavg FROM v_quarterly b
          WHERE b.ticker = a.ticker AND b.period_end = date(a.period_end, '-1 year'))             AS shares_yoy_base,
        (SELECT SUM(b.revenue) FROM v_quarterly b
          WHERE b.ticker = a.ticker AND b.period_end > date(a.period_end, '-1 year')
            AND b.period_end <= a.period_end)                                                      AS revenue_ttm,
        (SELECT COUNT(b.revenue) FROM v_quarterly b
          WHERE b.ticker = a.ticker AND b.period_end > date(a.period_end, '-1 year')
            AND b.period_end <= a.period_end)                                                      AS ttm_quarters
    FROM v_quarterly a
)
SELECT ticker, period_end, revenue,
    CASE WHEN ttm_quarters = 4 THEN revenue_ttm END                           AS revenue_ttm,
    CASE WHEN revenue_yoy_base > 0 THEN revenue / revenue_yoy_base - 1 END    AS revenue_growth_yoy,
    CASE WHEN revenue > 0 THEN gross_profit / revenue END                     AS gross_margin,
    CASE WHEN revenue > 0 THEN operating_income / revenue END                 AS operating_margin,
    -- cash burned in the quarter: operating cash outflow plus capex (positive = burning)
    CASE WHEN operating_cash_flow IS NOT NULL
         THEN -operating_cash_flow + COALESCE(capex, 0) END                    AS burn,
    liquidity,
    CASE WHEN operating_cash_flow IS NOT NULL
          AND (-operating_cash_flow + COALESCE(capex, 0)) > 0
         THEN liquidity / (-operating_cash_flow + COALESCE(capex, 0)) END      AS runway_quarters,
    CASE WHEN shares_yoy_base > 0 THEN shares_diluted_wavg / shares_yoy_base - 1 END AS share_count_growth_yoy,
    CASE WHEN revenue > 0 THEN sbc / revenue END                              AS sbc_to_revenue,
    CASE WHEN revenue > 0 THEN rd_expense / revenue END                       AS rd_to_revenue,
    CASE WHEN ttm_quarters = 4 AND revenue_ttm > 0 THEN rpo / revenue_ttm END AS rpo_to_revenue_ttm,
    rpo, backlog, bookings
FROM q;

-- Latest quarter per company with roadmap link, for a one-glance table.
CREATE VIEW IF NOT EXISTS v_latest AS
SELECT c.ticker, c.name, h.period_end, h.revenue, h.revenue_ttm, h.revenue_growth_yoy,
       h.gross_margin, h.burn, h.liquidity, h.runway_quarters, h.share_count_growth_yoy,
       h.sbc_to_revenue, h.rpo,
       (SELECT m.market_cap FROM market m WHERE m.ticker = c.ticker ORDER BY m.date DESC LIMIT 1) AS market_cap,
       c.roadmap_json, c.roadmap_url
FROM companies c
LEFT JOIN v_health h
  ON h.ticker = c.ticker
 AND h.period_end = (SELECT MAX(period_end) FROM v_health x WHERE x.ticker = c.ticker AND x.revenue IS NOT NULL);
