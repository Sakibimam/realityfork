"""Write a copy of the retail DB with five labeled incidents injected.

Incidents (kinds match eval/common.py):
  duplicate_ingestion   one day's invoices loaded twice
  currency_unit_change  one country's unit prices scaled for a window
  missing_country_feed  one country's rows absent for N days
  sku_remap             one product's stock_code renamed from a date on
  promo_spike           one product group's units tripled for a promo window
"""
from __future__ import annotations

import json
import random
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import duckdb

DEFAULT_SRC_DB = Path(__file__).resolve().parent.parent.parent / "data" / "retail.duckdb"
DEFAULT_OUT_DB = Path(__file__).resolve().parent.parent.parent / "data" / "injected.duckdb"

# Candidate dates chosen where the clean same-weekday baseline is stable enough
# for the injected shift to clear the detector's z >= 3 threshold.
_DUP_DATES = (
    "2011-03-04", "2011-03-07", "2011-03-09", "2011-03-10", "2011-03-11",
    "2011-03-16", "2011-03-17", "2011-03-22", "2011-03-23", "2011-03-24",
    "2011-03-25", "2011-03-29", "2011-03-30",
)
_REMAP_DATES = ("2011-05-16", "2011-06-01", "2011-06-13", "2011-06-20")
_REMAP_SKU = "85123A"
_REMAP_NEW_SKU = "85123B"
_REMAP_DESC = "WHITE HANGING HEART T-LIGHT HOLDER"
_CURRENCY_COUNTRY = "United Kingdom"
_CURRENCY_WINDOWS = (("2011-09-12", "2011-09-23"), ("2011-10-03", "2011-10-14"))
_CURRENCY_FACTOR = 1.4
_MISSING_COUNTRY = "United Kingdom"
_MISSING_WINDOWS = (
    ("2011-07-04", "2011-07-07"),
    ("2011-07-11", "2011-07-14"),
    ("2011-08-01", "2011-08-04"),
    ("2011-08-08", "2011-08-11"),
)
_PROMO_KEYWORD = "CHRISTMAS"
_PROMO_WINDOWS = (("2011-10-17", "2011-10-23"), ("2011-11-07", "2011-11-13"))
_PROMO_MULTIPLIER = 3


@dataclass
class Incident:
    id: str
    kind: str
    description: str
    metric: str
    dimension: str
    value: str
    start: str
    end: str
    ground_truth_hypothesis: str
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _copy_db(src: Path, out: Path) -> duckdb.DuckDBPyConnection:
    out.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", ".wal"):
        p = Path(str(out) + suffix)
        if p.exists():
            p.unlink()
    shutil.copy2(src, out)
    wal = Path(str(src) + ".wal")
    if wal.exists():
        shutil.copy2(wal, Path(str(out) + ".wal"))
    return duckdb.connect(str(out))


def inject_incidents(
    src_db: str | Path = DEFAULT_SRC_DB,
    out_db: str | Path = DEFAULT_OUT_DB,
    seed: int = 42,
    incidents_path: str | Path | None = None,
) -> list[Incident]:
    """Copy src_db to out_db, inject 5 labeled incidents, write incidents.json."""
    src = Path(src_db)
    out = Path(out_db)
    if not src.exists():
        raise FileNotFoundError(f"source database not found: {src}")
    rng = random.Random(seed)
    con = _copy_db(src, out)
    incidents: list[Incident] = []

    try:
        min_date, max_date = con.execute(
            "SELECT MIN(CAST(invoice_date AS DATE)), MAX(CAST(invoice_date AS DATE)) FROM sales"
        ).fetchone()
        max_date_s = max_date.isoformat()

        # (a) duplicate ingestion of one day's invoices
        dup_date = rng.choice(_DUP_DATES)
        con.execute(
            f"""
            CREATE TEMP TABLE _dup AS
            SELECT * FROM sales WHERE CAST(invoice_date AS DATE) = DATE '{dup_date}'
            """
        )
        dup_rows = con.execute("SELECT COUNT(*) FROM _dup").fetchone()[0]
        con.execute("INSERT INTO sales SELECT * FROM _dup")
        con.execute("DROP TABLE _dup")
        incidents.append(
            Incident(
                id="duplicate_ingestion",
                kind="duplicate_ingestion",
                description=(
                    f"All {dup_rows} invoice lines dated {dup_date} were ingested twice "
                    f"(duplicate load), doubling reported revenue for that day."
                ),
                metric="revenue",
                dimension="country",
                value="United Kingdom",
                start=dup_date,
                end=dup_date,
                ground_truth_hypothesis=(
                    f"A duplicate ingestion of the {dup_date} batch loaded every invoice line "
                    f"for that day twice, doubling revenue across all countries and products "
                    f"on {dup_date}."
                ),
                params={"rows_duplicated": dup_rows},
            )
        )

        # (b) currency / unit change for one country
        cur_start, cur_end = rng.choice(_CURRENCY_WINDOWS)
        con.execute(
            f"""
            UPDATE sales
            SET price = price * {_CURRENCY_FACTOR}, revenue = revenue * {_CURRENCY_FACTOR}
            WHERE country = '{_CURRENCY_COUNTRY}'
              AND CAST(invoice_date AS DATE) BETWEEN DATE '{cur_start}' AND DATE '{cur_end}'
            """
        )
        incidents.append(
            Incident(
                id="currency_unit_change",
                kind="currency_unit_change",
                description=(
                    f"United Kingdom prices between {cur_start} and {cur_end} were recorded "
                    f"{_CURRENCY_FACTOR}x their true value (currency/unit conversion error), "
                    f"inflating UK revenue by {round((_CURRENCY_FACTOR - 1) * 100)}%."
                ),
                metric="revenue",
                dimension="country",
                value=_CURRENCY_COUNTRY,
                start=cur_start,
                end=cur_end,
                ground_truth_hypothesis=(
                    f"A currency/unit conversion error on United Kingdom orders from {cur_start} "
                    f"to {cur_end} multiplied unit prices by {_CURRENCY_FACTOR}, inflating UK "
                    f"revenue by {round((_CURRENCY_FACTOR - 1) * 100)}% for those days."
                ),
                params={"country": _CURRENCY_COUNTRY, "price_factor": _CURRENCY_FACTOR},
            )
        )

        # (c) missing country feed for N days
        mis_start, mis_end = rng.choice(_MISSING_WINDOWS)
        deleted = con.execute(
            f"""
            DELETE FROM sales
            WHERE country = '{_MISSING_COUNTRY}'
              AND CAST(invoice_date AS DATE) BETWEEN DATE '{mis_start}' AND DATE '{mis_end}'
            """
        ).fetchone()[0]
        incidents.append(
            Incident(
                id="missing_country_feed",
                kind="missing_country_feed",
                description=(
                    f"The United Kingdom feed was missing from {mis_start} to {mis_end} "
                    f"({deleted} rows absent), so UK revenue reads zero for those days."
                ),
                metric="revenue",
                dimension="country",
                value=_MISSING_COUNTRY,
                start=mis_start,
                end=mis_end,
                ground_truth_hypothesis=(
                    f"The United Kingdom data feed was missing for {mis_start} to {mis_end}: "
                    f"no UK rows arrived for those days, so UK revenue dropped to zero."
                ),
                params={"country": _MISSING_COUNTRY, "rows_deleted": deleted},
            )
        )

        # (d) SKU remap splitting a product
        remap_date = rng.choice(_REMAP_DATES)
        new_sku = _REMAP_NEW_SKU
        taken = con.execute(
            "SELECT COUNT(*) FROM sales WHERE stock_code = ?", [new_sku]
        ).fetchone()[0]
        if taken:
            new_sku = _REMAP_NEW_SKU + "R"
        remapped = con.execute(
            f"""
            UPDATE sales SET stock_code = '{new_sku}'
            WHERE stock_code = '{_REMAP_SKU}' AND CAST(invoice_date AS DATE) >= DATE '{remap_date}'
            """
        ).fetchone()[0]
        incidents.append(
            Incident(
                id="sku_remap",
                kind="sku_remap",
                description=(
                    f"From {remap_date} onward stock code {_REMAP_SKU} ({_REMAP_DESC}) was "
                    f"remapped to {new_sku}, splitting the product's sales across two SKU codes "
                    f"and dropping {_REMAP_SKU} revenue to zero."
                ),
                metric="revenue",
                dimension="stock_code",
                value=_REMAP_SKU,
                start=remap_date,
                end=max_date_s,
                ground_truth_hypothesis=(
                    f"A SKU remap split product {_REMAP_SKU} ({_REMAP_DESC}): from {remap_date} "
                    f"its sales were recorded under new stock code {new_sku}, so {_REMAP_SKU} "
                    f"revenue fell to zero."
                ),
                params={
                    "old_sku": _REMAP_SKU,
                    "new_sku": new_sku,
                    "rows_remapped": remapped,
                },
            )
        )

        # (e) genuine promo spike for a product group
        promo_start, promo_end = rng.choice(_PROMO_WINDOWS)
        top = con.execute(
            f"""
            SELECT stock_code, ANY_VALUE(description), SUM(revenue) AS rev
            FROM sales
            WHERE upper(description) LIKE '%{_PROMO_KEYWORD}%'
              AND CAST(invoice_date AS DATE) < DATE '{promo_start}'
            GROUP BY 1 ORDER BY rev DESC LIMIT 1
            """
        ).fetchone()
        promo_sku = str(top[0]) if top else ""
        con.execute(
            f"""
            UPDATE sales
            SET quantity = quantity * {_PROMO_MULTIPLIER}, revenue = revenue * {_PROMO_MULTIPLIER}
            WHERE upper(description) LIKE '%{_PROMO_KEYWORD}%'
              AND CAST(invoice_date AS DATE) BETWEEN DATE '{promo_start}' AND DATE '{promo_end}'
            """
        )
        incidents.append(
            Incident(
                id="promo_spike",
                kind="promo_spike",
                description=(
                    f"A genuine promotion on the {_PROMO_KEYWORD} product group from "
                    f"{promo_start} to {promo_end} tripled units sold across every "
                    f"{_PROMO_KEYWORD} SKU (e.g. {promo_sku})."
                ),
                metric="revenue",
                dimension="stock_code",
                value=promo_sku,
                start=promo_start,
                end=promo_end,
                ground_truth_hypothesis=(
                    f"A genuine promotion on the {_PROMO_KEYWORD} product group from "
                    f"{promo_start} to {promo_end} tripled unit sales across all "
                    f"{_PROMO_KEYWORD} SKUs, a real demand spike rather than a data error."
                ),
            )
        )
    finally:
        con.close()

    path = Path(incidents_path) if incidents_path else out.parent / "incidents.json"
    path.write_text(json.dumps([i.to_dict() for i in incidents], indent=2) + "\n")
    return incidents


if __name__ == "__main__":
    incs = inject_incidents()
    for inc in incs:
        print(f"{inc.kind:22s} {inc.dimension}={inc.value} {inc.start}..{inc.end}")
