import { test } from 'node:test';
import assert from 'node:assert/strict';

import { isTbtaLocoOnly, latestOnly, retainLocoSelection } from '../contextFilterOptions.js';

test('selected locomotive kept only while it is still an option', () => {
  assert.equal(retainLocoSelection('39131', ['39126', '39131']), '39131');
  assert.equal(retainLocoSelection('22562', ['39126', '39131']), '');
  assert.equal(retainLocoSelection('39131', []), '');
  assert.equal(retainLocoSelection('', ['39131']), '');
  assert.equal(retainLocoSelection('39131', undefined), '');
});

test('TB/TA empty state only for a locomotive-only TA/TB filter', () => {
  assert.equal(isTbtaLocoOnly({ view: 'tbta', loco: '39131', others: ['', '', undefined] }), true);
  assert.equal(isTbtaLocoOnly({ view: 'tbta', loco: '39131', others: ['', 'APPROVED'] }), false);
  assert.equal(isTbtaLocoOnly({ view: 'tbta', loco: '', others: [] }), false);
  assert.equal(isTbtaLocoOnly({ view: 'all', loco: '39131', others: [] }), false);
});

test('stale responses are ignored', () => {
  const gate = latestOnly();
  const first = gate.begin();
  const second = gate.begin();
  assert.equal(gate.isCurrent(first), false);
  assert.equal(gate.isCurrent(second), true);
});
