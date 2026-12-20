"""Bring-your-own-data: load an uploaded CSV into a dataset DuckDB file.

The output table is `sales` with exactly the schema the tournament lane expects
(the same columns data/loader.py produces), so detection, generation, SQL
execution and verdicts run unchanged on a user dataset. The mapping decides
which source column feeds each target column; revenue comes from the mapped
revenue column or is derived as quantity * price.
"""
from __future__ import annotations

import csv
import json
import os
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any, BinaryIO

import duckdb

ROOT = Path(__file__).resolve().parent.parent.parent

# Overridable so tests can direct uploads at a tmp directory; read at call time.
UPLOAD_DIR = ROOT / "data" / "uploads"

MAX_BYTES = 200 * 1024 * 1024

TARGET_DIMS = ("country", "stock_code", "description", "customer_id")

# Date layouts accepted besides ISO timestamps (TRY_CAST handles those).
DATE_FORMATS = [
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
    "%m/%d/%Y %H:%M",
    "%m/%d/%Y",
    "%Y/%m/%d",
    "%d.%m.%Y",
]

_SALES_COLUMNS = (
    "invoice, stock_code, description, quantity, invoice_date, price, customer_id, country, revenue"
)

# DuckDB list literal of accepted date formats (single-quoted strings).
DATE_FORMAT_SQL = "[" + ", ".join("'" + f.replace("'", "''") + "'" for f in DATE_FORMATS) + "]"


class DatasetError(ValueError):
    """A user-facing upload or mapping problem. `status` is the HTTP status to return."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def upload_dir() -> Path:
    """Directory holding dataset DuckDB files (env REALITYFORK_UPLOAD_DIR wins)."""
    env = os.environ.get("REALITYFORK_UPLOAD_DIR")
    return Path(env) if env else Path(UPLOAD_DIR)


def _quoted(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def save_upload(stream: BinaryIO, max_bytes: int = MAX_BYTES) -> tuple[Path, int]:
    """Stream the upload to a temp CSV, refusing files above `max_bytes`."""
    tmp_dir = upload_dir()
    tmp_dir.mkdir(parents=True, exist_ok=True)
    fd, raw_name = tempfile.mkstemp(suffix=".csv", prefix="rf-upload-", dir=str(tmp_dir))
    tmp_csv = Path(raw_name)
    total = 0
    try:
        with os.fdopen(fd, "wb") as out:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise DatasetError(
                        f"CSV is larger than the {max_bytes // (1024 * 1024)} MB limit", status=413
                    )
                out.write(chunk)
    except Exception:
        tmp_csv.unlink(missing_ok=True)
        raise
    return tmp_csv, total


def validate_csv(csv_path: Path) -> list[str]:
    """Check the file is a well-formed CSV with a header; return the header columns.

    Rejects: empty files, a header row only, rows with a different field count
    than the header, and unclosed quotes (csv strict mode).
    """
    try:
        with open(csv_path, newline="", encoding="utf-8-sig", errors="strict") as fh:
            reader = csv.reader(fh, strict=True)
            header = next(reader, None)
            if header is None:
                raise DatasetError("CSV is empty: no header row")
            header = [h.strip() for h in header]
            if not any(header):
                raise DatasetError("CSV header row is blank")
            data_rows = 0
            for lineno, row in enumerate(reader, start=2):
                if not row:
                    continue
                if len(row) != len(header):
                    raise DatasetError(
                        f"malformed CSV: line {lineno} has {len(row)} fields, "
                        f"the header has {len(header)}"
                    )
                data_rows += 1
            if data_rows == 0:
                raise DatasetError("CSV has a header row but no data rows")
    except DatasetError:
        csv_path.unlink(missing_ok=True)
        raise
    except UnicodeDecodeError as exc:
        csv_path.unlink(missing_ok=True)
        raise DatasetError(f"CSV is not valid UTF-8 text: {exc}") from exc
    except csv.Error as exc:
        csv_path.unlink(missing_ok=True)
        raise DatasetError(f"malformed CSV: {exc}") from exc
    except OSError as exc:
        csv_path.unlink(missing_ok=True)
        raise DatasetError(f"could not read the CSV: {exc}") from exc
    if len(set(header)) != len(header):
        dupes = sorted({h for h in header if header.count(h) > 1})
        raise DatasetError(f"CSV has duplicate column names: {', '.join(dupes)}")
    return header


def validate_mapping(mapping: Any, header: list[str]) -> dict[str, Any]:
    """Validate the column mapping against the CSV header; return it normalized."""
    if not isinstance(mapping, dict):
        raise DatasetError("mapping must be a JSON object")
    cols = {c for c in header if c}

    def pick(key: str) -> str | None:
        value = mapping.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        if not isinstance(value, str):
            raise DatasetError(f"mapping field {key!r} must be a column name string")
        value = value.strip()
        if value not in cols:
            raise DatasetError(
                f"mapping field {key!r} names column {value!r} which is not in the CSV; "
                f"available columns: {', '.join(header)}"
            )
        return value

    date_col = pick("date")
    if date_col is None:
        raise DatasetError("mapping must name a date column")
    revenue_col = pick("revenue")
    quantity_col = pick("quantity")
    price_col = pick("price")
    if revenue_col is None and (quantity_col is None or price_col is None):
        raise DatasetError(
            "mapping must provide a revenue column, or both a quantity and a price column"
        )

    dims_raw = mapping.get("dimensions")
    if not isinstance(dims_raw, dict) or not dims_raw:
        raise DatasetError("mapping must provide 1 to 3 dimension columns as a JSON object")
    if len(dims_raw) > 3:
        raise DatasetError(f"at most 3 dimension columns are allowed, got {len(dims_raw)}")
    dims: dict[str, str] = {}
    for dim, src in dims_raw.items():
        if dim not in TARGET_DIMS:
            raise DatasetError(
                f"dimension key {dim!r} is not one of {', '.join(TARGET_DIMS)}"
            )
        if not isinstance(src, str) or not src.strip():
            raise DatasetError(f"dimension {dim!r} must name a source column")
        src = src.strip()
        if src not in cols:
            raise DatasetError(
                f"dimension {dim!r} names column {src!r} which is not in the CSV; "
                f"available columns: {', '.join(header)}"
            )
        dims[dim] = src

    roles = [c for c in (date_col, revenue_col, quantity_col, price_col) if c] + list(dims.values())
    if len(set(roles)) != len(roles):
        raise DatasetError("mapping reuses one column for two roles")

    return {
        "date": date_col,
        "revenue": revenue_col,
        "quantity": quantity_col,
        "price": price_col,
        "dimensions": dims,
    }


def _select_expr(mapping: dict[str, Any]) -> str:
    dims = mapping["dimensions"]
    parts = [
        "CAST(NULL AS VARCHAR) AS invoice",
        f"NULLIF(TRIM(CAST({_quoted(dims['stock_code'])} AS VARCHAR)), '') AS stock_code"
        if "stock_code" in dims
        else "CAST(NULL AS VARCHAR) AS stock_code",
        f"NULLIF(TRIM(CAST({_quoted(dims['description'])} AS VARCHAR)), '') AS description"
        if "description" in dims
        else "CAST(NULL AS VARCHAR) AS description",
        "CAST(TRY_CAST("
        + _quoted(mapping["quantity"])
        + " AS DOUBLE) AS INTEGER) AS quantity"
        if mapping["quantity"]
        else "CAST(NULL AS INTEGER) AS quantity",
        f"COALESCE(TRY_CAST(TRIM(CAST({_quoted(mapping['date'])} AS VARCHAR)) AS TIMESTAMP), "
        f"TRY_STRPTIME(TRIM(CAST({_quoted(mapping['date'])} AS VARCHAR)), "
        f"{DATE_FORMAT_SQL})) AS invoice_date",
        "TRY_CAST(" + _quoted(mapping["price"]) + " AS DOUBLE) AS price"
        if mapping["price"]
        else "CAST(NULL AS DOUBLE) AS price",
        f"TRY_CAST(TRIM(CAST({_quoted(dims['customer_id'])} AS VARCHAR)) AS BIGINT) AS customer_id"
        if "customer_id" in dims
        else "CAST(NULL AS BIGINT) AS customer_id",
        f"NULLIF(TRIM(CAST({_quoted(dims['country'])} AS VARCHAR)), '') AS country"
        if "country" in dims
        else "CAST(NULL AS VARCHAR) AS country",
        _revenue_expr(mapping),
    ]
    return ",\n        ".join(parts)


def _revenue_expr(mapping: dict[str, Any]) -> str:
    if mapping["revenue"]:
        return f"TRY_CAST({_quoted(mapping['revenue'])} AS DOUBLE) AS revenue"
    qty = f"TRY_CAST({_quoted(mapping['quantity'])} AS DOUBLE)"
    price = f"TRY_CAST({_quoted(mapping['price'])} AS DOUBLE)"
    return f"({qty} * {price}) AS revenue"


def create_dataset(csv_path: Path, mapping: dict[str, Any], dataset_id: str) -> dict[str, Any]:
    """Load a validated CSV into `data/uploads/<dataset_id>.duckdb` as table `sales`.

    Returns {dataset_id, rows, date_range, dimensions}. Raises DatasetError with a
    clear message when the data does not parse (bad dates, non-numeric values, ...).
    """
    header = validate_csv(csv_path)
    norm = validate_mapping(mapping, header)

    db_path = upload_dir() / f"{dataset_id}.duckdb"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.unlink(missing_ok=True)
    con = duckdb.connect(str(db_path))
    try:
        con.execute("DROP TABLE IF EXISTS sales")
        con.execute(
            f"""
            CREATE TABLE sales AS
            SELECT {_SALES_COLUMNS}
            FROM (
                SELECT {_select_expr(norm)}
                FROM read_csv(?, header=true, all_varchar=true)
            )
            WHERE invoice_date IS NOT NULL
            """,
            [csv_path.as_posix()],
        )
        rows, dmin, dmax, n_value = con.execute(
            "SELECT COUNT(*), MIN(invoice_date), MAX(invoice_date), COUNT(revenue) FROM sales"
        ).fetchone()
        if rows == 0:
            raise DatasetError(
                f"no row has a parseable date in the date column {norm['date']!r}"
            )
        if n_value == 0:
            value = norm["revenue"] or f"{norm['quantity']} * {norm['price']}"
            raise DatasetError(f"value column {value!r} has no numeric values")
        date_range = (
            [dmin.isoformat(sep=" ", timespec="seconds")[:10], dmax.isoformat(sep=" ", timespec="seconds")[:10]]
            if dmin is not None and dmax is not None
            else None
        )
        info = {
            "dataset_id": dataset_id,
            "rows": int(rows),
            "date_range": date_range,
            "dimensions": list(norm["dimensions"].keys()),
        }
        meta_path = upload_dir() / f"{dataset_id}.json"
        meta_path.write_text(json.dumps(info), encoding="utf-8")
    except Exception:
        con.close()
        db_path.unlink(missing_ok=True)
        (upload_dir() / f"{dataset_id}.json").unlink(missing_ok=True)
        raise
    finally:
        csv_path.unlink(missing_ok=True)
    con.close()
    return info


def new_dataset_id() -> str:
    return uuid.uuid4().hex[:12]


def dataset_paths(dataset_id: str) -> tuple[Path, Path]:
    """Return (duckdb path, metadata path) for a dataset id, or raise DatasetError."""
    if not isinstance(dataset_id, str) or not dataset_id or len(dataset_id) > 32:
        raise DatasetError(f"unknown dataset_id: {dataset_id!r}", status=404)
    safe = "".join(ch for ch in dataset_id if ch.isalnum())
    if safe != dataset_id:
        raise DatasetError(f"unknown dataset_id: {dataset_id!r}", status=404)
    base = upload_dir()
    db_path = base / f"{safe}.duckdb"
    meta_path = base / f"{safe}.json"
    if not db_path.exists() or not meta_path.exists():
        raise DatasetError(f"unknown dataset_id: {dataset_id!r}", status=404)
    return db_path, meta_path


def load_dataset(dataset_id: str) -> dict[str, Any]:
    """Return the stored metadata for a dataset, or raise DatasetError (404)."""
    _db_path, meta_path = dataset_paths(dataset_id)
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DatasetError(f"dataset metadata unreadable: {exc}", status=404) from exc
    if not isinstance(meta, dict) or "dataset_id" not in meta:
        raise DatasetError("dataset metadata is invalid", status=404)
    return meta


def open_dataset_readonly(dataset_id: str) -> duckdb.DuckDBPyConnection:
    """Open a dataset DuckDB read-only; the caller closes it."""
    db_path, _meta = dataset_paths(dataset_id)
    return duckdb.connect(str(db_path), read_only=True)


def remove_dataset(dataset_id: str) -> None:
    """Drop a dataset's files (used by tests to clean up)."""
    try:
        db_path, meta_path = dataset_paths(dataset_id)
    except DatasetError:
        return
    db_path.unlink(missing_ok=True)
    meta_path.unlink(missing_ok=True)
    shutil.rmtree(upload_dir() / f"{dataset_id}.tmp", ignore_errors=True)
