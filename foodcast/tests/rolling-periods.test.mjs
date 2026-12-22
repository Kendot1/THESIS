import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { loadTs } from './load-ts.mjs';

const { forecastTargetDate, forecastHorizonPoints } = loadTs('../app/lib/data.ts');
const { rollingPeriods, rollingPeriodLabel, manilaToday } = loadTs('../app/lib/rolling-periods.ts');
const { aggregateDailyPath } = loadTs('../app/lib/daily-average.ts');

// Static example dates, not a production contract or model data. PR #11 records both
// monthly vintages in app/lib/forecast-horizons.test.mjs. These cases are the constructed one.
const fixture = JSON.parse(readFileSync(new URL('./fixtures/constructed-rolling-windows.json', import.meta.url), 'utf8'));
const origin = '2026-11-09';
const toPairs = rows => Array.from(rows, r => [r.target_start, r.target_end]);

// Prices encode their date offset for transparent means; day +30 is outside the
// constructed month and must not be substituted for the origin or day +29.
function dailyPath() {
  return Array.from({ length: 31 }, (_, offset) => ({
    date: new Date(Date.UTC(2026, 10, 9 + offset)).toISOString().slice(0, 10),
    prediction: offset === 30 ? 9000 : 100 + offset,
  }));
}

test('constructed windows follow the fixed daily, weekly and 30-day calendars across New Year and leap day', () => {
  assert.equal(fixture.kind, 'constructed-origin-inclusive-month');
  assert.deepEqual(fixture.cases.map(row => row.origin), [origin, '2026-12-31', '2028-01-31', '2028-02-29']);
  for (const golden of fixture.cases) {
    const { daily, weekly, monthly } = rollingPeriods(golden.origin);
    assert.deepEqual(toPairs(daily), golden.daily.map(date => [date, date]));
    assert.deepEqual(toPairs(weekly), golden.weekly);
    assert.deepEqual(toPairs(monthly), [golden.monthly]);
    assert.deepEqual(Array.from(daily, r => r.period_days), Array(7).fill(1));
    assert.deepEqual(Array.from(weekly, r => r.period_days), Array(4).fill(7));
    assert.equal(monthly[0].period_days, 30);
    assert.equal(forecastTargetDate(golden.origin, 'monthly'), golden.monthly[1]);
  }
});

test('constructed vs stored bounds: a future-start saved monthly vintage retains its own dates', () => {
  const saved = { date: '2026-12-09', forecast_origin_date: origin, forecast_step: 1,
    target_period_start: '2026-11-10', target_period_end: '2026-12-09', horizon: 'monthly',
    covered_days: 30, period_days: 30, actual: null, predicted: 110, name: 'Saved rolling month' };
  assert.equal(forecastTargetDate(origin, 'monthly'), '2026-12-08');
  const selected = forecastHorizonPoints([saved], origin, 'monthly');
  assert.equal(selected.length, 1);
  assert.equal(selected[0], saved);
  assert.equal(rollingPeriodLabel(saved.target_period_start, saved.target_period_end, 'monthly'), 'Nov 10–Dec 9');
});

test('Manila issue dates, labels and exact complete-window means do not borrow the next date', () => {
  assert.equal(manilaToday(new Date('2026-11-08T15:59:59Z')), '2026-11-08');
  assert.equal(manilaToday(new Date('2026-11-08T16:00:00Z')), origin);
  const period = rollingPeriods(origin).monthly[0];
  assert.equal(rollingPeriodLabel(period.target_start, period.target_end, 'monthly'), 'Nov 9–Dec 8');
  const rows = aggregateDailyPath(origin, dailyPath());
  assert.equal(rows.length, 12);
  assert.deepEqual(Array.from(rows.slice(0, 7), r => r.prediction), [101, 102, 103, 104, 105, 106, 107]);
  assert.deepEqual(Array.from(rows.slice(7), r => r.prediction), [104, 111, 118, 125, 114.5]);
  assert.deepEqual(Array.from(rows.slice(7), r => r.covered_days), [7, 7, 7, 7, 30]);
  assert.equal(rows.every(r => !r.unavailable), true);
});

test('missing either monthly boundary is unavailable, even with 30 observations and four complete future weeks', () => {
  for (const missing of [origin, '2026-12-08']) {
    const path = dailyPath().filter(r => r.date !== missing);
    assert.equal(path.length, 30);
    const rows = aggregateDailyPath(origin, path);
    const month = rows.at(-1);
    assert.equal(month.horizon, 'monthly');
    assert.equal(month.covered_days, 29);
    assert.equal(month.prediction, null);
    assert.equal(month.unavailable, true);
    assert.ok(month.unavailable_reason.includes(missing));
    assert.equal(rows.filter(r => r.horizon === 'weekly' && !r.unavailable).length, 4);
  }
});

test('open local rolling forecasts never borrow historical accuracy percentages', () => {
  const hook = loadTs('../app/lib/use-historical-accuracy.ts', {
    swr: { default: () => ({ data: { historical_forecast_accuracy_pct: 99 } }), __esModule: true },
  });
  const keys = ['NODE_ENV', 'NEXT_PUBLIC_FOODCAST_LOCAL_MODEL'];
  const before = keys.map(key => process.env[key]);
  try {
    process.env.NODE_ENV = 'development';
    delete process.env.NEXT_PUBLIC_FOODCAST_LOCAL_MODEL;
    assert.equal(hook.useHistoricalAccuracy(), 99); // Positive fixture control.
    process.env.NEXT_PUBLIC_FOODCAST_LOCAL_MODEL = 'current-hybrid';
    assert.equal(hook.useHistoricalAccuracy(), null);
  } finally {
    keys.forEach((key, index) => {
      if (before[index] === undefined) delete process.env[key]; else process.env[key] = before[index];
    });
  }
});
