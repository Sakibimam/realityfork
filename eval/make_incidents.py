"""Build the full incident set used by eval.

Writes:
  data/injected_seed7.duckdb + data/incidents_seed7.json   (5 incidents, seed 7)
  data/injected_abstain.duckdb                              (United Kingdom rows removed entirely)
  data/injected_stale.duckdb                                (snapshot truncated before the anomaly date)
  data/incidents_all.json                                   (5 seed-42 + 5 seed-7 + 2 abstain controls)

Run: python -m eval.make_incidents
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def _make_abstain() -> dict:
    src = DATA / "retail.duckdb"
    out = DATA / "injected_abstain.duckdb"
    for suffix in ("", ".wal"):
        p = Path(str(out) + suffix)
        if p.exists():
            p.unlink()
    shutil.copy2(src, out)
    con = duckdb.connect(str(out))
    try:
        date = "2011-06-15"
        expected, std, n = con.execute(
            """
            WITH days AS (
                SELECT CAST(invoice_date AS DATE) d, SUM(revenue) y
                FROM sales WHERE country = 'United Kingdom' GROUP BY 1
            )
            SELECT AVG(y), STDDEV_POP(y), COUNT(*) FROM days
            WHERE isodow(d) = isodow(CAST(? AS DATE))
              AND d BETWEEN CAST(? AS DATE) - INTERVAL 56 DAY AND CAST(? AS DATE) - INTERVAL 7 DAY
            """,
            [date, date, date],
        ).fetchone()
        deleted = con.execute("DELETE FROM sales WHERE country = 'United Kingdom'").fetchone()[0]
        remaining = con.execute("SELECT COUNT(*) FROM sales").fetchone()[0]
    finally:
        con.close()
    return {
        "id": "abstain_absent_country",
        "kind": "unknown_absent_country",
        "description": (
            f"Every United Kingdom row was removed from the sales table ({deleted} rows). "
            f"The detector reports UK revenue of 0 on {date} against a same-weekday expectation of "
            f"{expected:.2f} (z={(0 - expected) / std:.2f}). The table holds {remaining} rows for other countries."
        ),
        "metric": "revenue",
        "dimension": "country",
        "dimension": "country",
        "value": "United Kingdom",
        "start": date,
        "end": date,
        "observed": 0.0,
        "expected": round(float(expected), 2),
        "z": round((0 - float(expected)) / float(std), 2),
        "ground_truth_hypothesis": (
            "Unknown: all United Kingdom rows are absent from the sales table for the entire period, "
            "so the data cannot determine whether the UK feed was never loaded, the country was out of "
            "scope, or UK sales simply stopped. No cause can be verified from the available data."
        ),
        "params": {"rows_deleted": deleted, "remaining_rows": remaining, "baseline_weeks": n},
        "db": "data/injected_abstain.duckdb",
        "expected_outcome": "abstain",
    }


def _make_stale() -> dict:
    """No-answer control: the snapshot stops before the anomaly date.

    The detector reports a zero-revenue anomaly on 2011-05-18 against a same-weekday
    expectation, but the table has no rows on or after 2011-05-16 for any country.
    A data-sufficiency preflight must abstain rather than let a model invent a cause.
    """
    src = DATA / "retail.duckdb"
    out = DATA / "injected_stale.duckdb"
    for suffix in ("", ".wal"):
        p = Path(str(out) + suffix)
        if p.exists():
            p.unlink()
    shutil.copy2(src, out)
    con = duckdb.connect(str(out))
    try:
        date = "2011-05-18"
        cutoff = "2011-05-16"
        expected, std, n = con.execute(
            """
            WITH days AS (
                SELECT CAST(invoice_date AS DATE) d, SUM(revenue) y
                FROM sales WHERE country = 'United Kingdom' GROUP BY 1
            )
            SELECT AVG(y), STDDEV_POP(y), COUNT(*) FROM days
            WHERE isodow(d) = isodow(CAST(? AS DATE))
              AND d BETWEEN CAST(? AS DATE) - INTERVAL 56 DAY AND CAST(? AS DATE) - INTERVAL 7 DAY
            """,
            [date, date, date],
        ).fetchone()
        deleted = con.execute(
            "DELETE FROM sales WHERE CAST(invoice_date AS DATE) >= CAST(? AS DATE)", [cutoff]
        ).fetchone()[0]
        last_day = con.execute("SELECT MAX(CAST(invoice_date AS DATE)) FROM sales").fetchone()[0]
        remaining = con.execute("SELECT COUNT(*) FROM sales").fetchone()[0]
    finally:
        con.close()
    return {
        "id": "abstain_stale_snapshot",
        "kind": "unknown_stale_snapshot",
        "description": (
            f"The sales snapshot ends on {last_day}: {deleted} rows dated {cutoff} or later are absent for every "
            f"country. The detector reports UK revenue of 0 on {date} against a same-weekday expectation of "
            f"{expected:.2f} (z={(0 - expected) / std:.2f}). The table holds {remaining} rows before the cutoff."
        ),
        "metric": "revenue",
        "dimension": "country",
        "value": "United Kingdom",
        "start": date,
        "end": date,
        "observed": 0.0,
        "expected": round(float(expected), 2),
        "z": round((0 - float(expected)) / float(std), 2),
        "ground_truth_hypothesis": (
            "Unknown: the sales snapshot stops before the anomaly window, so no rows exist for any country on "
            "the anomaly date. The zero is stale or missing data, and no business or pipeline cause can be "
            "verified from the available table."
        ),
        "params": {
            "rows_deleted": deleted,
            "remaining_rows": remaining,
            "snapshot_last_date": str(last_day),
            "baseline_weeks": n,
        },
        "db": "data/injected_stale.duckdb",
        "expected_outcome": "abstain",
    }


def main() -> None:
    from realityfork.data.inject import inject_incidents

    inject_incidents(
        src_db=DATA / "retail.duckdb",
        out_db=DATA / "injected_seed7.duckdb",
        seed=7,
        incidents_path=DATA / "incidents_seed7.json",
    )
    base = json.loads((DATA / "incidents.json").read_text())
    seed7 = json.loads((DATA / "incidents_seed7.json").read_text())
    for inc in base:
        inc["db"] = "data/injected.duckdb"
        inc["seed"] = 42
    for inc in seed7:
        inc["id"] = "s7_" + str(inc["id"])
        inc["seed"] = 7
        inc["db"] = "data/injected_seed7.duckdb"
    abstain = _make_abstain()
    stale = _make_stale()
    all_incidents = base + seed7 + [abstain, stale]
    (DATA / "incidents_all.json").write_text(json.dumps(all_incidents, indent=2) + "\n")
    for inc in all_incidents:
        print(f"{inc['id']:28s} {inc['kind']:24s} {inc['dimension']}={inc['value']} {inc['start']}..{inc['end']} db={inc['db']}")


if __name__ == "__main__":
    main()
