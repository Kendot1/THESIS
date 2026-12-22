import test from 'node:test';
import assert from 'node:assert/strict';
import { loadTs } from './load-ts.mjs';

const selected = { category: 'Eggs', name: 'Chicken Egg', variant: 'Large', origin: 'Local', unit: 'piece' };
const key = (product) => [product.category, product.name, product.variant, product.origin, product.unit].join('||');
const entry = (product, id, hits, horizon = 'daily') => ({
  model_run_id: 'saved-run', series_key: key(product), commodity_id: id, forecast_horizon: horizon,
  method: 'out_of_sample_picp', status: 'valid', target_coverage: 95,
  empirical_coverage: hits, covered_count: hits, sample_count: 100,
});
const records = [
  entry({ ...selected, unit: 'kg' }, 'egg-kg', 76),
  entry(selected, 'egg-piece', 51, 'weekly'),
  entry(selected, 'egg-piece', 92),
];

function handler(artifact, registry) {
  return loadTs('../app/api/forecast/confidence/route.ts', {
    '../../../lib/confidence-registry.server': {
      loadActiveModelPicpArtifact: async () => artifact && ({ activeRunId: 'saved-run', artifact: { records: artifact } }),
      approvedConfidenceRegistry: async () => registry,
    },
  }).GET;
}
async function badgeRequest(get, params) {
  const query = new URLSearchParams({ ...selected, horizon: 'daily', scope: 'historical-picp', ...params });
  const response = await get(new Request('http://localhost/api/forecast/confidence?' + query));
  assert.equal(response.status, 200);
  return (await response.json()).evidence;
}

for (const [source, get] of [
  ['artifact', handler(records, [])],
  ['registry', handler(null, records)],
  ['registry after nonmatching artifact', handler([records[0]], records)],
]) {
  test(source + ': select the full series and horizon, with or without its ID', async () => {
    for (const params of [{}, { commodityId: 'egg-piece' }]) {
      const evidence = await badgeRequest(get, params);
      assert.equal(evidence.kind, 'historicalpicp');
      assert.equal(evidence.value, 92);
      assert.match(evidence.evidenceId, /:egg-piece:daily:/);
    }
    assert.equal((await badgeRequest(get, { horizon: 'weekly' })).value, 51);
  });
  test(source + ': never substitute another product identity or a conflicting ID', async () => {
    for (const params of [
      { commodityId: 'egg-kg' }, { commodityId: 'unknown-id' },
      { unit: 'other', commodityId: 'egg-piece' }, { category: 'Unknown' },
      { name: 'Other' }, { variant: 'Other' }, { origin: 'Imported' }, { unit: 'dozen' },
      { horizon: 'monthly' },
    ]) {
      const evidence = await badgeRequest(get, params);
      assert.equal(evidence.kind, 'unavailable', JSON.stringify(params));
      assert.equal(evidence.value, null);
    }
  });
}

test('an empty artifact and registry leave historical confidence unavailable', async () => {
  assert.equal((await badgeRequest(handler(null, []), {})).value, null);
});