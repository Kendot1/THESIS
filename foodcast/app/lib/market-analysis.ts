import { forecastHorizonPoints, forecastTargetDate } from "./data";
import type { ForecastDataPoint, ForecastHorizon, Product } from "./data";

function addUtcDays(value: string, days: number): string {
  const date = new Date(`${value}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

function averageDailyForecasts(
  data: ForecastDataPoint[],
  origin: string,
  horizon: "weekly" | "monthly",
): ForecastDataPoint[] {
  const daily = data.filter(point => (point.horizon === "daily" || point.horizon == null)
    && (point.predicted != null || point.actual == null));
  const periods = horizon === "weekly"
    ? Array.from({ length: 4 }, (_, index) => ({
      step: index + 1,
      start: addUtcDays(origin, index * 7 + 1),
      end: addUtcDays(origin, index * 7 + 7),
    }))
    : [{ step: 1, start: origin, end: addUtcDays(origin, 29) }];

  const byDate = new Map<string, ForecastDataPoint>();
  for (const point of daily) {
    if (point.date < periods[0].start || point.date > periods[periods.length - 1].end) continue;
    if (byDate.has(point.date) || point.predicted == null || !Number.isFinite(point.predicted) || point.predicted <= 0
      || (point.forecast_origin_date != null && point.forecast_origin_date !== origin)
      || (point.target_period_start != null && point.target_period_start !== point.date)
      || (point.target_period_end != null && point.target_period_end !== point.date)
      || ((point.covered_days != null || point.period_days != null)
        && !(point.covered_days === 1 && point.period_days === 1))) return [];
    byDate.set(point.date, point);
  }
  const complete = periods.flatMap(period => {
    const values: number[] = [];
    for (let offset = 0; offset <= (Date.parse(period.end) - Date.parse(period.start)) / 86400000; offset++) {
      const point = byDate.get(addUtcDays(period.start, offset));
      if (!point?.predicted || !Number.isFinite(point.predicted)) return [];
      values.push(point.predicted);
    }
    return [{
      date: period.end,
      name: period.start,
      actual: null,
      predicted: Number((values.reduce((sum, value) => sum + value, 0) / values.length).toFixed(2)),
      horizon,
      target_period_start: period.start,
      target_period_end: period.end,
      forecast_step: period.step,
      covered_days: values.length,
      period_days: values.length,
    }];
  });
  return complete.length === periods.length ? complete : [];
}

/** Prefer exact saved periods; derive from a complete daily path only when absent. */
export function marketAnalysisForecasts(
  product: Pick<Product, "forecastSource" | "forecastOriginDate" | "forecastData">,
  horizon: ForecastHorizon,
  contract: "rolling" | "calendar_research" = "rolling",
): ForecastDataPoint[] {
  const origin = product.forecastOriginDate;
  if (horizon !== "daily" && product.forecastSource !== "model") return [];
  if (horizon === "daily") {
    return forecastHorizonPoints(product.forecastData, origin, horizon);
  }
  if (contract === "rolling") {
    if (!origin || !forecastTargetDate(origin, horizon)) return [];
    // A persisted horizon is authoritative, even when ambiguous or incomplete.
    // Only consider a daily-derived estimate when there are no saved predictions
    // for this horizon; never silently replace an invalid saved value.
    if (product.forecastData.some(point => point.horizon === horizon && (point.predicted != null || point.actual == null))) {
      return forecastHorizonPoints(product.forecastData, origin, horizon);
    }
    return averageDailyForecasts(product.forecastData, origin, horizon);
  }
  // Explicit historical research bypass only: retain the original calendar
  // targets without moving dates or passing these rows off as rolling prices.
  if (!origin || !/^\d{4}-\d{2}-\d{2}$/.test(origin)) return [];
  const timestamp = Date.parse(`${origin}T00:00:00Z`);
  if (!Number.isFinite(timestamp) || new Date(timestamp).toISOString().slice(0, 10) !== origin) return [];
  const date = (value: number) => new Date(value).toISOString().slice(0, 10);
  const periods: { start: string; end: string }[] = [];
  const value = new Date(timestamp);
  if (horizon === "weekly") {
    const mondayOffset = (value.getUTCDay() + 6) % 7;
    for (let step = 0; step < 4; step++) {
      const start = timestamp + (7 - mondayOffset + step * 7) * 86400000;
      periods.push({ start: date(start), end: date(start + 6 * 86400000) });
    }
  } else {
    periods.push({
      start: date(Date.UTC(value.getUTCFullYear(), value.getUTCMonth() + 1, 1)),
      end: date(Date.UTC(value.getUTCFullYear(), value.getUTCMonth() + 2, 0)),
    });
  }
  const selected: ForecastDataPoint[] = [];
  for (const [index, period] of periods.entries()) {
    const days = (Date.parse(period.end) - Date.parse(period.start)) / 86400000 + 1;
    const matches = product.forecastData.filter(point => point.horizon === horizon
      && point.date === period.end && point.target_period_start === period.start
      && point.target_period_end === period.end
      && point.predicted != null && Number.isFinite(point.predicted) && point.predicted > 0
      && (point.forecast_step == null || point.forecast_step === index + 1)
      && (point.covered_days == null || point.covered_days === days)
      && (point.period_days == null || point.period_days === days));
    if (matches.length !== 1) return [];
    selected.push(matches[0]);
  }
  return selected;
}
