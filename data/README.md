# RealityFork data lane

Loads the UCI Online Retail II workbook (both sheets) into DuckDB, injects five
labeled incidents into a copy of the database, and detects candidate anomalies
with a deterministic same-weekday z-score.

## Quick start

```bash
# 1. Load Online Retail II (both sheets) into data/retail.duckdb
python -m realityfork.data.loader

# 2. Write data/injected.duckdb and data/incidents.json (seed 42)
python -m realityfork.data.inject

# 3. Run the lane gate
pytest tests/data -q
```

The raw workbook lives at `data/raw/online_retail_II.xlsx` (gitignored). The
loader reads it with DuckDB's `excel` extension and falls back to pandas and
openpyxl when the extension cannot be installed.

## `sales` table

One row per invoice line, 1,044,848 rows across 2009-12-01 to 2011-12-09.

| column | type | notes |
|---|---|---|
| invoice | VARCHAR | invoice number, cancellations start with `C` |
| stock_code | VARCHAR | SKU, includes non-product codes such as `POST`, `M`, `DOT` |
| description | VARCHAR | product name |
| quantity | INTEGER | negative on returns and cancellations |
| invoice_date | TIMESTAMP | converted from the Excel serial date |
| price | DOUBLE | unit price in GBP |
| customer_id | BIGINT | nullable |
| country | VARCHAR | 43 countries |
| revenue | DOUBLE | `quantity * price` |

The two workbook sheets share 2010-12-01 to 2010-12-09 (22,523 identical
invoice lines). The loader keeps the newer sheet's copy so that overlap is
counted once.

## Incidents (`data/incidents.json`)

`inject_incidents(src_db, out_db, seed=42)` copies the source database, applies
five incidents, and returns the labels. Every choice is derived from `seed`, so
the same seed reproduces the same database and labels byte for byte.

| kind | what changes | label |
|---|---|---|
| `duplicate_ingestion` | every line of one day is inserted a second time | country, date |
| `currency_unit_change` | one country's `price` and `revenue` are scaled 1.4x for a two-week window | country, window |
| `missing_country_feed` | one country's rows are deleted for four days | country, window |
| `sku_remap` | one product's `stock_code` is renamed to a new code from a date onward | stock_code, from-date |
| `promo_spike` | every SKU in the CHRISTMAS product group has units and revenue tripled for a promo week | stock_code, window |

Each label carries `id`, `kind`, `description`, `metric`, `dimension`, `value`,
`start`, `end`, `ground_truth_hypothesis` and `params`. The default output
database is `data/injected.duckdb`; labels are written next to it as
`incidents.json`.

## Detector

`detect_anomalies(con, metric="revenue", dims=["country", "stock_code"])`
returns `Anomaly(id, metric, dimension, value, date, observed, expected, z)`
sorted by `|z|` descending.

For each dimension value and day, expected is the mean of the same weekday over
the trailing 8 weeks and the z-score is `(observed - expected) / std`. A
candidate needs a complete 8-week baseline with at least 6 active days, an
expected value of at least 200, a relative deviation of at least 25%, and
`|z| >= 3`. Consecutive anomalous days for one value collapse into one
candidate reported at its peak `|z|` day. Dimension values active on fewer than
30 days are skipped, and a value's date spine extends 14 days past its last
activity so a SKU that stops selling is still scored.

The metric and dimension names are validated against allowlists before any SQL
is built.
