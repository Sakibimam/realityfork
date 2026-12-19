"""Temporary fixture for the tournament lane (data lane not landed yet).

Builds a small synthetic Online-Retail-like DuckDB database and injects a
duplicate-ingestion incident on one day, returning the anomaly and ground truth.
Only tests import this module.
"""
from __future__ import annotations

import datetime as dt
import math
import random
from types import SimpleNamespace

import duckdb

START = dt.date(2024, 1, 1)
DAYS = 60
INCIDENT_DATE = dt.date(2024, 2, 14)  # Wednesday
COUNTRIES = [("United Kingdom", 0.68), ("Germany", 0.12), ("France", 0.10), ("EIRE", 0.10)]
SKUS = [
    ("85123A", "WHITE HANGING HEART T-LIGHT HOLDER", 2.95),
    ("71053", "WHITE METAL LANTERN", 3.39),
    ("84406B", "CREAM CUPID HEARTS COAT HANGER", 2.75),
    ("84029G", "KNITTED UNION FLAG HOT WATER BOTTLE", 3.39),
    ("84029E", "RED WOOLLY HOTTIE WHITE HEART", 3.39),
    ("22752", "SET 7 BABUSHKA NESTING BOXES", 2.10),
    ("21730", "GLASS STAR FROSTED T-LIGHT HOLDER", 4.25),
    ("22633", "HAND WARMER UNION JACK", 1.85),
    ("22632", "HAND WARMER RED NORDIC", 1.85),
    ("84879", "ASSORTED COLOUR BIRD ORNAMENT", 1.69),
]


def build_fixture(db_path: str, seed: int = 7):
    """Create sales table at db_path with a duplicated-day incident.

    Returns (con, anomaly, ground_truth).
    """
    rng = random.Random(seed)
    con = duckdb.connect(db_path)
    con.execute("DROP TABLE IF EXISTS sales")
    con.execute(
        """
        CREATE TABLE sales (
            invoice VARCHAR,
            stock_code VARCHAR,
            description VARCHAR,
            quantity BIGINT,
            invoice_date TIMESTAMP,
            price DOUBLE,
            customer_id VARCHAR,
            country VARCHAR,
            revenue DOUBLE
        )
        """
    )
    rows: list[tuple] = []
    inv_no = 500000
    cust_no = 12000
    for d in range(DAYS):
        day = START + dt.timedelta(days=d)
        # mild weekly + trend seasonality
        weekday = day.weekday()
        day_factor = 1.0 + 0.04 * math.sin(d / 9.0) + (0.05 if weekday in (1, 2) else 0.0)
        n_inv = int(rng.gauss(40 * day_factor, 1))
        for _ in range(max(10, n_inv)):
            inv_no += 1
            invoice = f"{inv_no}"
            cust_no += rng.randint(1, 3)
            customer_id = f"{cust_no}.0"
            r = rng.random()
            acc = 0.0
            country = COUNTRIES[-1][0]
            for c, p in COUNTRIES:
                acc += p
                if r <= acc:
                    country = c
                    break
            ts = dt.datetime.combine(day, dt.time(hour=rng.randint(8, 18), minute=rng.randint(0, 59)))
            for _line in range(2):
                sku, desc, base_price = rng.choice(SKUS)
                qty = rng.randint(6, 14)
                price = round(base_price * (1.0 + rng.uniform(-0.03, 0.03)), 2)
                revenue = round(qty * price, 2)
                rows.append((invoice, sku, desc, qty, ts, price, customer_id, country, revenue))

    con.executemany("INSERT INTO sales VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)

    # Inject (a): duplicate ingestion of one day's invoices (exact copy of every row).
    con.execute(
        "INSERT INTO sales SELECT * FROM sales WHERE invoice_date::DATE = ?",
        [INCIDENT_DATE],
    )

    # Anomaly: UK revenue spike on the incident date, same-weekday z-score.
    series = con.execute(
        """
        SELECT invoice_date::DATE AS d, SUM(revenue) AS rev
        FROM sales WHERE country = 'United Kingdom'
        GROUP BY 1 ORDER BY 1
        """
    ).fetchall()
    by_day = {r[0]: float(r[1]) for r in series}
    observed = by_day[INCIDENT_DATE]
    same_weekday = [
        rev for d, rev in by_day.items() if d.weekday() == INCIDENT_DATE.weekday() and d != INCIDENT_DATE
    ]
    expected = sum(same_weekday) / len(same_weekday)
    var = sum((x - expected) ** 2 for x in same_weekday) / max(1, len(same_weekday) - 1)
    std = math.sqrt(var) or 1.0
    z = (observed - expected) / std

    anomaly = SimpleNamespace(
        id="fx-dup-2024-02-14",
        metric="revenue",
        dimension="country",
        value="United Kingdom",
        date=INCIDENT_DATE.isoformat(),
        observed=round(observed, 2),
        expected=round(expected, 2),
        z=round(z, 2),
    )
    ground_truth = {
        "incident_kind": "duplicate_ingestion",
        "statement": (
            "Duplicate ingestion of one day's invoices: the rows for 2024-02-14 were loaded twice, "
            "so UK revenue on that date is about double the same-weekday expectation."
        ),
        "keywords": ["duplicate"],
        "date": INCIDENT_DATE.isoformat(),
    }
    return con, anomaly, ground_truth
