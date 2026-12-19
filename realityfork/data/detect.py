"""Deterministic anomaly detection: same-weekday z-score on a metric by dimension.

For every (dimension value, day) the expected value is the mean of the same
weekday over the trailing 8 weeks; the z-score is (observed - expected) / std of
those baseline points. Consecutive anomalous days for one value collapse into a
single candidate reported at its peak |z| day.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import duckdb

ALLOWED_METRICS = {"revenue", "quantity", "price"}
ALLOWED_DIMS = {"country", "stock_code", "description", "customer_id"}

DEFAULT_DIMS = ("country", "stock_code")


@dataclass
class Anomaly:
    id: str
    metric: str
    dimension: str
    value: str
    date: str
    observed: float
    expected: float
    z: float


def _detect_one(
    con: duckdb.DuckDBPyConnection,
    metric: str,
    dim: str,
    *,
    z_threshold: float,
    baseline_weeks: int,
    min_expected: float,
    min_rel_dev: float,
    min_active_days: int,
    spine_extension_days: int,
) -> list[Anomaly]:
    min_d, max_d = con.execute(
        "SELECT MIN(CAST(invoice_date AS DATE)), MAX(CAST(invoice_date AS DATE)) FROM sales"
    ).fetchone()
    if min_d is None:
        return []

    con.execute("DROP TABLE IF EXISTS _rf_daily")
    con.execute(
        f"""
        CREATE TEMP TABLE _rf_daily AS
        SELECT CAST(invoice_date AS DATE) AS d, CAST({dim} AS VARCHAR) AS v, SUM({metric}) AS y
        FROM sales
        WHERE {dim} IS NOT NULL
        GROUP BY 1, 2
        """
    )
    con.execute("DROP TABLE IF EXISTS _rf_spine")
    con.execute(
        f"""
        CREATE TEMP TABLE _rf_spine AS
        WITH active AS (
            SELECT v, MIN(d) AS first_d, MAX(d) AS last_d
            FROM _rf_daily GROUP BY v HAVING COUNT(*) >= {int(min_active_days)}
        )
        SELECT a.v, CAST(gs AS DATE) AS d
        FROM active a,
             UNNEST(generate_series(
                 CAST(a.first_d AS TIMESTAMP),
                 CAST(LEAST(DATE '{max_d}', a.last_d + {int(spine_extension_days)}) AS TIMESTAMP),
                 INTERVAL 1 DAY
             )) AS t(gs)
        """
    )
    con.execute("DROP TABLE IF EXISTS _rf_series")
    con.execute(
        """
        CREATE TEMP TABLE _rf_series AS
        SELECT s.v, s.d, COALESCE(x.y, 0.0) AS y
        FROM _rf_spine s
        LEFT JOIN _rf_daily x ON x.v = s.v AND x.d = s.d
        """
    )
    con.execute("DROP TABLE IF EXISTS _rf_stats")
    con.execute(
        f"""
        CREATE TEMP TABLE _rf_stats AS
        SELECT a.v, a.d, a.y,
               COUNT(b.y) AS n,
               SUM(CASE WHEN b.y <> 0 THEN 1 ELSE 0 END) AS nz,
               AVG(b.y) AS expected,
               STDDEV_POP(b.y) AS sd
        FROM _rf_series a
        JOIN range(1, {int(baseline_weeks) + 1}) AS k(kk) ON TRUE
        JOIN _rf_series b ON b.v = a.v AND b.d = a.d - CAST(k.kk * 7 AS INTEGER)
        GROUP BY 1, 2, 3
        HAVING COUNT(b.y) = {int(baseline_weeks)}
           AND SUM(CASE WHEN b.y <> 0 THEN 1 ELSE 0 END) >= {max(1, int(baseline_weeks) - 2)}
           AND STDDEV_POP(b.y) > 0
           AND AVG(b.y) >= {float(min_expected)}
        """
    )
    rows = con.execute(
        f"""
        SELECT v, d, y, expected, sd, (y - expected) / sd AS z
        FROM _rf_stats
        WHERE ABS(y - expected) >= {float(min_rel_dev)} * expected
          AND ABS((y - expected) / sd) >= {float(z_threshold)}
        ORDER BY v, d
        """
    ).fetchall()

    out: list[Anomaly] = []
    run: list[tuple[Any, ...]] = []
    run_value: str | None = None

    def flush() -> None:
        nonlocal run, run_value
        if run:
            peak = max(run, key=lambda r: abs(r[5]))
            v, d, y, expected, _sd, z = peak
            iso = d.isoformat() if hasattr(d, "isoformat") else str(d)
            out.append(
                Anomaly(
                    id=f"{dim}:{v}:{iso}:{metric}",
                    metric=metric,
                    dimension=dim,
                    value=str(v),
                    date=iso,
                    observed=round(float(y), 2),
                    expected=round(float(expected), 2),
                    z=round(float(z), 2),
                )
            )
        run = []
        run_value = None

    for row in rows:
        v, d = str(row[0]), row[1]
        if run_value != v or (run and (d - run[-1][1]).days > 1):
            flush()
            run_value = v
        run.append(row)
    flush()
    return out


def detect_anomalies(
    con: duckdb.DuckDBPyConnection,
    metric: str = "revenue",
    dims: Iterable[str] = DEFAULT_DIMS,
    *,
    z_threshold: float = 3.0,
    baseline_weeks: int = 8,
    min_expected: float = 200.0,
    min_rel_dev: float = 0.25,
    min_active_days: int = 30,
    spine_extension_days: int = 14,
    max_anomalies: int = 500,
) -> list[Anomaly]:
    """List candidate anomalies for `metric` across each dimension in `dims`."""
    if metric not in ALLOWED_METRICS:
        raise ValueError(f"metric must be one of {sorted(ALLOWED_METRICS)}, got {metric!r}")
    dim_list = list(dims)
    for dim in dim_list:
        if dim not in ALLOWED_DIMS:
            raise ValueError(f"dimension must be one of {sorted(ALLOWED_DIMS)}, got {dim!r}")

    anomalies: list[Anomaly] = []
    for dim in dim_list:
        anomalies.extend(
            _detect_one(
                con,
                metric,
                dim,
                z_threshold=z_threshold,
                baseline_weeks=baseline_weeks,
                min_expected=min_expected,
                min_rel_dev=min_rel_dev,
                min_active_days=min_active_days,
                spine_extension_days=spine_extension_days,
            )
        )
    anomalies.sort(key=lambda a: (-abs(a.z), a.dimension, a.value, a.date))
    return anomalies[:max_anomalies]
