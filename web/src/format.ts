export function fmtNumber(v: unknown): string {
  if (typeof v !== "number" || !Number.isFinite(v)) return String(v ?? "");
  const abs = Math.abs(v);
  if (abs >= 1_000_000) return new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(v);
  if (abs >= 100) return new Intl.NumberFormat("en", { maximumFractionDigits: 0 }).format(v);
  return new Intl.NumberFormat("en", { maximumFractionDigits: 2 }).format(v);
}

export function fmtMoney(v: number): string {
  const abs = Math.abs(v);
  if (abs >= 100) return new Intl.NumberFormat("en", { maximumFractionDigits: 0 }).format(v);
  if (abs >= 1) return v.toFixed(2);
  return v.toFixed(2);
}

export function fmtClock(seconds: number): string {
  const s = Math.max(0, seconds);
  const m = Math.floor(s / 60);
  const sec = s - m * 60;
  return `${String(m).padStart(2, "0")}:${sec.toFixed(1).padStart(4, "0")}`;
}

export function fmtCost(v: number): string {
  if (v === 0) return "$0.00";
  if (v < 1) return `$${v.toFixed(4)}`;
  return `$${v.toFixed(2)}`;
}

export function fmtTokens(v: number): string {
  return new Intl.NumberFormat("en").format(v);
}

export function fmtCell(v: unknown): string {
  if (v == null) return "null";
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : v.toFixed(2);
  if (typeof v === "boolean") return v ? "true" : "false";
  return String(v);
}

export function fmtExpect(e: unknown): string {
  if (e == null) return "not specified";
  if (typeof e === "string") return e;
  if (typeof e === "object") {
    const o = e as Record<string, unknown>;
    if (o.op != null && o.value != null) return `${String(o.op)} ${fmtCell(o.value)}${o.kind ? ` (${String(o.kind)})` : ""}`;
  }
  return JSON.stringify(e);
}
