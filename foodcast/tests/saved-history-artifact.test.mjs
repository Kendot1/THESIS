import assert from 'node:assert/strict';
import test from 'node:test';
import { createSavedHistoryArtifactReader } from '../app/lib/saved-history-artifact.mjs';
import {
  archivedDailyBacktest, BACKTEST_SOURCE, backtestIdentityFromQuery, backtestLookup, readBacktestPoints,
} from '../app/lib/forecast-backtest.ts';

const file = '/app/artifacts/accuracy/saved_predictions.csv';
const otherFile = '/another-app/artifacts/accuracy/saved_predictions.csv';
const initial = {
  isFile: () => true, dev: 1n, ino: 2n, size: 10n, mtimeNs: 3n, ctimeNs: 4n,
};

function fixture() {
  const files = new Map([[file, { text: 'first', state: initial }]]);
  let reads = 0;
  let afterRead = () => {};
  const errors = [];
  const statFile = (path) => {
    if (!files.has(path)) throw Object.assign(new Error('missing'), { code: 'ENOENT' });
    return files.get(path).state;
  };
  const readText = (path) => {
    reads++;
    const text = files.get(path).text;
    afterRead(path);
    return text;
  };
  const read = createSavedHistoryArtifactReader({ statFile, readText, parse: (text) => [text], onError: (error) => errors.push(error) });
  return { files, read, reads: () => reads, onRead: (callback) => { afterRead = callback; }, errors };
}

test('reuses rows only while the exact file snapshot still exists', () => {
  const f = fixture();
  assert.deepEqual(f.read(file), ['first']);
  assert.deepEqual(f.read(file), ['first']);
  assert.equal(f.reads(), 1);
  f.files.delete(file);
  assert.deepEqual(f.read(file), []);
  assert.equal(f.errors.length, 0);
  f.files.set(file, { text: 'restored', state: initial });
  assert.deepEqual(f.read(file), ['restored']);
});

test('reloads for a different artifact path or replacement with the same mtime', () => {
  const f = fixture();
  assert.deepEqual(f.read(file), ['first']);
  f.files.set(file, { text: 'replacement', state: { ...initial, ctimeNs: 5n } });
  assert.deepEqual(f.read(file), ['replacement']);
  f.files.set(otherFile, { text: 'other file', state: { ...initial, ctimeNs: 5n } });
  assert.deepEqual(f.read(otherFile), ['other file']);
  f.files.set(otherFile, { text: 'atomic swap', state: { ...initial, ino: 3n, ctimeNs: 5n } });
  assert.deepEqual(f.read(otherFile), ['atomic swap']);
});

test('drops an old cache and does not use a partially replaced snapshot', () => {
  const f = fixture();
  assert.deepEqual(f.read(file), ['first']);
  f.files.set(file, { text: 'started', state: { ...initial, ctimeNs: 10n } });
  f.onRead(() => f.files.set(file, { text: 'finished', state: { ...initial, ctimeNs: 11n } }));
  assert.deepEqual(f.read(file), []);
  f.onRead(() => {});
  assert.deepEqual(f.read(file), ['finished']);
});

test('directories and failed reads return no historical rows', () => {
  const f = fixture();
  assert.deepEqual(f.read(file), ['first']);
  f.files.set(file, { state: { ...initial, isFile: () => false } });
  assert.deepEqual(f.read(file), []);
  f.files.set(file, { text: 'blocked', state: { ...initial, ctimeNs: 12n } });
  f.onRead(() => { throw Object.assign(new Error('unreadable'), { code: 'EACCES' }); });
  assert.deepEqual(f.read(file), []);
  assert.equal(f.errors.length, 1);
});

const archiveHeader = ["horizon_name", "series", "forecast_origin", "target_start", "target_end", "lead",
  "legacy_horizon_name", "actual", "incumbent_served", "latest_feature_date", "fallback"];
const identity = "Produce||Test Bean||Loose||Local||kg";
const row = (overrides = {}) => {
  const data = {
    series: identity, horizon_name: "daily_7d", legacy_horizon_name: "daily_14d", lead: "1",
    forecast_origin: "2025-01-02", target_start: "2025-01-03", target_end: "2025-01-03",
    latest_feature_date: "2025-01-01", actual: "19.25", incumbent_served: "18.50", fallback: "False",
    ...overrides,
  };
  return archiveHeader.map(field => data[field]);
};
const savedPoint = { asOf: "2025-01-02", latestFeatureDate: "2025-01-01",
  targetDate: "2025-01-03", actual: 19.25, predicted: 18.5 };

test("backtest lookup requires all five product fields with no substring or implicit variant match", () => {
  const selection = backtestLookup({ category: "Produce", name: "Test Bean", variant: "Loose", origin: "Local", unit: "kg" });
  assert.equal(selection.identity, identity);
  const query = new URL(selection.url, "http://example.test").searchParams;
  assert.equal(backtestIdentityFromQuery(query), identity);
  for (const [idx, field] of ["category", "name", "variant", "origin", "unit"].entries()) {
    const different = new URLSearchParams(query);
    different.set(field, ["Other", "Test", "Standard", "Imported", "g"][idx]);
    assert.notEqual(backtestIdentityFromQuery(different), identity);
    different.delete(field);
    assert.equal(backtestIdentityFromQuery(different), null);
  }
  query.append("origin", "Imported");
  assert.equal(backtestIdentityFromQuery(query), null);
  const fallback = backtestLookup({ category: "Produce", name: "Test Bean", variant: "", origin: "", unit: "kg" });
  assert.equal(fallback.identity, "Produce||Test Bean||Standard||Unknown||kg");
  assert.equal(backtestLookup({ category: "Produce", name: "Test Bean", variant: "Loose", origin: "Local", unit: "unknown" }), null);
});

test("daily backtest pairs compare the exact saved actual and prediction at the declared next-day lead", () => {
  const rows = archivedDailyBacktest([archiveHeader,
    row({ forecast_origin: "2025-01-03", target_start: "2025-01-04", target_end: "2025-01-04", actual: "20", incumbent_served: "20.75" }),
    row(),
    row({ series: "Produce||Test Bean||Loose||Imported||kg", incumbent_served: "29.99" }),
  ]);
  assert.deepEqual(rows.filter(r => r.identity === identity).map(r => r.point), [
    savedPoint,
    { ...savedPoint, asOf: "2025-01-03", targetDate: "2025-01-04", actual: 20, predicted: 20.75 },
  ]);
  assert.equal(rows.find(r => r.identity.endsWith("Imported||kg")).point.predicted, 29.99);
});

test("backtest rejects noncausal date fields and wrong or unsupported contracts", () => {
  const invalid = [
    { latest_feature_date: "2025-01-03" },
    { forecast_origin: "2025-01-03" },
    { forecast_origin: "2025-01-01" },
    { target_start: "2025-02-30", target_end: "2025-02-30", forecast_origin: "2025-02-28" },
    { forecast_origin: "2026-10-05", target_start: "2026-10-06", target_end: "2026-10-06" },
    { target_end: "2025-01-04" },
    { horizon_name: "weekly_4w" },
    { legacy_horizon_name: "rolling_daily7_weekly4_monthly30_v2" },
    { lead: "2" },
    { series: "Produce||Test Bean||Loose||Local" },
    { fallback: "True" },
  ];
  for (const change of invalid) assert.deepEqual(archivedDailyBacktest([archiveHeader, row(change)]), [], JSON.stringify(change));
});

test("missing, nonfinite, and zero prices cannot become backtest chart points", () => {
  for (const field of ["actual", "incumbent_served"]) {
    for (const value of ["", "0", "-1", "NaN", "Infinity"]) {
      assert.deepEqual(archivedDailyBacktest([archiveHeader, row({ [field]: value })]), []);
    }
  }
  assert.deepEqual(archivedDailyBacktest([archiveHeader.slice(0, -1), row()]), []);
  assert.deepEqual(archivedDailyBacktest([[...archiveHeader, "series"], [...row(), identity]]), []);
});

test("a duplicate archive target is withheld rather than resolved by ordering or overwritten", () => {
  for (const collision of [row({ incumbent_served: "25" }), row({ actual: "" }), row()]) {
    const validLater = row({ forecast_origin: "2025-01-03", target_start: "2025-01-04", target_end: "2025-01-04" });
    for (const rows of [[row(), collision], [collision, row()]]) {
      const parsed = archivedDailyBacktest([archiveHeader, ...rows, validLater]);
      assert.deepEqual(parsed.map(r => r.point.targetDate), ["2025-01-04"]);
    }
  }
});

test("chart only admits a correctly scoped archived response with sorted unique paired targets", () => {
  const archived = { ...BACKTEST_SOURCE, identity, points: [savedPoint] };
  assert.deepEqual(readBacktestPoints(archived, identity), [savedPoint]);
  for (const change of [
    { identity: identity.replace("Local", "Imported") },
    { kind: "live_issued" },
    { horizon: "weekly" },
    { lead: 2 },
    { modelId: "latest-serving-checkpoint" },
    { points: [savedPoint, savedPoint] },
    { points: [{ ...savedPoint, latestFeatureDate: "2025-01-03" }] },
    { points: [{ ...savedPoint, actual: "19.25" }] },
  ]) assert.deepEqual(readBacktestPoints({ ...archived, ...change }, identity), []);
});
