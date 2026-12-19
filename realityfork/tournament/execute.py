from __future__ import annotations

import datetime as _dt
import threading
from decimal import Decimal
from typing import Any

import duckdb
import sqlglot
from sqlglot import exp

ROW_CAP = 200
TIMEOUT_S = 5.0
ALLOWED_TABLES = {"sales"}

_FORBIDDEN_NODES = tuple(
    t
    for t in (
        getattr(exp, n, None)
        for n in (
            "Insert", "Update", "Delete", "Drop", "Create", "Alter", "Command",
            "Pragma", "Attach", "Detach", "Copy", "Export", "Load", "Install",
            "Set", "Transaction", "Commit", "Rollback", "Use", "Grant", "Revoke",
            "Merge", "TruncateTable", "Call", "Analyze", "Describe",
        )
    )
    if t is not None
)

_FORBIDDEN_FUNCS = {
    "read_csv", "read_csv_auto", "read_json", "read_json_auto", "read_parquet",
    "read_text", "read_blob", "glob", "sniff_csv", "parquet_scan", "parquet_metadata",
    "sqlite_scan", "postgres_scan", "mysql_scan", "http_get", "http_post",
    "current_setting", "getenv", "duckdb_settings", "duckdb_databases",
    "duckdb_tables", "duckdb_columns", "pragma_version", "pragma_database_list",
    "which_secret", "load_aws_credentials",
}


class UnsafeSQL(ValueError):
    pass


class QueryError(RuntimeError):
    pass


def validate_sql(sql: str) -> str:
    """Return a normalized single SELECT statement on the allowlisted tables, or raise UnsafeSQL."""
    if not isinstance(sql, str) or not sql.strip():
        raise UnsafeSQL("empty SQL")
    text = sql.strip()
    if ";" in text.rstrip(";"):
        raise UnsafeSQL("multiple statements are not allowed")
    try:
        stmts = sqlglot.parse(text, read="duckdb")
    except Exception as e:  # noqa: BLE001
        raise UnsafeSQL(f"parse error: {e}") from e
    stmts = [s for s in stmts if s is not None]
    if len(stmts) != 1:
        raise UnsafeSQL("exactly one statement is required")
    root = stmts[0]
    if not isinstance(root, (exp.Select, exp.Union, exp.Subquery)):
        raise UnsafeSQL(f"only SELECT statements are allowed, got {type(root).__name__}")
    for node in root.walk():
        if isinstance(node, _FORBIDDEN_NODES):
            raise UnsafeSQL(f"forbidden statement node: {type(node).__name__}")
        if isinstance(node, exp.Anonymous):
            if node.name.lower() in _FORBIDDEN_FUNCS:
                raise UnsafeSQL(f"forbidden function: {node.name}")
        if isinstance(node, exp.Func):
            fname = (node.sql_name() or "").lower()
            if fname in _FORBIDDEN_FUNCS or fname.startswith("read_"):
                raise UnsafeSQL(f"forbidden function: {fname}")
    cte_names: set[str] = set()
    for cte in root.find_all(exp.CTE):
        alias = cte.alias
        if alias:
            cte_names.add(alias.lower())
    for table in root.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            raise UnsafeSQL("table functions and file references are not allowed")
        name = table.name.lower()
        if table.db or table.catalog:
            raise UnsafeSQL(f"qualified table reference not allowed: {table.sql()}")
        if name not in ALLOWED_TABLES and name not in cte_names:
            raise UnsafeSQL(f"table not in allowlist: {name}")
    return root.sql(dialect="duckdb")


def open_readonly(con: duckdb.DuckDBPyConnection) -> tuple[duckdb.DuckDBPyConnection, bool]:
    """Open a read-only connection to the same database file. Returns (conn, should_close)."""
    try:
        rows = con.execute("PRAGMA database_list").fetchall()
    except Exception:  # noqa: BLE001
        rows = []
    for row in rows:
        if len(row) >= 3 and row[1] == "main" and row[2]:
            path = row[2]
            if not path.startswith(":memory:"):
                try:
                    ro = duckdb.connect(path, read_only=True)
                    return ro, True
                except duckdb.ConnectionException:
                    # DuckDB refuses a read-only handle beside a live read-write handle.
                    # Fall back to the caller's connection; validate_sql still guarantees
                    # SELECT-only access to the allowlisted table.
                    return con, False
    return con, False


def _jsonable(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (_dt.datetime, _dt.date, _dt.time)):
        return v.isoformat()
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
        return None
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    return v


_cursor_lock = threading.Lock()


def execute_query(
    con: duckdb.DuckDBPyConnection,
    sql: str,
    row_cap: int = ROW_CAP,
    timeout_s: float = TIMEOUT_S,
) -> list[dict[str, Any]]:
    """Validate and run one read-only query, returning at most row_cap rows as dicts."""
    safe = validate_sql(sql)
    wrapped = f"SELECT * FROM ({safe}) AS _rf LIMIT {int(row_cap)}"
    with _cursor_lock:
        cur = con.cursor()
    timed_out = threading.Event()

    def _interrupt() -> None:
        timed_out.set()
        try:
            cur.interrupt()
        except Exception:  # noqa: BLE001
            pass

    timer = threading.Timer(timeout_s, _interrupt)
    timer.daemon = True
    timer.start()
    try:
        rel = cur.execute(wrapped)
        cols = [d[0] for d in rel.description] if rel.description else []
        raw = rel.fetchall()
    except Exception as e:  # noqa: BLE001
        if timed_out.is_set():
            raise QueryError(f"query timed out after {timeout_s}s") from e
        raise QueryError(str(e).strip()) from e
    finally:
        timer.cancel()
        try:
            cur.close()
        except Exception:  # noqa: BLE001
            pass
    return [{cols[i]: _jsonable(row[i]) for i in range(len(cols))} for row in raw]
