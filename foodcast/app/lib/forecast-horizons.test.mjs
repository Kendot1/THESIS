import assert from 'node:assert/strict';
import test from 'node:test';
import { loadTs } from '../../tests/load-ts.mjs';
const { forecastTargetDate, forecastHorizonPoints, productHorizonConfidence, mergeForecastHistory } = loadTs('../app/lib/data.ts');

const market = loadTs('../app/lib/market-analysis.ts', {
  './data': loadTs('../app/lib/data.ts'),
}).marketAnalysisForecasts;
const saved = (...args) => Array.from(forecastHorizonPoints(...args));

const productId = 'f186c4cf-7f6d-4c51-babf-310596270988';
const origin = '2026-09-27';
const dailyPoints = Array.from({ length: 14 }, (_, index) => ({
  date: new Date(Date.parse(origin + 'T00:00:00Z') + (index + 1) * 86400000).toISOString().slice(0, 10),
  name: '', actual: null, predicted: 50 + index, horizon: 'daily', forecast_step: index + 1,
}));
const weeklyPoint = { date: '2026-10-04', name: 'Week Sep 28–Oct 4 · 7/7 forecast days',
  actual: null, predicted: 54, horizon: 'weekly', forecast_step: 1,
  target_period_start: '2026-09-28', target_period_end: '2026-10-04', covered_days: 7, period_days: 7 };
const monthlyPoint = { date: '2026-10-27', name: 'October 2026 · partial (27/31 forecast days)',
  actual: null, predicted: 67, horizon: 'monthly', forecast_step: 1,
  target_period_start: '2026-10-01', target_period_end: '2026-10-31', covered_days: 27, period_days: 31 };
const weeklyPoints = Array.from({ length: 4 }, (_, i) => {
  const date = days => new Date(Date.parse(origin + 'T00:00:00Z') + days * 86400000).toISOString().slice(0, 10);
  return { ...weeklyPoint, date: date((i + 1) * 7), target_period_start: date(i * 7 + 1), target_period_end: date((i + 1) * 7), forecast_step: i + 1 };
});
const rollingMonth = { ...monthlyPoint, date: '2026-10-27', target_period_start: '2026-09-28', target_period_end: '2026-10-27', covered_days: 30, period_days: 30 };
const data = [...dailyPoints, ...weeklyPoints, rollingMonth];
const product = { id: productId, forecastSource: 'model', forecastOriginDate: origin,
  forecastModelRunId: 'model-a', lastActualDate: origin, forecastData: data };
const metric = { forecast_horizon_days: 7, confidence_score: 92.4, confidence_level: 'Very High',
  mae: 2, rmse: 3, mape: 4, sample_count: 30, sample_origin_count: 12, model_version: 'model-a',
  evaluation_source: 'chronological_validation', evidence_status: 'validated', confidence_method: 'backend-method' };
function status(changes = {}) {
  return { modelRunId: 'model-a', modelMetrics: { product_metrics: {
    [productId]: { confidence_by_horizon: { weekly: { ...metric, ...changes } } },
  } } };
}

test('rolling leads are valid dates, while chart periods come from exact stored bounds', () => {
  assert.equal(forecastTargetDate(origin, 'daily'), '2026-09-28');
  assert.equal(forecastTargetDate(origin, 'weekly'), '2026-10-04');
  assert.equal(forecastTargetDate(origin, 'monthly'), '2026-10-26'); // constructed: Sep 27–Oct 26
  assert.deepEqual(saved([...data].reverse(), origin, 'weekly'), weeklyPoints);
  assert.deepEqual(saved(data, origin, 'monthly'), [rollingMonth]);
  assert.deepEqual(saved(data, origin, 'daily'), dailyPoints.slice(0, 7));
  assert.equal(forecastTargetDate('2026-02-30', 'daily'), null);
  assert.deepEqual(saved(data, undefined, 'monthly'), []);
});

test('constructed months span 30 inclusive dates, and both persisted monthly vintages keep their own bounds', () => {
  assert.equal(forecastTargetDate('2026-11-09', 'daily'), '2026-11-10');
  assert.equal(forecastTargetDate('2026-11-09', 'weekly'), '2026-11-16');
  for (const [issue, next, inclusiveEnd, futureEnd] of [
    ['2026-11-09', '2026-11-10', '2026-12-08', '2026-12-09'],
    ['2027-01-31', '2027-02-01', '2027-03-01', '2027-03-02'],
    ['2028-01-31', '2028-02-01', '2028-02-29', '2028-03-01'],
    ['2028-02-29', '2028-03-01', '2028-03-29', '2028-03-30'],
    ['2026-11-30', '2026-12-01', '2026-12-29', '2026-12-30'],
    ['2026-12-31', '2027-01-01', '2027-01-29', '2027-01-30'],
  ]) {
    assert.equal(forecastTargetDate(issue, 'monthly'), inclusiveEnd);
    const rows = [[issue, inclusiveEnd], [next, futureEnd]].map(([start, end]) => ({
      date: end, name: 'Saved', actual: null, predicted: 123.45, horizon: 'monthly',
      forecast_step: 1, covered_days: 30, period_days: 30, target_period_start: start, target_period_end: end,
    }));
    for (const row of rows) {
      assert.equal(saved([row], issue, 'monthly')[0], row);
      assert.equal(market({ ...product, forecastOriginDate: issue, forecastData: [row] }, 'monthly')[0], row);
    }
    assert.deepEqual(saved(rows, issue, 'monthly'), []);
    assert.deepEqual(saved([{ ...rows[1], target_period_start: issue }], issue, 'monthly'), []);
  }
});

test('a coincident Gregorian month needs real producer provenance, not date or coverage inference', () => {
  const row = { ...rollingMonth, date: '2027-06-30', target_period_start: '2027-06-01', target_period_end: '2027-06-30' };
  const { researchChartPoints } = loadTs('../app/lib/local-model.ts');
  for (const issue of ['2027-05-31', '2027-06-01']) {
    const p = { ...product, forecastOriginDate: issue, forecastData: [row] };
    assert.deepEqual(saved([row], issue, 'monthly'), []);
    assert.deepEqual(Array.from(market(p, 'monthly')), []);
    if (issue === '2027-05-31') assert.equal(market(p, 'monthly', 'calendar_research')[0], row);
    const [withContract] = researchChartPoints([{ horizon: 'monthly', lead: 1, forecast_origin: issue,
      target_start: row.target_period_start, target_end: row.target_period_end, prediction: 88 }],
      'rolling_daily7_weekly4_monthly30_v2');
    assert.equal(withContract.forecast_origin_date, issue);
    assert.equal(withContract.forecast_contract, 'rolling_daily7_weekly4_monthly30_v2');
    assert.equal(saved([withContract], issue, 'monthly')[0], withContract);
    assert.deepEqual(saved([{ ...withContract, forecast_contract: 'calendar_research' }], issue, 'monthly'), []);
  }
  const daily = Array.from({ length: 30 }, (_, i) => ({
    date: '2027-06-' + String(i + 1).padStart(2, '0'), horizon: 'daily', actual: null, predicted: i + 1,
  }));
  const p = { ...product, forecastOriginDate: '2027-06-01', forecastData: daily };
  const derived = market(p, 'monthly');
  assert.deepEqual(Array.from(derived, row => [row.target_period_start, row.target_period_end, row.predicted]), [
    ['2027-06-01', '2027-06-30', 15.5],
  ]);
  // An authoritative but ambiguous saved value must not be rescued by that same path.
  assert.deepEqual(Array.from(market({ ...p, forecastData: [...daily, row] }, 'monthly')), []);
});
test('a cropped monthly rival claiming the same issue and step invalidates the saved month', () => {
  const issue = '2026-11-09';
  const valid = { ...rollingMonth, target_period_start: '2026-11-10', date: '2026-12-09',
    target_period_end: '2026-12-09', forecast_origin_date: issue, predicted: 100 };
  const cropped = { ...valid, date: '2026-12-04', target_period_end: '2026-12-04', covered_days: 25, predicted: 999 };
  for (const rows of [[valid, cropped], [cropped, valid]]) {
    assert.deepEqual(saved(rows, issue, 'monthly'), []);
    assert.deepEqual(Array.from(market({ ...product, forecastOriginDate: issue, forecastData: rows }, 'monthly')), []);
  }
  const earlierIssue = { ...cropped, forecast_origin_date: '2026-10-01' };
  assert.deepEqual(saved([earlierIssue, valid], issue, 'monthly'), [valid]);
});
test('adding history cannot squash a duplicate or an explicitly unavailable saved prediction', () => {
  const observed = { ...dailyPoints[0], actual: 51, predicted: null };
  const a = { ...rollingMonth, actual: null, predicted: 99 };
  const b = { ...rollingMonth, actual: null, predicted: 101 };
  const merged = mergeForecastHistory([a, b, { ...observed, actual: 50 }], [observed]);
  assert.deepEqual(Array.from(merged.filter(p => p.actual != null), p => p.actual), [51]);
  assert.deepEqual(Array.from(merged.filter(p => p.predicted != null), p => p.predicted), [99, 101]);
  assert.deepEqual(saved(merged, origin, 'monthly'), []);
  const unavailable = { ...a, predicted: null };
  const withNull = mergeForecastHistory([a, unavailable], [observed]);
  assert.deepEqual(saved(withNull, origin, 'monthly'), []);
});

test('invalid stored ranges cannot be rescued by a complete daily path', () => {
  const day = i => new Date(Date.parse(origin + 'T00:00:00Z') + i * 86400000).toISOString().slice(0, 10);
  const full = Array.from({ length: 31 }, (_, i) => ({ date: day(i), horizon: 'daily', actual: null, predicted: 99 }));
  const inclusive = { ...rollingMonth, date: day(29), target_period_start: origin, target_period_end: day(29) };
  for (const [horizon, rows] of [
    ['monthly', [rollingMonth, inclusive]], ['monthly', [rollingMonth, rollingMonth]],
    ['monthly', [monthlyPoint]], ['monthly', [{ ...rollingMonth, covered_days: 29 }]],
    ['monthly', [{ ...rollingMonth, predicted: null }]],
    ['monthly', [{ ...rollingMonth, forecast_origin_date: day(-1) }]],
    ['weekly', weeklyPoints.slice(0, 3)], ['weekly', [...weeklyPoints, weeklyPoints[0]]],
    ['weekly', [...weeklyPoints, { ...weeklyPoints[0], date: day(8), target_period_end: day(8) }]],
    ['weekly', [...weeklyPoints.slice(0, 3), { ...weeklyPoints[3], forecast_step: 3 }]],
  ]) {
    assert.deepEqual(Array.from(market({ ...product, forecastData: [...full, ...rows] }, horizon)), []);
  }
  for (const bad of [{ ...full[1], forecast_origin_date: day(-1) }, { ...full[1], covered_days: 0, period_days: 1 },
    { ...full[1], target_period_start: day(0) }, { ...full[1], predicted: NaN }]) {
    assert.deepEqual(Array.from(market({ ...product, forecastData: [full[0], bad, ...full.slice(2)] }, 'monthly')), []);
  }
  assert.deepEqual(Array.from(market({ ...product, forecastData: [...full, full[1]] }, 'weekly')), []);
  for (const badOrigin of [undefined, 'not-a-date', '2026-02-30']) {
    assert.deepEqual(Array.from(market({ ...product, forecastOriginDate: badOrigin }, 'monthly')), []);
  }
});

test('strict rolling selection rejects duplicate, missing, inconsistent-step and partial periods', () => {
  for (const change of [{ covered_days: 6 }, { period_days: 8 }, { forecast_step: 2 },
    { target_period_start: undefined }, { target_period_end: '2026-10-03' }, { predicted: NaN }]) {
    assert.deepEqual(saved([{ ...weeklyPoints[0], ...change }, ...weeklyPoints.slice(1)], origin, 'weekly'), []);
  }
  assert.deepEqual(saved([...weeklyPoints, weeklyPoints[0]], origin, 'weekly'), []);
  assert.deepEqual(saved(weeklyPoints.slice(0, 3), origin, 'weekly'), []);
  assert.deepEqual(saved([monthlyPoint], origin, 'monthly'), []);
});

test('legacy daily values never become weekly or monthly point forecasts', () => {
  const legacy = dailyPoints.map(({ horizon, ...point }) => point);
  assert.deepEqual(saved(legacy, origin, 'daily'), legacy.slice(0, 7));
  assert.deepEqual(saved(legacy, origin, 'weekly'), []);
  assert.deepEqual(saved(legacy, origin, 'monthly'), []);
});

test('backend confidence belongs to one product, period type, and model', () => {
  assert.deepEqual(productHorizonConfidence(product, status(), 'weekly'), metric);
  assert.equal(productHorizonConfidence(product, status(), 'daily'), null);
  assert.equal(productHorizonConfidence(product, status(), 'monthly'), null);
  assert.equal(productHorizonConfidence({ ...product, id: 'different-product' }, status(), 'weekly'), null);
  assert.equal(productHorizonConfidence(product, { ...status(), modelRunId: 'model-b' }, 'weekly'), null);
  assert.equal(productHorizonConfidence({ ...product, forecastSource: 'trend_fallback' }, status(), 'weekly'), null);
  assert.equal(productHorizonConfidence({ ...product, lastActualDate: '2026-10-25' }, status(), 'weekly'), null);
  assert.equal(productHorizonConfidence({ ...product, forecastData: dailyPoints }, status(), 'weekly'), null);
});

test('unsupported provenance, missing scores and malformed metrics cannot establish confidence', () => {
  for (const changes of [
    { model_version: 'model-b' }, { evidence_status: 'unverified_provenance' },
    { evidence_status: 'insufficient_data' }, { evidence_status: undefined },
    { evaluation_source: 'historical_holdout' }, { confidence_score: null },
    { confidence_score: NaN }, { confidence_score: 101 }, { confidence_score: -1 },
    { confidence_level: 'Invented' }, { forecast_horizon_days: 1 },
    { confidence_method: '' }, { sample_count: 0 }, { sample_count: 1.5 },
    { mae: null }, { rmse: Infinity }, { mape: -1 },
  ]) assert.equal(productHorizonConfidence(product, status(changes), 'weekly'), null);
});
