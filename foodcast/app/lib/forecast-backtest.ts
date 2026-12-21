/** Read-only display contract for the checked-in historical replay, not live issue history. */
export const BACKTEST_SOURCE = {
  kind: "archived_replay",
  horizon: "daily",
  lead: 1,
  contractId: "historical_archived_daily14_leads1_to7",
  modelId: "20261001T025925Z_0661960a:incumbent_served",
} as const;

export const BACKTEST_IDENTITY_FIELDS = ["category", "name", "variant", "origin", "unit"] as const;
export type BacktestProduct = Record<(typeof BACKTEST_IDENTITY_FIELDS)[number], string>;
export type BacktestPoint = {
  targetDate: string;
  asOf: string;
  latestFeatureDate: string;
  actual: number;
  predicted: number;
};
type ArchivedRow = { identity: string; point: BacktestPoint };
const MILLIS_PER_DAY = 86_400_000;
const ARCHIVE_CUTOFF = "2026-10-06";

function day(value: string): number {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return NaN;
  const offset = Date.parse(`${value}T00:00:00Z`);
  return Number.isFinite(offset) && new Date(offset).toISOString().slice(0, 10) === value ? offset : NaN;
}

function validPoint(point: BacktestPoint): boolean {
  const target = day(point.targetDate), origin = day(point.asOf), features = day(point.latestFeatureDate);
  return target - origin === MILLIS_PER_DAY && features <= origin && point.targetDate < ARCHIVE_CUTOFF
    && Number.isFinite(point.actual) && point.actual > 0 && Number.isFinite(point.predicted) && point.predicted > 0;
}

/** Unknown units are not evidence that two series use the same unit. */
function exactIdentity(parts: readonly string[]): string | null {
  return parts.length === BACKTEST_IDENTITY_FIELDS.length
    && parts.every(part => part.length > 0 && part.length <= 128 && !part.includes("|"))
    && parts[4].toLowerCase() !== "unknown"
    ? parts.join("||") : null;
}

export function backtestLookup(product: BacktestProduct): { identity: string; url: string } | null {
  const fields = BACKTEST_IDENTITY_FIELDS.map(field => product[field]?.trim()
    || (field === "variant" ? "Standard" : field === "origin" ? "Unknown" : ""));
  const identity = exactIdentity(fields);
  if (!identity) return null;
  const query = new URLSearchParams(BACKTEST_IDENTITY_FIELDS.map((field, i) => [field, fields[i]]));
  return { identity, url: `/api/forecast/backtest?${query}` };
}

export function backtestIdentityFromQuery(query: URLSearchParams): string | null {
  if (BACKTEST_IDENTITY_FIELDS.some(field => query.getAll(field).length !== 1)) return null;
  return exactIdentity(BACKTEST_IDENTITY_FIELDS.map(field => query.get(field)!.trim()));
}

/** Keep one fixed lead so each target's archived value has an unambiguous as-of date. */
export function archivedDailyBacktest(rows: string[][]): ArchivedRow[] {
  const [header, ...data] = rows;
  if (!header) return [];
  const columns = ["series", "horizon_name", "legacy_horizon_name", "lead", "forecast_origin",
    "target_start", "target_end", "latest_feature_date", "actual", "incumbent_served", "fallback"];
  if (columns.some(column => header.filter(value => value === column).length !== 1)) return [];
  const index = columns.map(column => header.indexOf(column));
  const indexed = new Map<string, ArchivedRow>();
  const ambiguous = new Set<string>();

  for (const row of data) {
    if (row.length !== header.length) continue;
    const [series, horizon, legacy, lead, asOf, targetDate, end, latestFeatureDate, actual, predicted, fallback] =
      index.map(i => row[i]);
    const identity = exactIdentity(series.split("||"));
    if (!identity || horizon !== "daily_7d" || legacy !== "daily_14d" || lead !== "1" || targetDate !== end) continue;
    if (day(targetDate) - day(asOf) !== MILLIS_PER_DAY) continue;
    const key = JSON.stringify([identity, targetDate]);
    // Neither source order nor a zero/missing duplicate may decide which vintage is shown.
    if (indexed.has(key) || ambiguous.has(key)) {
      indexed.delete(key);
      ambiguous.add(key);
      continue;
    }
    const point = { targetDate, asOf, latestFeatureDate, actual: Number(actual), predicted: Number(predicted) };
    if (fallback !== "False" || !validPoint(point)) {
      ambiguous.add(key);
      continue;
    }
    indexed.set(key, { identity, point });
  }
  return [...indexed.values()].sort((a, b) => a.point.targetDate.localeCompare(b.point.targetDate));
}

/** Verify the response's scope and provenance before giving any values to the chart. */
export function readBacktestPoints(payload: unknown, identity: string): BacktestPoint[] {
  if (typeof payload !== "object" || payload === null) return [];
  const record = payload as Record<string, unknown>;
  if (record.identity !== identity || Object.entries(BACKTEST_SOURCE).some(([key, value]) => record[key] !== value)
    || !Array.isArray(record.points)) return [];
  const validated: BacktestPoint[] = [];
  for (const candidate of record.points as unknown[]) {
    if (!candidate || typeof candidate !== "object") return [];
    const point = candidate as Partial<BacktestPoint>;
    if (typeof point.targetDate !== "string" || typeof point.asOf !== "string" || typeof point.latestFeatureDate !== "string"
      || typeof point.actual !== "number" || typeof point.predicted !== "number" || !validPoint(point as BacktestPoint)
      || (validated.length > 0 && validated[validated.length - 1].targetDate >= point.targetDate)) return [];
    validated.push({ targetDate: point.targetDate, asOf: point.asOf, latestFeatureDate: point.latestFeatureDate,
      actual: point.actual, predicted: point.predicted });
  }
  return validated;
}
