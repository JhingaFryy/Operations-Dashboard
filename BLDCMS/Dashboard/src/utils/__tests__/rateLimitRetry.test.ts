import { test } from 'node:test';
import assert from 'node:assert/strict';

import { getErrorMessage, rateLimitMessage, rateLimitScope, retryAfterSeconds } from '../apiError.js';
import { retryWhenRefusedLocally } from '../rateLimitRetry.js';

async function rejects(promise: Promise<unknown>, check: (err: unknown) => boolean = () => true) {
  try { await promise; } catch (err) { assert.ok(check(err), 'unexpected error'); return; }
  assert.ok(false, 'expected a rejection');
}

const tooMany = (retryAfter?: string, scope?: string) => Object.assign(new Error('Request failed with status code 429'), {
  response: {
    status: 429,
    headers: { ...(retryAfter === undefined ? {} : { 'retry-after': retryAfter }), ...(scope ? { 'x-ratelimit-scope': scope } : {}) },
    data: { detail: 'Too many requests. Please try again later.' }
  }
});
const noSleep = { sleep: async () => {} };

test('429 wait comes from Retry-After, with a conservative default', () => {
  assert.equal(retryAfterSeconds(tooMany('181', 'local')), 181);
  assert.equal(retryAfterSeconds(tooMany()), 30);
  assert.equal(retryAfterSeconds(tooMany('nonsense')), 30);
  assert.equal(retryAfterSeconds({ response: { status: 500 } }), null);
});

test('scope tells local throttling from eMudhra throttling', () => {
  assert.equal(rateLimitScope(tooMany('3', 'local')), 'local');
  assert.equal(rateLimitScope(tooMany('3', 'upstream')), 'upstream');
  assert.equal(rateLimitScope(tooMany('3')), null);
  assert.match(getErrorMessage(tooMany('12', 'local'), 'fb'), /not processed.*about 12 seconds/);
  assert.match(getErrorMessage(tooMany('40', 'upstream'), 'fb'), /eMudhra's signing service is busy.*about 40 seconds/);
  assert.match(rateLimitMessage(181), /about 4 minutes/);
});

test('a LOCAL 429 is repeated after Retry-After (+backoff), then succeeds', async () => {
  const waits: number[] = [];
  let calls = 0;
  const result = await retryWhenRefusedLocally(async () => { calls += 1; if (calls < 3) throw tooMany('2', 'local'); return 'ok'; },
    { sleep: async (ms) => { waits.push(ms); } });
  assert.equal(result, 'ok'); assert.equal(calls, 3); assert.deepEqual(waits, [2500, 3000]);
});

test('bounded: gives up after maxRetries and rethrows the 429', async () => {
  let calls = 0;
  await rejects(retryWhenRefusedLocally(async () => { calls += 1; throw tooMany('1', 'local'); }, noSleep),
    (err) => retryAfterSeconds(err) === 1);
  assert.equal(calls, 3);
});

test('never repeats: upstream throttling, unmarked 429, long waits, timeouts, 5xx', async () => {
  for (const failure of [tooMany('2', 'upstream'), tooMany('2'), tooMany('180', 'local'),
    Object.assign(new Error('timeout of 15000ms exceeded'), { code: 'ECONNABORTED' }),
    Object.assign(new Error('x'), { response: { status: 502 } })]) {
    let calls = 0;
    await rejects(retryWhenRefusedLocally(async () => { calls += 1; throw failure; },
      { sleep: async () => { throw new Error('must not wait'); } }));
    assert.equal(calls, 1);
  }
});
