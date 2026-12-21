import assert from 'node:assert/strict';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';
import { EventEmitter } from 'node:events';
import path from 'node:path';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import { createElement } from 'react';
import * as jsxRuntime from 'react/jsx-runtime';
import { renderToStaticMarkup } from 'react-dom/server';

// Exercise the actual TypeScript modules without introducing a test framework.
function loadModule(file, imports = {}, globals = {}) {
  const source = fs.readFileSync(fileURLToPath(new URL('../' + file, import.meta.url)), 'utf8');
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, esModuleInterop: true, jsx: ts.JsxEmit.ReactJSX },
  });
  const exports = {};
  vm.runInNewContext(outputText, {
    exports, process, console, Response, URL, Headers, AbortSignal, fetch: () => { throw new Error('Unexpected network request'); }, Deno: { env: { get: () => '' } }, ...globals,
    require: (name) => {
      if (Object.hasOwn(imports, name)) return imports[name];
      throw new Error(`Unexpected eager import: ${name}`);
    },
  });
  return exports;
}

function loadData(globals = {}) {
  return loadModule('app/lib/data.ts', {
    './rolling-periods.ts': loadModule('app/lib/rolling-periods.ts'),
    './news-source.ts': loadModule('app/lib/news-source.ts'),
    './forecast-display.ts': displayHelpers(),
  }, globals);
}

function edgeHandler(resolveQuery, now, version = 2, logging = console) {
  const root = version === 1 ? '../supabase/functions/foodcast/' : '../supabase/functions/foodcast-v2/';
  let handler;
  const currentTime = () => typeof now === 'function' ? now() : now;
  const edgeClock = now ? { Date: class extends Date {
    constructor(...args) { super(...(args.length ? args : [currentTime()])); }
    static now() { return Date.parse(currentTime()); }
  } } : {};
  const client = { rpc(name, params) { return Promise.resolve(resolveQuery({ table: name, params })); }, from(table) {
    const state = { table, filters: {} };
    const query = {
      select(columns, options) { state.columns = columns; if (options) state.selectOptions = options; return this; },
      order(column, options) { (state.orders ??= []).push([column, options]); return this; },
      gte() { return this; }, limit(count) { state.limit = count; return this; },
      abortSignal(signal) { state.bounded = signal instanceof AbortSignal; return this; },
      in() { return this; }, neq() { return this; },
      eq(key, value) { state.filters[key] = value; return this; },
      not() { return this; },
      range() { return Promise.resolve(resolveQuery(state)); },
      maybeSingle() { return Promise.resolve(resolveQuery(state)); },
      then(resolve, reject) { return Promise.resolve(resolveQuery(state)).then(resolve, reject); },
    };
    return query;
  } };
  loadModule(root + 'index.ts', {
    'https://deno.land/std@0.168.0/http/server.ts': { serve: fn => { handler = fn; } },
    'https://esm.sh/@supabase/supabase-js@2.42.0': { createClient: () => client },
    './upstream.ts': loadModule(root + 'upstream.ts', {
      'https://esm.sh/@supabase/supabase-js@2.42.0': { createClient: (_url, key) => {
        if (version === 2) assert.equal(key, 'only-the-synthetic-anon-key');
        return client;
      } },
    }, { console: logging, Deno: { env: { get: key => {
      if (version === 2) assert.ok(['SUPABASE_URL', 'SUPABASE_ANON_KEY'].includes(key), 'Never request service credentials');
      return {SUPABASE_URL:'https://example.invalid',SUPABASE_ANON_KEY:'only-the-synthetic-anon-key'}[key];
    } } } }),
    './dashboard.ts': loadModule(root + 'dashboard.ts'),
    './forecast.ts': loadModule(root + 'forecast.ts'),
    './status.ts': loadModule('../supabase/functions/foodcast/status.ts'),
  }, { ...edgeClock, console: logging });
  return handler;
}

test('forecast status route serves saved metrics without reading observed prices', async () => {
  const tables = [];
  const metrics = { evaluation_source: 'chronological_validation', sample_count: 100 };
  const handler = edgeHandler(query => {
    tables.push(query.table);
    assert.equal(query.table, 'forecast_runs');
    return { data: { model_run_id: 'saved-model', generated_at: '2026-10-09',
      horizon: 30, row_count: 3961, metrics }, error: null };
  }, undefined, 1);
  const response = await handler(new Request('https://example.test/forecast-status'));
  assert.equal(response.status, 200);
  const body = await response.json();
  assert.deepEqual(body.metrics, metrics);
  assert.deepEqual(body.modelMetrics, metrics);
  assert.deepEqual(tables, ['forecast_runs']);
});

test('forecast accuracy metric is the validated within-five-percent rate', () => {
  const { verifiedPredictionSuccess } = loadData();
  const metrics = {
    evaluation_source: 'chronological_validation',
    success_definition: 'absolute_percentage_error_at_most_tolerance',
    success_tolerance: 0.05,
    sample_count: 100,
    prediction_success: 0.6980154930803377,
    within_10_accuracy_pct: 83.24049090434329,
  };

  assert.equal(verifiedPredictionSuccess(metrics), metrics.prediction_success);
  assert.equal(verifiedPredictionSuccess({ ...metrics, success_tolerance: 0.1 }), null);
  assert.equal(verifiedPredictionSuccess({ ...metrics, sample_count: 29 }), null);
});

test('product endpoint supplies immutable forecast origin and model required by horizon chart', async () => {
  const queries = [];
  let clock = '2026-10-02T15:59:59Z';
  const handler = edgeHandler(query => {
    queries.push(query);
    const identity = { product_name: 'Lettuce', product_variant: 'Romaine', origin: 'Local', unit: 'kg', product_category: 'Vegetables' };
    const data = {
      products: [{ id: 'lettuce', name: 'Lettuce', variant: 'Romaine', origin: 'Local', unit: 'kg', category: 'Vegetables' }],
      food_prices: [1, 2].map(day => ({ ...identity, report_date: `2026-10-0${day}`, price_index: 283.26 })),
      forecast_runs: { id: 'vintage-a', model_run_id: 'model-a', generated_at: '2026-10-02T00:00:00Z', metrics: {
        forecast_products: { lettuce: { source: 'model', origin_date: '2026-10-02' } },
      } },
      forecast_values: Array.from({ length: 7 }, (_, i) => savedDailyRow('lettuce', '2026-10-02', i + 1, 287.90 + i)),
    }[query.table];
    assert.ok(data, `unexpected table ${query.table}`);
    return { data, error: null };
  }, () => clock);
  const response = await handler(new Request('https://example.test/foodcast-v2/products'));
  assert.equal(response.status, 200);
  assert.equal(response.headers.get('cache-control'), 'no-store, max-age=0');
  const [product] = await response.json();
  assert.equal(product.forecastOriginDate, '2026-10-02');
  assert.equal(product.forecastAvailability, 'current');
  assert.equal(product.forecastModelRunId, 'model-a');
  assert.equal(product.forecastSource, 'model');
  assert.equal(product.forecastData.at(-1).predicted, 293.90);
  assert.equal(queries.find(q => q.table === 'forecast_values').filters.run_id, 'vintage-a');
  const { forecastHorizonPoints } = loadData();
  const daily = forecastHorizonPoints(product.forecastData, product.forecastOriginDate, 'daily');
  assert.equal(daily.length, 7);
  assert.equal(daily[0].predicted, 287.90);
  assert.equal(daily.at(-1).date, '2026-10-09');

  const readCount = queries.length;
  clock = '2026-10-02T16:00:00Z';
  const expiredResponse = await handler(new Request('https://example.test/foodcast-v2/products'));
  const [expired] = await expiredResponse.json();
  assert.equal(queries.length, readCount, 'check the same warm Edge cache');
  assert.equal(expired.forecastAvailability, 'stale');
  assert.equal(expired.forecastOriginDate, '2026-10-02');
  assert.equal(expired.dailyForecast.length, 0);
  assert.ok(expired.forecastData.every(point => point.predicted == null));
});

test('news remains readable before the additive provenance migration is installed', async () => {
  const handler = edgeHandler(query => query.columns.includes('publication_precision')
    ? { data: null, error: { code: '42703', message: 'column news_articles.published_date does not exist' } }
    : { data: [{ id: 'article', title: 'Price report', content: 'Report', event_type: 'price_movement',
      affected_products: ['Tomato'], published_at: '2026-10-01T00:00:00Z' }], error: null }, undefined, 1);
  const response = await handler(new Request('https://example.test/news'));
  assert.equal(response.status, 200);
  const [article] = await response.json();
  assert.equal(article.title, 'Price report');
  assert.equal(article.date, 'Publication date unavailable');
});

test('dashboard projection preserves card/search fields and admits only a dated current forecast', () => {
  const { toDashboardProduct } = loadData();
  const product = Object.freeze({ ...issuedProduct(), category: 'Grains', image: '/rice.jpg',
    description: 'Full detail', variant: 'Premium', origin: 'Local', unit: 'kg' });
  const current = toDashboardProduct(product, justBeforeMidnight);
  assert.equal(current.name, product.name);
  assert.equal(current.currentPrice, 120);
  assert.equal(current.predictedPrice, 146);
  assert.equal(current.forecastOriginDate, issue);
  assert.equal(current.forecastDate, '2026-12-20');
  assert.equal(Object.hasOwn(current, 'forecastData'), false);
  const stale = toDashboardProduct(product, nextManilaDay);
  assert.equal(stale.lastActualDate, '2026-11-16');
  assert.equal(stale.predictedPrice, null);
  assert.equal(stale.forecastDate, null);
  assert.equal(stale.forecastAvailability, 'stale');
  assert.equal(product.forecastData.length, 12);
});

test('prediction identity includes normalized unit', () => {
  const { normalizeSeriesUnit, productSeriesKey } = loadModule('../supabase/functions/foodcast-v2/dashboard.ts');
  assert.equal(normalizeSeriesUnit({ unit: 'per kg' }), 'kg');
  assert.equal(normalizeSeriesUnit({ category: 'Oils', variant: '1L', unit: 'bottle' }), 'liter');
  assert.equal(normalizeSeriesUnit({ name: 'Chicken Egg', unit: 'kg' }), 'piece');
  assert.notEqual(
    productSeriesKey({ name: 'Oil', variant: 'Standard', origin: 'Local', unit: 'liter' }),
    productSeriesKey({ name: 'Oil', variant: 'Standard', origin: 'Local', unit: 'bottle' }),
  );
});

test('dashboard SWR cache is isolated and revalidates an observed-only server snapshot', async () => {
  const calls = [];
  const hooks = loadModule('app/lib/hooks.ts', {
    react: {},
    swr: (key, fetcher, options) => { calls.push({ key, fetcher, options }); return {}; },
    './data': {},
    './rolling-periods': loadModule('app/lib/rolling-periods.ts'),
  });
  const products = [{ id: 'rice-1' }];
  hooks.useDashboardProducts(products);
  hooks.useDashboardProducts([]);
  hooks.useProducts([]);
  assert.equal(calls[0].options.fallbackData, products);
  assert.equal(calls[0].options.revalidateOnMount, true);
  assert.equal(calls[0].options.refreshInterval, 60 * 1000);
  assert.equal(calls[1].options.revalidateOnMount, true);
  assert.notEqual(calls[0].key, calls[2].key);
  assert.equal(calls[2].options.revalidateOnMount, true);
  assert.equal(calls[2].options.refreshInterval, 60_000);
  assert.equal(calls[2].options.refreshWhenHidden, false);
  assert.equal(calls[2].options.refreshWhenOffline, false);
  assert.equal(calls[2].key, 'supabase_products_v8_dated_v2');
});

test('summary API prevents HTTP reuse and exposes failures for SWR retry', async () => {
  let products = [{ id: 'rice-1' }];
  let unavailable = false;
  const route = loadModule('app/api/v2/dashboard/products/route.ts', {
    '../../../../lib/data': { fetchDashboardProducts: async () => {
      if (unavailable) throw new Error('Synthetic upstream failure');
      return products;
    } },
  });
  const success = await route.GET();
  assert.equal(success.status, 200);
  assert.equal(success.headers.get('x-foodcast-publication-contract'), 'dated-v2');
  assert.deepEqual(await success.json(), products);
  assert.equal(success.headers.get('cache-control'), 'no-store, max-age=0');
  products = [];
  const empty = await route.GET();
  assert.equal(empty.status, 200);
  assert.deepEqual(await empty.json(), []);
  unavailable = true;
  const failure = await route.GET();
  assert.equal(failure.status, 503);
  assert.equal(failure.headers.get('cache-control'), 'no-store, max-age=0');
  assert.equal(failure.headers.get('retry-after'), '30');
});

test('forecast selection excludes expired dates and returns point prices without intervals', () => {
  const { selectFuturePredictions } = loadModule('../supabase/functions/foodcast-v2/forecast.ts');
  const selected = selectFuturePredictions([
    { prediction_date: '2026-09-23', predicted_price: 90 },
    { prediction_date: '2026-09-24', predicted_price: 91 },
    { prediction_date: '2026-09-27', predicted_price: 95 },
    { prediction_date: '2026-09-25T00:00:00Z', predicted_price: 93 },
    { prediction_date: '2026-09-25', predicted_price: 94 },
    { prediction_date: 'invalid', predicted_price: 100 },
    { prediction_date: '2026-09-26', predicted_price: 94.5 },
  ], '2026-09-24');

  assert.deepEqual(JSON.parse(JSON.stringify(selected)), [
    { date: '2026-09-25', predicted_price: 94, confidence_score: null, confidence_level: 'Insufficient data' },
    { date: '2026-09-26', predicted_price: 94.5, confidence_score: null, confidence_level: 'Insufficient data' },
    { date: '2026-09-27', predicted_price: 95, confidence_score: null, confidence_level: 'Insufficient data' },
  ]);
});

test('a stale forecast tail is rejected instead of being presented as a fresh run', () => {
  const { selectFuturePredictions } = loadModule('../supabase/functions/foodcast-v2/forecast.ts');
  const selected = selectFuturePredictions([
    { prediction_date: '2026-09-28', predicted_price: 101 },
    { prediction_date: '2026-09-29', predicted_price: 102 },
  ], '2026-09-24');
  assert.deepEqual(JSON.parse(JSON.stringify(selected)), []);
});

test('forecast chart data never marks one date as both actual and predicted', () => {
  const { buildForecastData, selectFuturePredictions } = loadModule('../supabase/functions/foodcast-v2/forecast.ts');
  const history = [
    { report_date: '2026-09-23', price_index: 100 },
    { report_date: '2026-09-24', price_index: 102 },
  ];
  const predictions = selectFuturePredictions([
    { prediction_date: '2026-09-24', predicted_price: 101 },
    { prediction_date: '2026-09-25', predicted_price: 103 },
  ], '2026-09-24');
  const chart = buildForecastData(history, predictions);

  assert.equal(chart.some((point) => point.actual !== null && point.predicted !== null), false);
  assert.deepEqual(JSON.parse(JSON.stringify(chart.at(-1))), {
    date: '2026-09-25', name: 'Sep 25', actual: null, predicted: 103,
  });
});

test('missing forecasts leave only actual history and do not invent a future trajectory', () => {
  const { selectFuturePredictions, buildForecastData, meanFirstWeek } = loadModule('../supabase/functions/foodcast-v2/forecast.ts');
  const forecasts = selectFuturePredictions([], '2026-12-31');
  const chart = buildForecastData([{ report_date: '2026-12-31', price_index: 100 }], forecasts);
  assert.equal(chart.length, 1);
  assert.equal(chart[0].actual, 100);
  assert.equal(chart[0].predicted, null);
  assert.equal(meanFirstWeek(forecasts, 100), 100);
});

test('unattested legacy RPC numbers do not become dashboard forecasts', () => {
  const { mapDashboardSummary } = loadModule('../supabase/functions/foodcast-v2/dashboard.ts');
  const row = {
    first_row: { product_name: 'Garlic', product_variant: 'Standard', origin: 'Local', product_category: 'Vegetables', price_index: 400, unit: 'kg' },
    last_row: { product_name: 'Garlic', product_variant: 'Standard', origin: 'Local', product_category: 'Vegetables', price_index: 408.33, unit: 'kg' },
    meta: { id: 'garlic-local', category: 'Vegetables', image_url: null },
    recent_prices: [385.71, 408.33],
    prediction_prices: [555],
  };
  const [product] = mapDashboardSummary([row], {
    slugify: (value) => value,
    defaultImage: '/fallback.jpg',
  });
  assert.equal(product.currentPrice, 408.33);
  assert.equal(product.predictedPrice, null);
  assert.equal(product.forecastDate, null);
  assert.equal(product.forecastAvailability, 'unavailable');
  assert.equal(product.forecastSource, 'trend_fallback');
  assert.equal(product.unit, 'kg');
});

test('product Edge and dashboard SQL enforce their explicit date boundaries', () => {
  const edgeSource = fs.readFileSync(fileURLToPath(new URL('../../supabase/functions/foodcast-v2/index.ts', import.meta.url)), 'utf8');
  const sqlSource = fs.readFileSync(fileURLToPath(new URL('../../supabase/migrations/202609250002_unit_aware_dashboard_summary.sql', import.meta.url)), 'utf8');
  assert.match(edgeSource, /publishedModelVintage\(\s*savedProduct, forecastRun, allForecastRows, lastActualDate, now/);
  assert.doesNotMatch(edgeSource, /entry\.predicted = entry\.actual/);
  assert.match(sqlSource, /prediction_date > \(r\.last_row->>'report_date'\)::date/);
  assert.match(sqlSource, /min\(p\.prediction_date\) = \(r\.last_row->>'report_date'\)::date \+ 1/);
});

function displayHelpers() {
  return loadModule('app/lib/forecast-display.ts', {
    './rolling-periods.ts': loadModule('app/lib/rolling-periods.ts'),
  });
}

const issue = '2026-12-19';
const justBeforeMidnight = new Date('2026-12-19T15:59:59Z');
const nextManilaDay = new Date('2026-12-19T16:00:00Z');

function savedDailyRow(productId, origin, step, predictedPrice) {
  const date = new Date(Date.parse(origin + 'T00:00:00Z') + step * 86400000).toISOString().slice(0, 10);
  return { product_id: productId, forecast_origin_date: origin, forecast_horizon: 'daily',
    prediction_date: date, forecast_step: step, target_period_start: date, target_period_end: date,
    covered_days: 1, period_days: 1, predicted_price: predictedPrice };
}

function issuedProduct() {
  const { rollingPeriods } = loadModule('app/lib/rolling-periods.ts');
  const periods = rollingPeriods(issue);
  const points = Object.entries(periods).flatMap(([horizon, ranges]) => ranges.map(period => ({
    name: period.target_end, date: period.target_end, actual: null, predicted: 145 + period.lead,
    horizon, forecast_step: period.lead, covered_days: period.period_days, period_days: period.period_days,
    target_period_start: period.target_start, target_period_end: period.target_end,
  })));
  return { id: 'fixture', name: 'Commodity', currentPrice: 120, lastActualDate: '2026-11-16',
    forecastSource: 'model', forecastAvailability: 'current', forecastOriginDate: issue,
    forecastModelRunId: 'exact-fixture-model', forecastData: points };
}

test('cached current forecast expires at Manila midnight without relabeling its record or origin', () => {
  const { forecastChartData, forecastChange, forecastDisplay } = displayHelpers();
  const product = issuedProduct();
  const active = forecastDisplay(product, 'daily', justBeforeMidnight);
  assert.equal(active.status, 'current');
  assert.equal(active.recorded.date, '2026-11-16');
  assert.equal(active.issuedOrigin, issue);
  assert.equal(active.points.length, 7);
  assert.equal(active.points[0].predicted, 146);
  assert.equal(forecastChange(active), (146 - 120) / 120 * 100);
  const stale = forecastDisplay(product, 'weekly', nextManilaDay);
  assert.equal(stale.status, 'stale');
  assert.equal(stale.issuedOrigin, issue);
  assert.equal(stale.recorded.date, '2026-11-16');
  assert.equal(forecastChange(stale), null);
  assert.equal(forecastChartData(product.forecastData, stale).length, 1);
  assert.equal(forecastChartData(product.forecastData, stale)[0].actual, 120);
  assert.equal(forecastChartData(product.forecastData, stale)[0].predicted, null);
});

test('recorded history and issued forecast remain separate; the wrong inputs never fill a period', () => {
  const { forecastChartData, forecastDisplay } = displayHelpers();
  const product = issuedProduct();
  const newest = { name: 'Newest observation', date: issue, actual: 126, predicted: 999 };
  const weekly = forecastDisplay(product, 'weekly', justBeforeMidnight, [newest, ...product.forecastData]);
  assert.equal(weekly.recorded.value, 126);
  assert.deepEqual(Array.from(weekly.points, point => point.date), ['2026-12-26', '2027-01-02', '2027-01-09', '2027-01-16']);
  assert.ok(forecastChartData([newest, ...product.forecastData], weekly).every(point => point.predicted !== 999));
  const month = forecastDisplay(product, 'monthly', justBeforeMidnight);
  assert.equal(month.points[0].target_period_start, issue);
  assert.equal(month.points[0].target_period_end, '2027-01-17');
  const partial = { ...product, forecastData: product.forecastData.map(point => point.horizon === 'weekly'
    && point.forecast_step === 1 ? { ...point, covered_days: 6 } : point.horizon === 'monthly'
    ? { ...point, target_period_start: '2026-12-20', date: '2027-01-18', target_period_end: '2027-01-18' }
    : point) };
  for (const horizon of ['weekly', 'monthly']) {
    const view = forecastDisplay(partial, horizon, justBeforeMidnight);
    assert.equal(view.status, 'unavailable');
    assert.equal(view.points.length, 0);
  }
  const foreign = { ...product, forecastData: product.forecastData.filter(point => point.horizon !== 'monthly') };
  assert.equal(forecastDisplay(foreign, 'monthly', justBeforeMidnight, [newest, ...product.forecastData]).points.length, 0);
  assert.equal(forecastDisplay({ ...product, forecastAvailability: undefined }, 'daily', justBeforeMidnight).issuedOrigin, null);
  assert.equal(forecastDisplay({ ...product, forecastModelRunId: undefined }, 'daily', justBeforeMidnight).points.length, 0);
});

test('date badge renders independent stale dates and a non-live archive label', () => {
  const { forecastDisplay } = displayHelpers();
  const timing = loadModule('app/components/ForecastTiming.tsx', { 'react/jsx-runtime': jsxRuntime }).default;
  const t = key => ({ latestFoodcastRecord: 'Latest price recorded in FOODCAST', savedIssueOrigin: 'Saved forecast origin',
    staleSavedForecast: 'Older forecast only. No current forecast.', forecastArchiveNotLive: 'Archived replay, not a current forecast.' })[key];
  const view = forecastDisplay(issuedProduct(), 'daily', nextManilaDay);
  const markup = renderToStaticMarkup(createElement(timing, { view, t, unit: 'kg' }));
  assert.match(markup, /Latest price recorded in FOODCAST: <time datetime="2026-11-16">/i);
  assert.match(markup, /Saved forecast origin: <time datetime="2026-12-19">/i);
  assert.match(markup, /No current forecast/);
  assert.match(markup, /₱120\.00 \/ kg/);
  const archive = renderToStaticMarkup(createElement(timing, { view, t, mode: 'archive' }));
  assert.match(archive, /Archived replay, not a current forecast/);
  assert.doesNotMatch(archive, /Saved forecast origin|2026-11-16/);
});

test('actual Edge response keeps a stale run tied to its exact product and does not publish an unissued neighbor', async () => {
  const product = issuedProduct();
  const identity = id => ({ product_name: 'Fixture', product_variant: id, origin: 'Local', unit: 'kg', product_category: 'Vegetables' });
  const ids = ['issued', 'other'];
  const rows = product.forecastData.filter(point => point.horizon === 'daily')
    .map(point => savedDailyRow('issued', issue, point.forecast_step, point.predicted));
  const handler = edgeHandler(query => ({
    data: {
      products: ids.map(id => ({ id, name: 'Fixture', variant: id, origin: 'Local', unit: 'kg', category: 'Vegetables' })),
      food_prices: ids.flatMap(id => [{ ...identity(id), report_date: '2026-11-15', price_index: 110 },
        { ...identity(id), report_date: '2026-12-20', price_index: 120 }]),
      forecast_runs: { id: 'run', model_run_id: 'frozen-model', generated_at: '2026-12-19T01:00:00Z', metrics: {
        forecast_products: { issued: { source: 'model', origin_date: issue }, other: { source: 'model' } },
      } },
      forecast_values: [...rows, ...rows.map(row => ({ ...row, product_id: 'other' }))],
    }[query.table], error: null,
  }), '2026-12-20T01:00:00Z');
  const response = await handler(new Request('https://example.test/foodcast-v2/products'));
  assert.equal(response.status, 200);
  const result = await response.json();
  const issued = result.find(row => row.id === 'issued');
  const unavailable = result.find(row => row.id === 'other');
  assert.equal(issued.lastActualDate, '2026-12-20');
  assert.equal(issued.forecastOriginDate, '2026-12-19');
  assert.equal(issued.forecastAvailability, 'stale');
  assert.equal(issued.currentPrice, 120);
  assert.equal(issued.predictedPrice, null, 'recorded actual never becomes an invented model forecast');
  assert.equal(issued.sentiment, 'Neutral');
  assert.equal(issued.dailyForecast.length, 0);
  assert.ok(issued.forecastData.every(point => point.predicted == null));
  assert.ok(loadData().hasModelPrediction(issued), 'the previously issued product keeps its recorded-price and replay route');
  assert.equal(displayHelpers().forecastDisplay(issued, 'daily', nextManilaDay).points.length, 0);
  assert.equal(unavailable.forecastAvailability, 'unavailable');
  assert.equal(unavailable.forecastOriginDate, undefined);
  assert.equal(unavailable.dailyForecast.length, 0);
});

test('dashboard warm and legacy fallback responses preserve actuals, with no forecast after Manila midnight', async () => {
  const identity = { product_name: 'Fixture', product_variant: 'Standard', origin: 'Local', unit: 'kg', product_category: 'Vegetables' };
  const history = [{ ...identity, report_date: '2026-12-17', price_index: 117 },
    { ...identity, report_date: '2026-12-18', price_index: 120 }];
  const meta = { id: 'issued', name: 'Fixture', variant: 'Standard', origin: 'Local', unit: 'kg', category: 'Vegetables' };
  const run = { id: 'run', model_run_id: 'verified-run', generated_at: '2026-12-19T01:00:00Z',
    metrics: { forecast_products: { issued: { source: 'model', origin_date: issue } } } };
  let clock = '2026-12-19T15:59:59.999Z';
  let reads = 0;
  const responses = ({ table }) => {
    reads++;
    const data = {
      dashboard_product_summary: { rows: [{ first_row: history[0], last_row: history[1],
        meta, recent_prices: [117, 120], prediction_prices: [999] }] },
      forecast_runs: run,
      forecast_values: Array.from({ length: 7 }, (_, i) => savedDailyRow('issued', issue, i + 1, 146 + i)),
      products: [meta],
      food_prices: history,
    }[table];
    assert.ok(data, 'known table ' + table);
    return { data, error: null };
  };
  const request = new Request('https://example.test/foodcast-v2/dashboard-products');
  const handler = edgeHandler(responses, () => clock);
  const fresh = await handler(request);
  assert.equal(fresh.headers.get('cache-control'), 'no-store, max-age=0');
  const [admitted] = await fresh.json();
  assert.equal(admitted.currentPrice, 120);
  assert.equal(admitted.predictedPrice, 146, 'never use the anonymous RPC prediction');
  assert.equal(admitted.forecastDate, '2026-12-20');
  assert.equal(admitted.forecastOriginDate, issue);
  assert.equal(admitted.forecastAvailability, 'current');
  assert.equal(reads, 3, 'fast projection only, no annual price history');
  await handler(new Request('https://example.test/foodcast-v2/products'));
  assert.equal(reads, 5, 'detail shares the already-read immutable publication');

  clock = '2026-12-19T16:00:00.000Z';
  const [warm] = await (await handler(request)).json();
  assert.equal(reads, 5, 'warm projection expired without an extra database query');
  const failedRpc = edgeHandler(q => q.table === 'dashboard_product_summary'
    ? { data: null, error: { code: 'fixture-unavailable' } } : responses(q), () => clock);
  const [cold] = await (await failedRpc(request)).json();
  for (const result of [warm, cold]) {
    assert.equal(result.currentPrice, 120);
    assert.equal(result.forecastAvailability, 'stale');
    assert.equal(result.forecastOriginDate, issue);
    assert.equal(result.forecastDate, null);
    assert.equal(result.predictedPrice, null);
  }
});

test('products and dashboard withhold partial same-day paths before downstream presentation', async () => {
  const identity = { product_name: 'Fixture', product_variant: 'Standard', origin: 'Local', unit: 'kg', product_category: 'Vegetables' };
  const history = [{ ...identity, report_date: '2026-12-17', price_index: 117 },
    { ...identity, report_date: '2026-12-18', price_index: 120 }];
  const meta = { id: 'issued', name: 'Fixture', variant: 'Standard', origin: 'Local', unit: 'kg', category: 'Vegetables' };
  const run = { id: 'run', model_run_id: 'verified-run', generated_at: '2026-12-19T01:00:00Z',
    metrics: { forecast_products: { issued: { source: 'model', origin_date: issue } } } };
  const pathRows = Array.from({ length: 8 }, (_, i) => savedDailyRow('issued', issue, i + 1, 150 + i));
  const partialMonth = { ...pathRows[0], forecast_horizon: 'monthly', target_period_start: issue,
    prediction_date: '2027-01-17', target_period_end: '2027-01-17', covered_days: 29, period_days: 30 };
  for (const partial of [pathRows.slice(0, 6), pathRows.filter(point => point.forecast_step !== 2)]) {
    const handler = edgeHandler(({ table }) => ({ data: {
      dashboard_product_summary: { rows: [{ first_row: history[0], last_row: history[1], meta, prediction_prices: [999] }] },
      forecast_runs: run, forecast_values: [...partial, partialMonth], products: [meta], food_prices: history,
    }[table], error: null }), justBeforeMidnight.toISOString());
    for (const path of ['products', 'dashboard-products']) {
      const result = await handler(new Request('https://example.test/foodcast-v2/' + path));
      assert.equal(result.status, 200);
      assert.equal(result.headers.get('cache-control'), 'no-store, max-age=0');
      const [body] = await result.json();
      assert.equal(body.currentPrice, 120);
      assert.equal(body.predictedPrice, null);
      assert.equal(body.forecastAvailability, 'unavailable');
      if (path === 'products') {
        assert.equal(body.dailyForecast.length, 0);
        assert.ok(body.forecastData.every(point => point.predicted == null));
        assert.equal(body.sentiment, 'Neutral');
      }
    }
  }
});

test('SSR snapshots strip numeric publication data, and a cached client cannot repaint yesterday as current', () => {
  const { toDashboardProduct, observedProductSnapshot, observedDashboardSnapshot, hasDashboardModelPrediction } = loadData();
  const product = { ...issuedProduct(), predictedPrice: 146, dailyForecast: [{ date: '2026-12-20', predicted_price: 146 }] };
  const seeded = observedProductSnapshot(product);
  assert.equal(seeded.currentPrice, 120);
  assert.equal(seeded.predictedPrice, null);
  assert.equal(seeded.dailyForecast.length, 0);
  assert.ok(seeded.forecastData.every(point => point.predicted == null));
  assert.equal(displayHelpers().forecastDisplay(product, 'daily', null).points.length, 0);
  assert.equal(displayHelpers().forecastDisplay(seeded, 'daily', justBeforeMidnight).points.length, 0);
  const active = toDashboardProduct(product, justBeforeMidnight);
  assert.ok(hasDashboardModelPrediction(active, justBeforeMidnight));
  assert.equal(hasDashboardModelPrediction(active, null), false);
  assert.equal(hasDashboardModelPrediction(active, nextManilaDay), false);
  assert.equal(hasDashboardModelPrediction({ ...active, forecastDate: null }, justBeforeMidnight), false);
  assert.equal(hasDashboardModelPrediction({ ...active, forecastModelRunId: undefined }, justBeforeMidnight), false);
  const observed = observedDashboardSnapshot(active);
  assert.equal(observed.predictedPrice, null);
  assert.equal(observed.forecastDate, null);
  assert.equal(observed.currentPrice, 120);
});

test('actual server pages serialize observed-only props even if their fetched data carried a numeric forecast', async () => {
  const data = loadData();
  const historyPoint = { date: '2026-11-16', horizon: 'daily', actual: 120, predicted: null };
  const live = { ...issuedProduct(), predictedPrice: 146, dailyForecast: [{ date: '2026-12-20', predicted_price: 146 }] };
  live.forecastData = [historyPoint, ...live.forecastData];
  let passed;
  const Client = props => { passed = props; return createElement('div', null, 'recorded values'); };
  const fetchProducts = async () => [live];
  const productRoute = loadModule('app/Product/[id]/page.tsx', {
    '../../lib/data': { ...data, fetchProducts },
    '../../../lib/idCipher': { decryptId: () => live.id },
    '../../client/Product': Client,
    'react/jsx-runtime': jsxRuntime,
  });
  assert.match(renderToStaticMarkup(await productRoute.default({ params: Promise.resolve({ id: 'fixture' }) })), /recorded values/);
  assert.equal(passed.initialProducts[0].predictedPrice, null);
  assert.equal(passed.initialProducts[0].dailyForecast.length, 0);
  assert.equal(passed.initialProducts[0].forecastData[0].actual, 120);
  assert.equal(passed.initialProducts[0].forecastData.length, 1);

  const predictRoute = loadModule('app/Predict/page.tsx', {
    '../lib/data': { ...data, fetchProducts },
    '../lib/forecast-display': displayHelpers(),
    '../client/Predict': Client,
    'react/jsx-runtime': jsxRuntime,
  });
  renderToStaticMarkup(await predictRoute.default());
  assert.equal(passed.initialProducts[0].predictedPrice, null);
  assert.equal(passed.initialProducts[0].forecastData.length, 1);

  const dashboard = data.toDashboardProduct(live, justBeforeMidnight);
  const homeRoute = loadModule('app/page.tsx', {
    './lib/data': { ...data, fetchDashboardProducts: async () => [dashboard], fetchNews: async () => [] },
    './client/Home': Client,
    './lib/historical-performance.server': { homepagePerformance: async () => ({ historical_forecast_accuracy_pct: null }) },
    'react/jsx-runtime': jsxRuntime,
  });
  renderToStaticMarkup(await homeRoute.default());
  assert.equal(passed.initialProducts[0].predictedPrice, null);
  assert.equal(passed.initialProducts[0].forecastDate, null);
  assert.equal(passed.initialProducts[0].lastActualDate, '2026-11-16');

  // The locator renders only its curated locations. Even with a current product
  // publication available, it must not read that DTO in the server render.
  const sentinel = 731.2316942875306;
  const mapWireProduct = { ...live, id: 'foodcast-route-qa-lentil', name: 'Synthetic QA Lentil',
    origin: 'QA Fixture', predictedPrice: sentinel, dailyForecast: [{ date: '2026-12-20', predicted_price: sentinel }] };
  const mapReads = [];
  let mapCacheTouches = 0;
  const mapProtocol = { request(url, options, receive) {
    mapReads.push([String(url), options.method]);
    const request = new EventEmitter();
    request.end = () => queueMicrotask(() => {
      const response = Object.assign(new EventEmitter(), { statusCode: 200, headers: { 'x-foodcast-publication-contract': 'dated-v2' } });
      receive(response);
      response.emit('data', Buffer.from(JSON.stringify([mapWireProduct])));
      response.emit('end');
      request.emit('close');
    });
    return request;
  } };
  const createMapData = () => loadData({
    Date: class extends Date {
      constructor(...args) { super(...(args.length ? args : [justBeforeMidnight])); }
      static now() { return justBeforeMidnight.getTime(); }
    },
    process: {
      env: { NEXT_PUBLIC_SUPABASE_URL: 'https://fixture.example.test', NEXT_PUBLIC_SUPABASE_ANON_KEY: 'fixture-key' },
      cwd: () => '/fixture',
      getBuiltinModule: name => ({ https: mapProtocol, http: mapProtocol, path, fs: {
        existsSync: file => { mapCacheTouches++; return !file.endsWith('.json'); }, writeFileSync: () => {},
      } })[name],
    },
    Buffer, setTimeout, clearTimeout,
  });
  // Positive wire control: the real data adapter retains the exact marker
  // when explicitly requested inside this publication day.
  assert.equal((await createMapData().fetchProducts())[0].predictedPrice, sentinel);
  assert.deepEqual(mapReads.splice(0), [['https://fixture.example.test/functions/v1/foodcast-v2/products?publication_day=2026-12-19', 'GET']]);
  assert.ok(mapCacheTouches > 0);
  mapCacheTouches = 0;
  const locations = JSON.parse(fs.readFileSync(new URL('../app/lib/markets.json', import.meta.url), 'utf8'));
  const markets = loadModule('app/lib/markets.ts', { './markets.json': locations });
  const mapRoute = loadModule('app/Map/page.tsx', {
    '../lib/data': createMapData(),
    '../lib/markets': markets,
    '../client/Map': props => {
      passed = props;
      return createElement('ul', null, ...props.initialMarkets.map(m => createElement('li', { key: m.id }, m.name)));
    },
    'react/jsx-runtime': jsxRuntime,
  });
  const mapHtml = renderToStaticMarkup(await mapRoute.default());
  assert.deepEqual(mapReads, [], 'Map SSR must not read the forecast-bearing product provider');
  assert.equal(mapCacheTouches, 0, 'Map SSR must not use a cached forecast-bearing DTO');
  assert.deepEqual(Object.keys(passed), ['initialMarkets']);
  assert.deepEqual(JSON.parse(JSON.stringify(passed.initialMarkets)), locations);
  assert.match(mapHtml, /Agora Market/);
  for (const surface of [mapHtml, JSON.stringify(passed)]) {
    assert.ok(!surface.includes(String(sentinel)));
    assert.doesNotMatch(surface, /predictedPrice|predicted_price|Synthetic QA Lentil|foodcast-route-qa-lentil/);
  }
});

test('publication clock is neutral on server and wakes on the exact Manila boundary', () => {
  let time = '2026-12-19T15:59:59.000Z';
  let state;
  let scheduled;
  let cleanup;
  let effect;
  const hooks = loadModule('app/lib/hooks.ts', {
    react: { useState: initial => [initial, value => { state = value; }], useEffect: run => { effect = run; } },
    swr: () => ({}),
    './data': {},
    './rolling-periods': loadModule('app/lib/rolling-periods.ts'),
  }, {
    Date: class extends Date { constructor(...args) { super(...(args.length ? args : [time])); } },
    window: { setTimeout: (callback, delay) => { scheduled = { callback, delay }; return 1; },
      clearTimeout() {}, addEventListener() {}, removeEventListener() {} },
    document: { addEventListener() {}, removeEventListener() {} },
  });
  assert.equal(hooks.usePublicationClock(), null, 'SSR and first hydration render');
  cleanup = effect();
  assert.equal(state.toISOString(), time);
  assert.equal(scheduled.delay, 1000);
  assert.equal(displayHelpers().forecastDisplay(issuedProduct(), 'daily', state).status, 'current');
  time = '2026-12-19T16:00:00.000Z';
  scheduled.callback();
  assert.equal(scheduled.delay, 60_000);
  assert.equal(displayHelpers().forecastDisplay(issuedProduct(), 'daily', state).status, 'stale');
  cleanup();
});

test('actual About page reads only bounded HEAD counts, never the quote or metrics providers', async () => {
  const sentinel = 731.2316942875306;
  const oldProduct = { name: 'Forecast Fixture Commodity', predictedPrice: sentinel };
  const oldStatus = { rowCount: 13, metrics: { product_quotes: [oldProduct] } };
  const readMethods = [];
  const quoteReads = [];
  const queries = [];
  const edge = (catalogResult, runResult) => edgeHandler(query => {
    queries.push(query);
    assert.equal(query.bounded, true, 'Each count has a deadline');
    if (query.table === 'products') {
      assert.equal(query.columns, 'id');
      assert.deepEqual(JSON.parse(JSON.stringify(query.selectOptions)), { count: 'exact', head: true });
      return catalogResult;
    }
    assert.equal(query.table, 'forecast_runs', 'No prices, forecasts or product rows may be read');
    assert.equal(query.columns, 'row_count');
    assert.equal(query.limit, 1);
    assert.deepEqual(JSON.parse(JSON.stringify(query.orders)), [
      ['generated_at', { ascending: false }], ['id', { ascending: false }],
    ]);
    return runResult;
  });
  const productOk = { count: 42, data: null, error: null };
  const runOk = { data: { row_count: 13 }, error: null };
  const disabled = { error: { message: 'fixture database outage' } };
  let handler = edge(productOk, runOk);
  let passed;
  const wire = [];
  const prefix = 'https://synthetic-about.test/functions/v1/foodcast-v2/about-counts';
  const fixtureFetch = async (url, init) => {
    readMethods.push([String(url), init.method]);
    assert.equal(String(url), prefix);
    assert.equal(init.method, 'HEAD');
    assert.equal(init.cache, 'no-store');
    assert.equal(init.redirect, 'error');
    assert.equal(init.signal.aborted, false);
    assert.equal(init.headers.apikey, 'fixture-public-key');
    assert.equal(init.headers.Authorization, 'Bearer fixture-public-key');
    const response = await handler(new Request(String(url), init));
    assert.equal(response.body, null);
    assert.equal(response.headers.get('cache-control'), 'no-store, max-age=0');
    wire.push([...response.headers]);
    return response;
  };
  const loader = (fetchImpl, env = {}) => loadModule('app/lib/about-counts.server.ts', { 'server-only': {} }, {
    fetch: fetchImpl,
    process: { env: { NEXT_PUBLIC_SUPABASE_URL: 'https://synthetic-about.test',
      NEXT_PUBLIC_SUPABASE_ANON_KEY: 'fixture-public-key', ...env } },
  });
  const Client = props => {
    passed = props;
    return createElement('span', null, props.catalogProductCount ?? '—', '/', props.forecastRowCount ?? '—');
  };
  const route = loadModule('app/About/page.tsx', {
    '../client/About': Client,
    '../lib/about-counts.server': loader(fixtureFetch),
    // These are the old provider paths. Keeping fixtures makes this behavioral
    // assertion fail on the old page, rather than only at module resolution.
    '../lib/data': {
      fetchDashboardProducts: async () => { quoteReads.push(['dashboard-products', oldProduct]); return [oldProduct]; },
      fetchForecastStatus: async () => { quoteReads.push(['forecast-status', oldStatus]); return oldStatus; },
    },
    '../lib/model-quality': { withModelCapability: status => status },
    '../lib/model-quality.json': {},
    'react/jsx-runtime': jsxRuntime,
  });

  const html = renderToStaticMarkup(await route.default());
  assert.deepEqual(quoteReads.map(([route]) => route), [], 'About must not fetch quotes or model metrics');
  assert.deepEqual(readMethods, [[prefix, 'HEAD']]);
  assert.equal(html, '<span>42/13</span>');
  assert.deepEqual(JSON.parse(JSON.stringify(passed)), { catalogProductCount: 42, forecastRowCount: 13 });
  for (const surface of [html, JSON.stringify(passed), JSON.stringify(wire)]) {
    assert.ok(!surface.includes(String(sentinel)));
    assert.doesNotMatch(surface, /predictedPrice|forecastDate|product_quotes|Forecast Fixture Commodity/);
  }
  assert.equal(queries.length, 2);
  assert.equal(renderToStaticMarkup(await route.default()), '<span>42/13</span>');
  assert.equal(queries.length, 2, 'Fresh scalar cache coalesces repeated About reads');

  handler = edge({ count: 0, data: null, error: null }, { data: { row_count: 0 }, error: null });
  assert.equal(renderToStaticMarkup(await route.default()), '<span>0/0</span>');
  handler = edge(disabled, runOk);
  assert.equal(renderToStaticMarkup(await route.default()), '<span>—/13</span>');
  handler = edge(productOk, { data: null, error: null });
  assert.equal(renderToStaticMarkup(await route.default()), '<span>42/—</span>');
  handler = edge({ count: '42', data: null, error: null }, { data: { row_count: -1 }, error: null });
  assert.equal(renderToStaticMarkup(await route.default()), '<span>—/—</span>');
  handler = edge(disabled, disabled);
  assert.equal(renderToStaticMarkup(await route.default()), '<span>—/—</span>');
  const unavailable = await handler(new Request(prefix, { method: 'HEAD' }));
  assert.equal(unavailable.status, 503);
  assert.equal(unavailable.body, null);
  assert.equal(unavailable.headers.get('cache-control'), 'no-store, max-age=0');
  assert.equal(unavailable.headers.has('x-foodcast-catalog-product-count'), false);
  const before = queries.length;
  const get = await handler(new Request(prefix));
  assert.equal(get.status, 405);
  assert.equal(get.headers.get('allow'), 'HEAD');
  assert.equal(get.headers.get('cache-control'), 'no-store, max-age=0');
  assert.equal(queries.length, before, 'Wrong methods never query the provider');

  const bodyResponse = new Response(JSON.stringify(oldProduct), { headers: { 'X-Foodcast-Publication-Contract': 'dated-v2', 'X-Foodcast-Catalog-Product-Count': '42' } });
  assert.deepEqual(JSON.parse(JSON.stringify(await loader(async () => bodyResponse).fetchAboutCounts())),
    { catalogProductCount: null, forecastRowCount: null });
  assert.equal(bodyResponse.bodyUsed, false, 'About never decodes rows or summaries');
  const malformed = new Response(null, { headers: { 'X-Foodcast-Publication-Contract': 'dated-v2', 'X-Foodcast-Catalog-Product-Count': '9007199254740992',
    'X-Foodcast-Forecast-Row-Count': '1e3' } });
  assert.deepEqual(JSON.parse(JSON.stringify(await loader(async () => malformed).fetchAboutCounts())),
    { catalogProductCount: null, forecastRowCount: null });
  assert.deepEqual(JSON.parse(JSON.stringify(await loader(async () => { throw new Error('must not fetch'); }, {
    NEXT_PUBLIC_SUPABASE_URL: 'http://nonlocal.test',
  }).fetchAboutCounts())), { catalogProductCount: null, forecastRowCount: null });
});

test('dashboard refill ignores the generic hour disk cache and respects its explicit minute memory cache', async () => {
  const start = Date.parse('2026-12-19T12:00:00Z');
  let now = start;
  let nextPrice = 146;
  let nativeReads = 0;
  let diskReads = 0;
  const sample = loadData().toDashboardProduct(issuedProduct(), new Date(now));
  const fakeFs = {
    existsSync: () => true,
    statSync: () => ({ mtimeMs: start, ctimeMs: start }),
    readFileSync: () => { diskReads++; return JSON.stringify([{ ...sample, predictedPrice: 999 }]); },
    writeFileSync: () => { throw new Error('The dashboard must not touch disk'); },
  };
  const protocol = {
    request(url, options, onResponse) {
      assert.equal(new URL(url).hostname, 'fixture.example.test');
      assert.equal(new URL(url).pathname, '/functions/v1/foodcast-v2/dashboard-products');
      assert.equal(options.method, 'GET');
      nativeReads++;
      const outgoing = new EventEmitter();
      outgoing.end = () => queueMicrotask(() => {
        const response = Object.assign(new EventEmitter(), { statusCode: 200, headers: { 'x-foodcast-publication-contract': 'dated-v2' } });
        onResponse(response);
        response.emit('data', Buffer.from(JSON.stringify([{ ...sample, predictedPrice: nextPrice }])));
        response.emit('end');
        outgoing.emit('close');
      });
      return outgoing;
    },
  };
  const data = loadData({
    Date: class extends Date {
      constructor(...args) { super(...(args.length ? args : [now])); }
      static now() { return now; }
    },
    process: {
      env: { NEXT_PUBLIC_SUPABASE_URL: 'https://fixture.example.test', NEXT_PUBLIC_SUPABASE_ANON_KEY: 'fixture-key' },
      cwd: () => '/fixture',
      getBuiltinModule: name => ({ https: protocol, http: protocol, fs: fakeFs, path })[name],
    },
    Buffer, setTimeout, clearTimeout,
  });
  const [cold] = await data.fetchDashboardProducts();
  assert.equal(cold.predictedPrice, 146);
  assert.equal(diskReads, 0, 'a fresh-looking legacy disk snapshot must not win');
  assert.equal(nativeReads, 1);

  nextPrice = 151;
  now += 59_999;
  assert.equal((await data.fetchDashboardProducts())[0].predictedPrice, 146);
  assert.equal(nativeReads, 1);

  now++;
  assert.equal((await data.fetchDashboardProducts())[0].predictedPrice, 151);
  assert.equal(nativeReads, 2);
  assert.equal(diskReads, 0);
});

test('stale product snapshots recheck once a minute, preserve actuals offline, and accept a new issue', async () => {
  const start = Date.parse('2026-12-19T12:00:00Z');
  let now = start;
  let mode = 'offline';
  let diskReads = 0;
  let nativeReads = 0;
  const fresh = { ...issuedProduct(), predictedPrice: 146,
    dailyForecast: [{ date: '2026-12-20', predicted_price: 146 }] };
  const stale = { ...fresh, predictedPrice: 999,
    forecastAvailability: 'stale', forecastOriginDate: '2026-12-18',
    forecastData: [{ date: '2026-11-16', horizon: 'daily', actual: 120, predicted: null }, ...fresh.forecastData] };
  let fileExists = true;
  const disk = {
    existsSync: value => !value.endsWith('.json') || fileExists,
    statSync: () => ({ ctimeMs: start, mtimeMs: start }),
    readFileSync: () => { diskReads++; return JSON.stringify([stale]); },
    writeFileSync: () => {},
  };
  const protocol = {
    request(url, options, onResponse) {
      assert.equal(new URL(url).hostname, 'fixture.example.test');
      assert.equal(new URL(url).pathname, '/functions/v1/foodcast-v2/products');
      assert.equal(new URL(url).searchParams.get('publication_day'), '2026-12-19');
      nativeReads++;
      const outgoing = new EventEmitter();
      outgoing.end = () => queueMicrotask(() => {
        if (mode === 'offline') {
          outgoing.emit('error', new Error('fixture disconnect'));
        } else {
          const response = Object.assign(new EventEmitter(), { statusCode: 200, headers: { 'x-foodcast-publication-contract': 'dated-v2' } });
          onResponse(response);
          response.emit('data', Buffer.from(JSON.stringify([mode === 'fresh' ? fresh : stale])));
          response.emit('end');
        }
        outgoing.emit('close');
      });
      return outgoing;
    },
  };
  const globals = {
    Date: class extends Date {
      constructor(...args) { super(...(args.length ? args : [now])); }
      static now() { return now; }
    },
    process: {
      env: { NEXT_PUBLIC_SUPABASE_URL: 'https://fixture.example.test', NEXT_PUBLIC_SUPABASE_ANON_KEY: 'fixture-key' },
      cwd: () => '/fixture',
      getBuiltinModule: name => ({ https: protocol, http: protocol, fs: disk, path })[name],
    },
    Buffer, setTimeout, clearTimeout,
  };
  const data = loadData(globals);
  const [offline] = await data.fetchProducts();
  assert.equal(offline.currentPrice, 120);
  assert.equal(offline.forecastAvailability, 'stale');
  assert.equal(offline.predictedPrice, null);
  assert.equal(offline.dailyForecast.length, 0);
  assert.equal(offline.forecastData.length, 1);
  assert.equal(offline.forecastData[0].actual, 120);
  assert.equal(diskReads, 1);
  assert.equal(nativeReads, 1);

  now += 59_999;
  mode = 'fresh';
  assert.equal((await data.fetchProducts())[0].predictedPrice, null);
  assert.equal(nativeReads, 1);
  now++;
  const group = await Promise.all([data.fetchProducts(), data.fetchProducts(), data.fetchProducts()]);
  assert.ok(group.every(([row]) => row.predictedPrice === 146 && row.forecastOriginDate === '2026-12-19'));
  assert.equal(nativeReads, 2, 'all callers join the same new publication request');
  assert.equal(diskReads, 1);

  now += 61_000;
  assert.equal((await data.fetchProducts())[0].predictedPrice, 146);
  assert.equal(nativeReads, 2, 'a current issue does not repeatedly bypass the snapshot cache');

  mode = 'stale';
  fileExists = false;
  const colder = loadData(globals);
  const [first] = await colder.fetchProducts();
  assert.equal(first.predictedPrice, null);
  assert.equal(nativeReads, 3, 'a genuinely cold stale response is itself the publication check');
});


const datedHeader = { 'X-Foodcast-Publication-Contract': 'dated-v2' };
const versionFixtureEnv = { NEXT_PUBLIC_SUPABASE_URL: 'https://fixture.invalid', NEXT_PUBLIC_SUPABASE_ANON_KEY: 'fixture-anon' };
function legacyNext(fetch) {
  return loadModule('app/api/dashboard/products/route.ts', {}, { fetch, process: { env: versionFixtureEnv } });
}

test('unchanged v1 Edge → original same-origin dashboard keeps positive legacy arithmetic and strips extra fields', async () => {
  const item = { product_name: 'Fixture garlic', product_variant: 'A', origin: 'Local', unit: 'kg',
    product_category: 'Vegetables', report_date: '2026-12-18', price_index: 100 };
  const observedRpc = [];
  const v1 = edgeHandler(({table}) => {
    observedRpc.push(table);
    return { data: { rows: [{ first_row: item, last_row: item, meta: { id: 'one' },
      recent_prices: [100], prediction_prices: [115] }] }, error: null };
  }, undefined, 1);
  const requests = [];
  const next = legacyNext(async (url, init) => {
    requests.push([String(url), init.method, init.redirect, init.cache]);
    assert.equal(init.headers.Authorization, 'Bearer fixture-anon');
    const result = await v1(new Request(url, init));
    assert.equal(result.headers.has('X-Foodcast-Publication-Contract'), false);
    const [row] = await result.json();
    return Response.json([{ ...row, extra: 'must not reach old browser' }]);
  });
  const result = await next.GET();
  assert.equal(result.status, 200);
  assert.equal(result.headers.get('cache-control'), 'no-store, max-age=0');
  const [row] = await result.json();
  assert.equal(row.forecastSource, 'model');
  assert.equal(row.forecastDate, '2026-12-19');
  assert.equal(row.currentPrice, 100); assert.equal(row.predictedPrice, 115);
  // This is the old Home calculation, which turns null into a false -100%.
  assert.equal((row.predictedPrice - row.currentPrice) / row.currentPrice * 100, 15);
  assert.equal(Object.hasOwn(row, 'forecastAvailability'), false);
  assert.equal(Object.hasOwn(row, 'extra'), false);
  assert.deepEqual(observedRpc, ['dashboard_product_summary']);
  assert.deepEqual(requests, [['https://fixture.invalid/functions/v1/foodcast/dashboard-products', 'GET', 'error', 'no-store']]);
});

test('legacy dashboard never emits null, an invented zero or a v2 DTO, even to a cached old tab', async () => {
  const valid = { id: 'item', name: 'Fixture', forecastSource: 'model', currentPrice: 100, predictedPrice: 115,
    lastActualDate: '2026-12-16', forecastDate: '2026-12-20' }; // valid v1 fallback can have an independent origin
  const apply = async (rows, headers) => legacyNext(async () => Response.json(rows, {headers})).GET();
  const okay = await apply([valid, {...valid, forecastSource:'trend_fallback', predictedPrice:100, forecastDate:null}]);
  assert.equal(okay.status, 200); assert.equal((await okay.json()).length, 2);
  const mixed = await apply([valid, {...valid, predictedPrice:null}]);
  assert.equal(mixed.status, 200); assert.deepEqual(await mixed.json(), [valid]);
  assert.equal((await apply([valid, {...valid, forecastAvailability:'stale'}])).status, 503);
  for (const [rows, headers] of [
    [[{...valid, predictedPrice:null}]], [[{...valid, predictedPrice:0}]], [[{...valid, predictedPrice:'115'}]],
    [[{...valid, forecastAvailability:'stale'}]], [[valid], datedHeader], [[{...valid, forecastDate:'2026-02-31'}]],
    [[{...valid, forecastSource:'unknown'}]], [[], {}], [{ error:'unavailable' }, {}],
  ]) {
    const response = await apply(rows, headers);
    assert.equal(response.status, 503); assert.equal(response.headers.get('retry-after'), '30');
    assert.deepEqual(await response.json(), {error:'Legacy dashboard unavailable'});
  }
  const error = await legacyNext(async () => { throw new Error('fixture offline'); }).GET();
  assert.equal(error.status, 503);
});

test('new data adapter refuses unversioned, wrong-version and mislabelled v1 rows without a v1 price fallback', async () => {
  const old = {id:'item', name:'Fixture', currentPrice:100, predictedPrice:115, lastActualDate:'2026-12-18', forecastDate:'2026-12-19'};
  for (const [headers, expected] of [[{}, /Dated publication provider unavailable/],
    [{'X-Foodcast-Publication-Contract':'older'}, /Dated publication provider unavailable/],
    [datedHeader, /Invalid dated publication response/]]) {
    const urls=[];
    const data = loadData({ window:{}, AbortController, setTimeout, clearTimeout, process:{env:versionFixtureEnv},
      fetch: async (url, options) => { urls.push([url, options.redirect]); return Response.json([old], {headers}); } });
    await assert.rejects(data.fetchDashboardProducts(), expected);
    assert.deepEqual(urls, [['https://fixture.invalid/functions/v1/foodcast-v2/dashboard-products','error']]);
  }
});

test('new dashboard hook uses a separate same-origin URL and ignores a poisoned pre-contract local product cache', async () => {
  const swr=[], transport=[];
  let header={}; let diskReads=0;
  const hooks=loadModule('app/lib/hooks.ts', { react:{}, swr: (key, fetcher, opts) => { swr.push({key,fetcher,opts}); return {}; },
    './data':{}, './rolling-periods':loadModule('app/lib/rolling-periods.ts') }, {
    window:{}, localStorage:{getItem:() => {diskReads++; return JSON.stringify({data:[{predictedPrice:123}],expiry:Date.now()+86400000});}},
    fetch:async (url, opts) => {transport.push([url,opts.redirect,opts.cache]); return Response.json([], {headers:header});}
  });
  hooks.useDashboardProducts([]); hooks.useProducts();
  assert.equal(swr[1].opts.fallbackData, undefined); assert.equal(diskReads, 0);
  await assert.rejects(swr[0].fetcher(), /Dated dashboard unavailable/);
  header=datedHeader; assert.deepEqual(await swr[0].fetcher(), []);
  assert.deepEqual(transport,[['/api/v2/dashboard/products','error','no-store'],['/api/v2/dashboard/products','error','no-store']]);
});

test('dated provider is explicitly read-only and rejects other v1 routes without querying the database', async () => {
  const v2=edgeHandler(() => assert.fail('No provider call for wrong method or scope'), undefined, 2);
  for (const [path, method, status] of [['products','POST',405],['dashboard-products','DELETE',405],
    ['about-counts','GET',405],['news','GET',404],['forecast-status','GET',404],['unknown','POST',404]]) {
    const r=await v2(new Request('https://fixture.invalid/functions/v1/foodcast-v2/'+path,{method}));
    assert.equal(r.status,status); assert.equal(await r.text(),'');
  }
  for (const path of ['/unknown/products', '/products', '/foodcast/products', '/functions/v1/foodcast/products',
    '/functions/v1/foodcast-v2/unknown/products', '/foodcast-v2/nested/dashboard-products', '/foodcast-v2//about-counts',
    '/foodcast-v2/products/', '/foodcast-v2/products-extra', '/foodcast-v2/unknown%2Fproducts']) {
    for (const method of ['GET','OPTIONS']) {
      const res = await v2(new Request('https://fixture.invalid'+path,{method})); assert.equal(res.status,404,path);
    }
  }
  for (const prefix of ['/foodcast-v2/', '/functions/v1/foodcast-v2/']) {
    assert.equal((await v2(new Request('https://fixture.invalid'+prefix+'products?publication_day=2026-12-19',
      {method:'POST'}))).status,405);
  }
  const preflight=await v2(new Request('https://fixture.invalid/functions/v1/foodcast-v2/products',{method:'OPTIONS'}));
  assert.equal(preflight.ok,true);
  assert.match(preflight.headers.get('access-control-expose-headers'),/X-Foodcast-Publication-Contract/i);
});

test('dated native server adapter never follows a redirect or interprets an unmarked response body', async () => {
  for (const [statusCode, headers] of [[302, {location:'/functions/v1/foodcast/dashboard-products'}],[304,{}],
    [200,{}],[404,{'x-foodcast-publication-contract':'dated-v2'}]]) {
    const paths=[]; let resumed=0;
    const protocol={request(url, opts, accept) { paths.push(String(url));
      const req=new EventEmitter();
      req.end=()=>queueMicrotask(()=>{const res=Object.assign(new EventEmitter(),{statusCode,headers,resume(){resumed++;}});
        accept(res);req.emit('close');});return req;
    }};
    const data=loadData({process:{env:versionFixtureEnv,getBuiltinModule:name=>({https:protocol,http:protocol})[name]},Buffer,setTimeout,clearTimeout});
    await assert.rejects(data.fetchDashboardProducts(), /redirect rejected|Dated publication provider unavailable/);
    assert.equal(resumed,1); assert.deepEqual(paths,['https://fixture.invalid/functions/v1/foodcast-v2/dashboard-products']);
  }
});

test('About does not treat scalar-looking headers on an old provider as dated v2 counts', async () => {
  const about=loadModule('app/lib/about-counts.server.ts',{'server-only':{}},{process:{env:versionFixtureEnv},
    fetch:async () => new Response(null,{headers:{'X-Foodcast-Catalog-Product-Count':'99','X-Foodcast-Forecast-Row-Count':'88'}})});
  assert.deepEqual(JSON.parse(JSON.stringify(await about.fetchAboutCounts())), {catalogProductCount:null,forecastRowCount:null});
});


test('public v2 reads request only the anonymous role; upstream error details never reach HTTP or logs', async () => {
  const logs=[]; const spy={ error:(...args)=>logs.push(args) };
  const v2=edgeHandler(() => { throw { message:'internal fixture diagnostic', details:'private diagnostic detail',
    hint:'internal fixture hint', code:'fixturecode', status:503, cause:new Error('fixture cause') }; },
    undefined,2,spy);
  const res=await v2(new Request('https://example.invalid/foodcast-v2/products'));
  assert.equal(res.status,503);assert.deepEqual(await res.json(),{error:'Dated publication unavailable'});
  assert.deepEqual(logs,[['Dated publication read failed',503]]);
  const queries=[];let clients=0;
  const upstream=loadModule('../supabase/functions/foodcast-v2/upstream.ts', {
    'https://esm.sh/@supabase/supabase-js@2.42.0':{createClient:()=>{clients++;}},
  }, {Deno:{env:{get:key=>{queries.push(key);return key === 'SUPABASE_URL' ? 'https://fixture.invalid' : undefined;}}}});
  assert.throws(()=>upstream.createSupabaseClient(),/Dated publication client unavailable/);
  assert.equal(clients,0);assert.deepEqual(queries,['SUPABASE_URL','SUPABASE_ANON_KEY']);
});
