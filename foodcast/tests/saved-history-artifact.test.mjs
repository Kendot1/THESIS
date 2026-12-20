import assert from 'node:assert/strict';
import test from 'node:test';
import { createSavedHistoryArtifactReader } from '../app/lib/saved-history-artifact.mjs';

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
