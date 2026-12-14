import { test } from 'node:test';
import assert from 'node:assert/strict';

import { describeFailedLookups, settleLookups } from '../filterLookups.js';
import { canViewUserDirectory } from '../sectionCapability.js';

const forbidden = () => Promise.reject(Object.assign(new Error('Request failed with status code 403'), { response: { status: 403 } }));

test('a user-directory 403 keeps every other lookup', async () => {
  const { results, failed } = await settleLookups<{ sections: number[]; equipment: number[]; users: number[] }>({
    sections: () => Promise.resolve([1, 2]),
    equipment: () => Promise.resolve([3]),
    users: forbidden
  });
  assert.deepEqual(results, { sections: [1, 2], equipment: [3] });
  assert.deepEqual(failed, ['users']);
});

test('a skipped request is neither a result nor a failure', async () => {
  const { results, failed } = await settleLookups<{ sections: number[]; users: number[] }>({
    sections: () => Promise.resolve([1]),
    users: undefined
  });
  assert.deepEqual(results, { sections: [1] });
  assert.deepEqual(failed, []);
});

test('partial network failures are all named, in request order', async () => {
  const offline = () => Promise.reject(new Error('Network Error'));
  const { results, failed } = await settleLookups<{ a: number; b: number; c: number }>({ a: offline, b: () => Promise.resolve(2), c: offline });
  assert.deepEqual(results, { b: 2 });
  assert.deepEqual(failed, ['a', 'c']);
});

test('failure notice wording', () => {
  assert.equal(describeFailedLookups(['Equipment']), 'Equipment');
  assert.equal(describeFailedLookups(['Sections', 'Equipment']), 'Sections and Equipment');
  assert.equal(describeFailedLookups(['Sections', 'Equipment', 'Locomotives']), 'Sections, Equipment and Locomotives');
});

test('user directory visibility mirrors backend require_users_view', () => {
  assert.equal(canViewUserDirectory({ role: 'Admin' }), true);
  assert.equal(canViewUserDirectory({ role: 'Supervisor', capabilities: { is_planning_section: true } }), true);
  assert.equal(canViewUserDirectory({ role: 'Supervisor', capabilities: { is_planning_section: false, can_perform_checksheet_work: true } }), false);
  // An older backend that sends no capabilities: a Supervisor is a maintenance account -> not allowed.
  assert.equal(canViewUserDirectory({ role: 'Supervisor' }), false);
  assert.equal(canViewUserDirectory({ role: 'Technician' }), false);
  assert.equal(canViewUserDirectory(null), false);
});
