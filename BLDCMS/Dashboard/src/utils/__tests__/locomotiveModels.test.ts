import { test } from 'node:test';
import assert from 'node:assert/strict';

import { LOCOMOTIVE_MODELS, isValidLocoNumber, locomotivePermissions, technologiesForModel } from '../locomotiveModels.js';

test('each canonical model offers exactly its own technology', () => {
  assert.deepEqual(LOCOMOTIVE_MODELS.map((m) => m.model), ['WAG9HC', 'WAP-7', 'WAP-5', 'WAP-4']);
  assert.deepEqual(technologiesForModel('WAP-4'), ['CONVENTIONAL']);
  assert.deepEqual(technologiesForModel('WAG9HC'), ['3_PHASE']);
  assert.deepEqual(technologiesForModel('WAP-7'), ['3_PHASE']);
  assert.deepEqual(technologiesForModel('WAP-5'), ['3_PHASE']);
  assert.deepEqual(technologiesForModel('WAP8'), []);
  assert.deepEqual(technologiesForModel(''), []);
});

test('locomotive numbers must be 4-10 digits after trimming', () => {
  for (const ok of ['42275', ' 42275 ', '1234', '1234567890']) assert.equal(isValidLocoNumber(ok), true, ok);
  for (const bad of ['', '123', '42A75', '4227-5', '12345678901']) assert.equal(isValidLocoNumber(bad), false, bad);
});

test('page permissions come from the server capabilities', () => {
  const shift = { role: 'Supervisor', capabilities: { can_manage_locomotives: true, can_administer_locomotives: false } };
  const m1 = { role: 'Supervisor', capabilities: { can_manage_locomotives: false, can_administer_locomotives: false } };
  const admin = { role: 'Admin', capabilities: { can_manage_locomotives: true, can_administer_locomotives: true } };
  assert.deepEqual(locomotivePermissions(shift), { canManage: true, canAdminister: false });
  assert.deepEqual(locomotivePermissions(m1), { canManage: false, canAdminister: false });
  assert.deepEqual(locomotivePermissions(admin), { canManage: true, canAdminister: true });
  // A server without the keys: only Admin, as before.
  assert.deepEqual(locomotivePermissions({ role: 'Supervisor', capabilities: {} }), { canManage: false, canAdminister: false });
  assert.deepEqual(locomotivePermissions({ role: 'Admin' }), { canManage: true, canAdminister: true });
  assert.deepEqual(locomotivePermissions(null), { canManage: false, canAdminister: false });
});
