#!/usr/bin/env bash
# One command demo: ensure data, inject incidents, start API (8789) and web (5173).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

API_PORT="${REALITYFORK_API_PORT:-8789}"
WEB_PORT="${REALITYFORK_WEB_PORT:-5173}"
PY="$ROOT/.venv/bin/python"
XLSX="$ROOT/data/raw/online_retail_II.xlsx"
ZIP_URL="https://archive.ics.uci.edu/static/public/502/online+retail+ii.zip"

if [ ! -f "$XLSX" ]; then
  echo "[demo-all] downloading Online Retail II"
  mkdir -p "$ROOT/data/raw"
  TMP="$(mktemp -d)"
  curl -fsSL "$ZIP_URL" -o "$TMP/online_retail_ii.zip"
  unzip -qo "$TMP/online_retail_ii.zip" -d "$TMP"
  FOUND="$(find "$TMP" -iname 'online_retail_II.xlsx' | head -1)"
  [ -n "$FOUND" ] || { echo "[demo-all] online_retail_II.xlsx missing from archive" >&2; exit 1; }
  mv "$FOUND" "$XLSX"
  rm -rf "$TMP"
fi

echo "[demo-all] loading data/retail.duckdb"
"$PY" -c "from realityfork.data.loader import load_retail; con = load_retail('data/retail.duckdb'); print(con.execute('select count(*) from sales').fetchone()[0], 'rows'); con.close()"

echo "[demo-all] injecting incidents into data/injected.duckdb"
"$PY" -m realityfork.data.inject

API_LOG="$ROOT/data/demo-api.log"
echo "[demo-all] starting API on http://127.0.0.1:$API_PORT"
"$ROOT/.venv/bin/uvicorn" realityfork.api.app:app --host 127.0.0.1 --port "$API_PORT" >"$API_LOG" 2>&1 &
API_PID=$!
cleanup() { kill "$API_PID" 2>/dev/null || true; }
trap cleanup EXIT INT TERM

for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:$API_PORT/api/health" >/dev/null 2>&1; then break; fi
  kill -0 "$API_PID" 2>/dev/null || { echo "[demo-all] API exited; see $API_LOG" >&2; cat "$API_LOG" >&2; exit 1; }
  sleep 0.5
done
curl -fsS "http://127.0.0.1:$API_PORT/api/health" >/dev/null || { echo "[demo-all] API did not become healthy" >&2; exit 1; }

echo "[demo-all] starting web on http://127.0.0.1:$WEB_PORT (API proxy -> $API_PORT)"
cd "$ROOT/web"
VITE_PROXY_TARGET="http://127.0.0.1:$API_PORT" REALITYFORK_API_PORT="$API_PORT" npm run dev -- --host 127.0.0.1 --port "$WEB_PORT"
