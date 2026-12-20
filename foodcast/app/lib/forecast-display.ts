import type { ForecastDataPoint, ForecastHorizon, Product } from "./data.ts";
import { manilaToday, rollingPeriods } from "./rolling-periods.ts";

export type RecordedPrice = { date: string; value: number };
export type ForecastDisplay = {
  status: "current" | "stale" | "unavailable" | "pending";
  recorded: RecordedPrice | null;
  issuedOrigin: string | null;
  points: ForecastDataPoint[];
};

type DisplayProduct = Pick<Product, "currentPrice" | "lastActualDate" | "forecastData"
  | "forecastSource" | "forecastOriginDate" | "forecastModelRunId" | "forecastAvailability">;

function isDate(value: string | undefined): value is string {
  if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const time = Date.parse(value + "T00:00:00Z");
  return Number.isFinite(time) && new Date(time).toISOString().slice(0, 10) === value;
}

function positive(value: number | null): value is number {
  return value != null && Number.isFinite(value) && value > 0;
}

/** Last price in FOODCAST, not a statement about the latest DA report or its verification. */
function latestRecorded(product: DisplayProduct, data: ForecastDataPoint[], today: string | null): RecordedPrice | null {
  let last = isDate(product.lastActualDate) && (!today || product.lastActualDate <= today) && positive(product.currentPrice)
    ? { date: product.lastActualDate, value: product.currentPrice } : null;
  for (const point of data) {
    if ((point.horizon ?? "daily") === "daily" && isDate(point.date)
      && (!today || point.date <= today) && positive(point.actual) && (!last || point.date >= last.date)) {
      last = { date: point.date, value: point.actual };
    }
  }
  return last;
}

/** A browser cache can outlive a Manila issue date. Do not rebase an issued forecast. */
export function forecastDisplay(
  product: DisplayProduct,
  horizon: ForecastHorizon,
  now: Date | null,
  data = product.forecastData,
): ForecastDisplay {
  const today = now ? manilaToday(now) : null;
  const recorded = latestRecorded(product, data, today);
  if (!today) return { status: "pending", recorded, issuedOrigin: null, points: [] };
  const { forecastOriginDate: origin, forecastAvailability, forecastModelRunId } = product;
  const knownIssue = (forecastAvailability === "current" || forecastAvailability === "stale")
    && product.forecastSource === "model" && Boolean(forecastModelRunId?.trim()) && isDate(origin) && origin <= today;
  if (!knownIssue) return { status: "unavailable", recorded, issuedOrigin: null, points: [] };

  const context = { recorded, issuedOrigin: origin, points: [] };
  if (forecastAvailability === "stale" || origin < today || (recorded && recorded.date > origin)) {
    return { ...context, status: "stale" };
  }

  // Only the saved row for the precise contract bounds qualifies. Never
  // compute a weekly/monthly value from Daily or present partial coverage.
  const expected = rollingPeriods(origin)[horizon];
  const eligible = product.forecastData.filter(point => point.horizon === horizon && positive(point.predicted));
  const points: ForecastDataPoint[] = [];
  for (const period of expected) {
    const matches = eligible.filter(point => point.forecast_step === period.lead
      && point.date === period.target_end && point.target_period_start === period.target_start
      && point.target_period_end === period.target_end && point.covered_days === period.period_days
      && point.period_days === period.period_days);
    if (matches.length !== 1) break;
    points.push(matches[0]);
  }

  if (points.length !== expected.length) {
    return { ...context, status: "unavailable" };
  }
  return { ...context, status: "current", points };
}

export function forecastChange(view: ForecastDisplay): number | null {
  const target = view.points[0]?.predicted;
  if (view.status !== "current" || target == null || !view.recorded) return null;
  return (target - view.recorded.value) / view.recorded.value * 100;
}

/** Supply the chart only recorded observations and the admitted saved horizon. */
export function forecastChartData(data: ForecastDataPoint[], view: ForecastDisplay): ForecastDataPoint[] {
  const observed = data.filter(point => view.recorded && isDate(point.date)
    && point.date <= view.recorded.date && positive(point.actual)).map(point => ({ ...point, predicted: null }));
  if (view.recorded && !observed.some(point => (point.horizon ?? "daily") === "daily" && point.date === view.recorded?.date)) {
    observed.push({ date: view.recorded.date, name: view.recorded.date, actual: view.recorded.value, predicted: null });
  }
  return [...observed, ...view.points];
}

/** Rank current saved outlooks only; old sentiment must not pick the featured variant. */
export function featuredForecastProducts(products: Product[], daily: Map<string, ForecastDisplay>): Product[] {
  const ordered = [...products].sort((left, right) => {
    const a = forecastChange(daily.get(left.id) ?? noForecast);
    const b = forecastChange(daily.get(right.id) ?? noForecast);
    if (a == null || b == null) return a == null && b == null ? 0 : a == null ? 1 : -1;
    return b - a;
  });
  const unique = new Map<string, Product>();
  for (const product of ordered) if (!unique.has(product.name)) unique.set(product.name, product);
  return [...unique.values()].slice(0, 6);
}

const noForecast: ForecastDisplay = { status: "unavailable", recorded: null, issuedOrigin: null, points: [] };
