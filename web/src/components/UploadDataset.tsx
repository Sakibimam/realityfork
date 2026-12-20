import { useMemo, useRef, useState } from "react";
import { uploadDataset } from "../api";
import type { DatasetInfo, DatasetMapping } from "../api";

type Props = {
  onSelectDataset: (datasetId: string | null) => void;
};

type ColumnInfo = {
  name: string;
  kind: "date" | "number" | "text";
  distinct: number;
};

type Preview = {
  columns: ColumnInfo[];
  rows: string[][];
  totalSampled: number;
};

const TARGET_DIMS: { key: string; label: string; hint: RegExp }[] = [
  { key: "country", label: "Country / market", hint: /countr|region|market|geo|territor/i },
  { key: "stock_code", label: "Stock code / SKU", hint: /sku|stock|product|item|code/i },
  { key: "description", label: "Description / name", hint: /desc|name|title|label/i },
  { key: "customer_id", label: "Customer id", hint: /customer|client|user|account|buyer/i },
];

const DATE_HINT = /date|day|time|timestamp/i;
const REVENUE_HINT = /revenue|amount|total|sales|value|turnover|net/i;
const QUANTITY_HINT = /qty|quantity|units|count|sold/i;
const PRICE_HINT = /price|unit.?price|rate|cost/i;

function parseCsv(text: string, maxRows: number): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let inQuotes = false;
  let complete = true;
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          field += '"';
          i += 1;
        } else {
          inQuotes = false;
        }
      } else {
        field += ch;
      }
      continue;
    }
    if (ch === '"') {
      inQuotes = true;
    } else if (ch === ",") {
      row.push(field);
      field = "";
    } else if (ch === "\n" || ch === "\r") {
      if (ch === "\r" && text[i + 1] === "\n") i += 1;
      row.push(field);
      field = "";
      if (row.length > 1 || row[0].trim() !== "") rows.push(row);
      row = [];
      if (rows.length > maxRows) break;
    } else {
      field += ch;
    }
  }
  if (inQuotes) complete = false;
  if (complete && (field !== "" || row.length > 0)) {
    row.push(field);
    if (row.length > 1 || row[0].trim() !== "") rows.push(row);
  }
  return rows;
}

function looksNumeric(v: string): boolean {
  return /^-?\d+(\.\d+)?$/.test(v.trim());
}

function looksDate(v: string): boolean {
  const s = v.trim();
  if (!s) return false;
  if (/^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?$/.test(s)) return true;
  if (/^\d{1,2}[/.]\d{1,2}[/.]\d{2,4}( \d{1,2}:\d{2}(:\d{2})?)?$/.test(s)) return true;
  return false;
}

function analyze(rows: string[][]): Preview {
  const header = (rows[0] ?? []).map((h) => h.trim());
  const body = rows.slice(1, 101);
  const columns: ColumnInfo[] = header.map((name, idx) => {
    const values = body.map((r) => (r[idx] ?? "").trim()).filter((v) => v !== "");
    const n = values.length;
    const numeric = n > 0 && values.filter(looksNumeric).length / n >= 0.8;
    const date = n > 0 && values.filter(looksDate).length / n >= 0.8;
    const kind: ColumnInfo["kind"] = date ? "date" : numeric ? "number" : "text";
    return { name, kind, distinct: new Set(values).size };
  });
  return { columns, rows: rows.slice(1, 6), totalSampled: body.length };
}

function suggest(preview: Preview): {
  date: string;
  mode: "revenue" | "pair";
  revenue: string;
  quantity: string;
  price: string;
  dims: Record<string, string>;
} {
  const cols = preview.columns;
  const dateCol =
    cols.find((c) => c.kind === "date" && DATE_HINT.test(c.name))?.name ??
    cols.find((c) => c.kind === "date")?.name ??
    "";
  const revenueCol =
    cols.find((c) => c.kind === "number" && REVENUE_HINT.test(c.name))?.name ?? "";
  const quantityCol =
    cols.find((c) => c.kind === "number" && QUANTITY_HINT.test(c.name))?.name ?? "";
  const priceCol = cols.find((c) => c.kind === "number" && PRICE_HINT.test(c.name))?.name ?? "";
  const usePair = !revenueCol && quantityCol !== "" && priceCol !== "";

  const dims: Record<string, string> = {};
  const used = new Set<string>([dateCol, revenueCol, quantityCol, priceCol].filter(Boolean));
  for (const target of TARGET_DIMS) {
    const match = cols.find(
      (c) => !used.has(c.name) && c.kind !== "date" && target.hint.test(c.name)
    );
    if (match && Object.keys(dims).length < 3) {
      dims[target.key] = match.name;
      used.add(match.name);
    }
  }
  if (Object.keys(dims).length === 0) {
    for (const c of cols) {
      if (used.has(c.name) || c.kind === "date") continue;
      if (c.kind === "text" && c.distinct <= 50) {
        dims.country = c.name;
        break;
      }
    }
    if (Object.keys(dims).length === 0) {
      const fallback = cols.find((c) => !used.has(c.name) && c.kind !== "date");
      if (fallback) dims.country = fallback.name;
    }
  }
  return {
    date: dateCol,
    mode: usePair ? "pair" : "revenue",
    revenue: revenueCol,
    quantity: quantityCol,
    price: priceCol,
    dims,
  };
}

export function UploadDataset({ onSelectDataset }: Props) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [fileName, setFileName] = useState<string | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [dateCol, setDateCol] = useState("");
  const [mode, setMode] = useState<"revenue" | "pair">("revenue");
  const [revenueCol, setRevenueCol] = useState("");
  const [quantityCol, setQuantityCol] = useState("");
  const [priceCol, setPriceCol] = useState("");
  const [dims, setDims] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<DatasetInfo | null>(null);

  const columnNames = useMemo(() => preview?.columns.map((c) => c.name) ?? [], [preview]);
  const activeDims = Object.entries(dims).filter(([, src]) => src !== "");
  const mappingValid =
    !!dateCol &&
    (mode === "revenue" ? !!revenueCol : !!quantityCol && !!priceCol) &&
    activeDims.length >= 1 &&
    activeDims.length <= 3;

  const reset = () => {
    setFileName(null);
    setFile(null);
    setPreview(null);
    setDateCol("");
    setMode("revenue");
    setRevenueCol("");
    setQuantityCol("");
    setPriceCol("");
    setDims({});
    if (inputRef.current) inputRef.current.value = "";
  };

  const pickFile = async (picked: File | null) => {
    if (!picked) return;
    setInfo(null);
    try {
      const head = await picked.slice(0, 256 * 1024).text();
      const rows = parseCsv(head, 101);
      if (rows.length < 2) {
        reset();
        setError("That file has no data rows. Pick a CSV with a header and at least one row.");
        return;
      }
      const p = analyze(rows);
      if (p.columns.length < 3) {
        reset();
        setError("That CSV needs at least a date column, a value column and a dimension column.");
        return;
      }
      const s = suggest(p);
      setError(null);
      setFile(picked);
      setFileName(picked.name);
      setPreview(p);
      setDateCol(s.date);
      setMode(s.mode);
      setRevenueCol(s.revenue);
      setQuantityCol(s.quantity);
      setPriceCol(s.price);
      setDims(s.dims);
    } catch (e) {
      reset();
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const submit = async () => {
    if (!file || !mappingValid || busy) return;
    const mapping: DatasetMapping = {
      date: dateCol,
      dimensions: Object.fromEntries(activeDims),
    };
    if (mode === "revenue") {
      mapping.revenue = revenueCol;
    } else {
      mapping.quantity = quantityCol;
      mapping.price = priceCol;
    }
    setBusy(true);
    setError(null);
    try {
      const result = await uploadDataset(file, mapping);
      setInfo(result);
      setPreview(null);
      if (inputRef.current) inputRef.current.value = "";
      onSelectDataset(result.dataset_id);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const useDefault = () => {
    setInfo(null);
    setError(null);
    reset();
    onSelectDataset(null);
  };

  return (
    <div className="upload">
      <div className="upload-bar">
        <input
          ref={inputRef}
          id="rf-upload-input"
          className="sr-only"
          type="file"
          accept=".csv,text/csv"
          onChange={(e) => void pickFile(e.target.files?.[0] ?? null)}
        />
        <button
          type="button"
          className="btn ghost"
          onClick={() => inputRef.current?.click()}
          disabled={busy}
        >
          Use your own CSV
        </button>
        {info && (
          <span className="upload-active">
            <span className="meta-chip">
              {info.rows.toLocaleString()} rows
              {info.date_range ? `, ${info.date_range[0]} to ${info.date_range[1]}` : ""}
            </span>
            <button type="button" className="btn ghost" onClick={useDefault} disabled={busy}>
              Back to default dataset
            </button>
          </span>
        )}
      </div>

      {error && (
        <div className="alert upload-alert" role="alert">
          <div>
            <strong>Upload failed.</strong> {error}
          </div>
        </div>
      )}

      {preview && file && (
        <div className="upload-mapping">
          <div className="upload-file-row">
            <span className="upload-file-name">{fileName}</span>
            <span className="upload-file-meta">
              first {preview.totalSampled} rows scanned for column suggestions
            </span>
            <button
              type="button"
              className="btn ghost"
              onClick={() => {
                setError(null);
                reset();
              }}
              disabled={busy}
            >
              Choose another file
            </button>          </div>

          <div className="upload-preview-wrap">
            <table className="upload-preview">
              <thead>
                <tr>
                  {preview.columns.map((c) => (
                    <th key={c.name}>
                      {c.name}
                      <span className={`col-kind col-${c.kind}`}>{c.kind}</span>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {preview.rows.map((r, i) => (
                  <tr key={i}>
                    {preview.columns.map((c, j) => (
                      <td key={c.name}>{r[j] ?? ""}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="upload-fields">
            <label className="upload-field">
              <span className="meter-label">Date column</span>
              <select value={dateCol} onChange={(e) => setDateCol(e.target.value)} disabled={busy}>
                <option value="">Select a column</option>
                {columnNames.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </label>

            <div className="upload-field">
              <span className="meter-label">Value</span>
              <div className="upload-mode">
                <label>
                  <input
                    type="radio"
                    name="rf-value-mode"
                    checked={mode === "revenue"}
                    onChange={() => setMode("revenue")}
                    disabled={busy}
                  />
                  Revenue column
                </label>
                <label>
                  <input
                    type="radio"
                    name="rf-value-mode"
                    checked={mode === "pair"}
                    onChange={() => setMode("pair")}
                    disabled={busy}
                  />
                  Quantity x Price
                </label>
              </div>
              {mode === "revenue" ? (
                <select value={revenueCol} onChange={(e) => setRevenueCol(e.target.value)} disabled={busy}>
                  <option value="">Select a column</option>
                  {columnNames.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              ) : (
                <div className="upload-pair">
                  <select
                    value={quantityCol}
                    onChange={(e) => setQuantityCol(e.target.value)}
                    disabled={busy}
                    aria-label="Quantity column"
                  >
                    <option value="">Quantity column</option>
                    {columnNames.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                  <span className="upload-times">x</span>
                  <select
                    value={priceCol}
                    onChange={(e) => setPriceCol(e.target.value)}
                    disabled={busy}
                    aria-label="Price column"
                  >
                    <option value="">Price column</option>
                    {columnNames.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </div>
              )}
            </div>
          </div>

          <div className="upload-dims">
            <span className="meter-label">Dimension columns (1 to 3)</span>
            <div className="upload-dim-grid">
              {TARGET_DIMS.map((target) => (
                <label key={target.key} className="upload-field">
                  <span className="upload-dim-label">{target.label}</span>
                  <select
                    value={dims[target.key] ?? ""}
                    onChange={(e) => setDims((cur) => ({ ...cur, [target.key]: e.target.value }))}
                    disabled={busy}
                  >
                    <option value="">Not used</option>
                    {columnNames.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </label>
              ))}
            </div>
            <p className="upload-hint">
              {activeDims.length === 0
                ? "Map at least one dimension column to detect anomalies by."
                : activeDims.length > 3
                  ? "Use at most three dimension columns."
                  : `${activeDims.length} dimension${activeDims.length === 1 ? "" : "s"} mapped.`}
            </p>
          </div>

          <div className="upload-actions">
            <button
              type="button"
              className="btn primary"
              onClick={() => void submit()}
              disabled={!mappingValid || busy}
            >
              {busy ? "Loading CSV" : "Load dataset"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
