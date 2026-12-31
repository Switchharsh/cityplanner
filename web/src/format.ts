// Number and text formatting. Every value comes from a data file; these helpers only
// choose units and rounding. Missing values read "not available yet".

export const NOT_AVAILABLE = "not available yet";

const nf = (digits: number) =>
  new Intl.NumberFormat("en-GB", { minimumFractionDigits: digits, maximumFractionDigits: digits });

function ok(v: number | null | undefined): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

export function minutes(v: number | null | undefined, digits = 1): string {
  return ok(v) ? `${nf(digits).format(v)} min` : NOT_AVAILABLE;
}

export function percent(share: number | null | undefined, digits = 1): string {
  return ok(share) ? `${nf(digits).format(share * 100)}%` : NOT_AVAILABLE;
}

export function km(v: number | null | undefined, digits = 0): string {
  return ok(v) ? `${nf(digits).format(v)} km` : NOT_AVAILABLE;
}

export function costUnits(v: number | null | undefined): string {
  return ok(v) ? `${nf(1).format(v)} units` : NOT_AVAILABLE;
}

export function integer(v: number | null | undefined): string {
  return ok(v) ? nf(0).format(Math.round(v)) : NOT_AVAILABLE;
}

export function people(v: number | null | undefined): string {
  return ok(v) ? `${integer(v)} residents` : NOT_AVAILABLE;
}

/** Signed difference, e.g. "−0.3 min", for "evolved vs real" style deltas. */
export function signed(v: number | null | undefined, unit: string, digits = 1): string {
  if (!ok(v)) return NOT_AVAILABLE;
  const rounded = Number(Math.abs(v).toFixed(digits));
  const sign = rounded === 0 ? "±" : v < 0 ? "−" : "+";
  return `${sign}${nf(digits).format(rounded)}${unit}`;
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return NOT_AVAILABLE;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return NOT_AVAILABLE;
  return `${d.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

/** Name of a station that may have none (evolved stations are unnamed). */
export function stationName(name: string | null | undefined, id: number | string): string {
  const n = name?.trim();
  return n ? n : `Unnamed station ${id}`;
}
