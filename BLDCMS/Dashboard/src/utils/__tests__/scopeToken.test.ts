import { test } from 'node:test';
import assert from 'node:assert/strict';
import { isScopeConflict, scopeHeaders, SCOPE_HEADER } from '../scopeToken.js';

test('scope header only when a scope version is known', () => {
  assert.deepEqual(scopeHeaders(2), { [SCOPE_HEADER]: '2' });
  assert.equal(scopeHeaders(null), undefined);
  assert.equal(scopeHeaders(undefined), undefined);
});

test('recognises a revised-scope refusal in both server shapes, and nothing else', () => {
  const err = (status: number, detail: unknown) => ({ response: { status, data: { detail } } });
  assert.equal(isScopeConflict(err(409, { code: 'SCOPE_CHANGED', message: 'x' })), true);
  assert.equal(isScopeConflict(err(409, 'Schedule mismatch: checksheet 5 was superseded')), true);
  assert.equal(isScopeConflict(err(409, 'This section has already been signed.')), false);
  assert.equal(isScopeConflict(err(400, { code: 'SCOPE_CHANGED' })), false);
  assert.equal(isScopeConflict(new Error('x')), false);
});
