"""Load UCI Online Retail II (both sheets) into a DuckDB table `sales`."""
from __future__ import annotations

from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB = ROOT / "data" / "retail.duckdb"
DEFAULT_XLSX = ROOT / "data" / "raw" / "online_retail_II.xlsx"

SHEETS = ("Year 2009-2010", "Year 2010-2011")

# The two workbook sheets overlap on 2010-12-01..2010-12-09: the older sheet
# repeats the same 22,523 invoice lines the newer sheet carries. Keep the
# newer sheet's copy so revenue is not double counted.
_OVERLAP_CUTOFF = "2010-12-01"

_CAST = """
    TRIM("Invoice") AS invoice,
    TRIM("StockCode") AS stock_code,
    NULLIF(TRIM("Description"), '') AS description,
    CAST(CAST("Quantity" AS DOUBLE) AS INTEGER) AS quantity,
    TIMESTAMP '1899-12-30' + to_seconds(CAST(ROUND(CAST("InvoiceDate" AS DOUBLE) * 86400) AS BIGINT)) AS invoice_date,
    CAST("Price" AS DOUBLE) AS price,
    TRY_CAST("Customer ID" AS BIGINT) AS customer_id,
    TRIM("Country") AS country,
    CAST(CAST("Quantity" AS DOUBLE) AS INTEGER) * CAST("Price" AS DOUBLE) AS revenue
"""

_COLUMNS = (
    "invoice, stock_code, description, quantity, invoice_date, price, customer_id, country, revenue"
)


def _excel_ready(con: duckdb.DuckDBPyConnection) -> bool:
    try:
        con.execute("LOAD excel")
        return True
    except Exception:
        try:
            con.execute("INSTALL excel; LOAD excel")
            return True
        except Exception:
            return False


def _has_sales(con: duckdb.DuckDBPyConnection) -> bool:
    try:
        row = con.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = 'sales'"
        ).fetchone()
        if not row or row[0] == 0:
            return False
        return con.execute("SELECT COUNT(*) FROM sales").fetchone()[0] > 0
    except Exception:
        return False


def _load_via_excel(con: duckdb.DuckDBPyConnection, xlsx: Path) -> None:
    parts = []
    for i, sheet in enumerate(SHEETS):
        where = (
            "WHERE TIMESTAMP '1899-12-30' + to_seconds(CAST(ROUND(CAST(\"InvoiceDate\" AS DOUBLE) * 86400) AS BIGINT)) "
            f"< TIMESTAMP '{_OVERLAP_CUTOFF}'"
            if i == 0
            else ""
        )
        parts.append(
            f"SELECT {_CAST} FROM read_xlsx('{xlsx.as_posix()}', sheet='{sheet}', all_varchar=true) {where}"
        )
    sql = f"CREATE OR REPLACE TABLE sales AS SELECT {_COLUMNS} FROM ({' UNION ALL '.join(parts)})"
    con.execute(sql)


def _load_via_pandas(con: duckdb.DuckDBPyConnection, xlsx: Path) -> None:
    import pandas as pd

    frames = []
    for i, sheet in enumerate(SHEETS):
        df = pd.read_excel(xlsx, sheet_name=sheet, dtype=str)
        df["__sheet"] = i
        frames.append(df)
    df = pd.concat(frames, ignore_index=True)
    df["InvoiceDate"] = pd.to_datetime(
        pd.Timestamp("1899-12-30") + pd.to_timedelta(df["InvoiceDate"].astype(float), unit="D")
    )
    df = df[~((df["__sheet"] == 0) & (df["InvoiceDate"] >= pd.Timestamp(_OVERLAP_CUTOFF)))]
    out = pd.DataFrame(
        {
            "invoice": df["Invoice"].str.strip(),
            "stock_code": df["StockCode"].str.strip(),
            "description": df["Description"].str.strip().replace("", None),
            "quantity": df["Quantity"].astype(float).astype("int64"),
            "invoice_date": df["InvoiceDate"],
            "price": df["Price"].astype(float),
            "customer_id": pd.to_numeric(df["Customer ID"], errors="coerce").astype("Int64"),
            "country": df["Country"].str.strip(),
        }
    )
    out["revenue"] = out["quantity"].astype(float) * out["price"]
    con.register("__sales_df", out)
    con.execute(f"CREATE OR REPLACE TABLE sales AS SELECT {_COLUMNS} FROM __sales_df")
    con.unregister("__sales_df")


def load_retail(
    db_path: str | Path = DEFAULT_DB,
    xlsx_path: str | Path | None = None,
    force: bool = False,
) -> duckdb.DuckDBPyConnection:
    """Return a DuckDB connection whose `sales` table holds both Online Retail II sheets."""
    db = Path(db_path)
    db.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db))
    if not force and _has_sales(con):
        return con

    xlsx = Path(xlsx_path) if xlsx_path else DEFAULT_XLSX
    if not xlsx.exists():
        con.close()
        raise FileNotFoundError(
            f"{xlsx} not found. Download Online Retail II: "
            "https://archive.ics.uci.edu/static/public/502/online+retail+ii.zip "
            "and unzip into data/raw/"
        )
    if _excel_ready(con):
        _load_via_excel(con, xlsx)
    else:
        _load_via_pandas(con, xlsx)
    return con


if __name__ == "__main__":
    c = load_retail(force=True)
    print(c.execute(
        "SELECT COUNT(*) AS rows, COUNT(DISTINCT invoice) AS invoices, "
        "COUNT(DISTINCT country) AS countries, COUNT(DISTINCT stock_code) AS skus, "
        "MIN(invoice_date), MAX(invoice_date), ROUND(SUM(revenue), 2) AS revenue FROM sales"
    ).fetchall())
