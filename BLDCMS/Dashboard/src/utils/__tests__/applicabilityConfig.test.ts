import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  editorDefaults, groupApplicability, hasChanges, sortVariants, stagesForTemplate, summarizeChanges, toggleVariant,
  type ApplicabilityRow,
} from '../applicabilityConfig.js';

const row = (id: number, variant: string, opts: Partial<ApplicabilityRow> = {}): ApplicabilityRow => ({
  id, template_id: 340, schedule_family: 'MINOR', schedule_variant: variant, workflow_stage_type: 'SCHEDULE_INSPECTION',
  is_required: true, is_active: true, ...opts,
});

test('five identical variant rows are one group with one configuration', () => {
  const groups = groupApplicability([row(5, 'IC0'), row(1, 'IA'), row(3, 'IB'), row(2, 'IA0'), row(4, 'IC')]);
  assert.equal(groups.length, 1);
  assert.equal(groups[0].uniform, true);
  assert.deepEqual(groups[0].activeVariants, ['IA', 'IA0', 'IB', 'IC', 'IC0']);
  assert.deepEqual(groups[0].configurations, [{ required: true, active: true, variants: ['IA', 'IA0', 'IB', 'IC', 'IC0'], ids: [1, 2, 3, 4, 5] }]);
});

test('different required/active states stay distinguishable (production template 388 shape)', () => {
  const g = groupApplicability([row(1, 'IA', { is_active: false }), row(2, 'IA0'), row(3, 'IB', { is_active: false }), row(4, 'IC'), row(5, 'IC0')])[0];
  assert.equal(g.uniform, false);
  assert.deepEqual(g.configurations.map((c) => [c.active, c.variants]), [[true, ['IA0', 'IC', 'IC0']], [false, ['IA', 'IB']]]);
  const optional = groupApplicability([row(1, 'IA'), row(2, 'IB', { is_required: false })])[0];
  assert.deepEqual(optional.configurations.map((c) => [c.required, c.variants]), [[true, ['IA']], [false, ['IB']]]);
});

test('different templates and stages are never merged', () => {
  const groups = groupApplicability([
    row(1, 'IA'), row(2, 'IA', { template_id: 341 }), row(3, 'IA', { workflow_stage_type: 'TEST_BEFORE', template_id: 179 }),
    row(4, 'IA', { workflow_stage_type: 'TEST_AFTER', template_id: 179 }),
  ]);
  assert.deepEqual(groups.map((g) => g.key), ['179|MINOR|TEST_BEFORE', '179|MINOR|TEST_AFTER', '340|MINOR|SCHEDULE_INSPECTION', '341|MINOR|SCHEDULE_INSPECTION']);
});

test('variant selection helpers keep schedule order and support subsets', () => {
  assert.deepEqual(sortVariants(['IC0', 'IA', 'IB', 'IA']), ['IA', 'IB', 'IC0']);
  assert.deepEqual(toggleVariant(['IA', 'IC'], 'IB'), ['IA', 'IB', 'IC']);
  assert.deepEqual(toggleVariant(['IA', 'IB', 'IC'], 'IB'), ['IA', 'IC']);
});

test('editor defaults preselect the active variants and flag mixed required values', () => {
  assert.deepEqual(editorDefaults([row(1, 'IA'), row(2, 'IB', { is_active: false })]), { selected: ['IA'], required: true, mixedRequired: false });
  assert.deepEqual(editorDefaults([row(1, 'IA', { is_required: false }), row(2, 'IB', { is_required: false })]), { selected: ['IA', 'IB'], required: false, mixedRequired: false });
  assert.deepEqual(editorDefaults([row(1, 'IA'), row(2, 'IB', { is_required: false })]), { selected: ['IA', 'IB'], required: true, mixedRequired: true });
  assert.deepEqual(editorDefaults([]), { selected: [], required: true, mixedRequired: false });
});

test('save summary groups variants by what happens to them', () => {
  const changes = [{ schedule_variant: 'IA', action: 'UNCHANGED' }, { schedule_variant: 'IA0', action: 'CREATE' },
    { schedule_variant: 'IB', action: 'REACTIVATE' }, { schedule_variant: 'IC', action: 'UPDATE' }, { schedule_variant: 'IC0', action: 'DEACTIVATE' }];
  assert.deepEqual(summarizeChanges(changes), { added: ['IA0'], reactivated: ['IB'], updated: ['IC'], removed: ['IC0'], unchanged: ['IA'] });
  assert.equal(hasChanges(changes), true);
  assert.equal(hasChanges([{ schedule_variant: 'IA', action: 'UNCHANGED' }]), false);
});

test('a Minor performa is configured for Schedule Inspection only', () => {
  assert.deepEqual(stagesForTemplate({ minor_inspection_equipment_id: 253 }), ['SCHEDULE_INSPECTION']);
  assert.deepEqual(stagesForTemplate({ minor_inspection_equipment_id: null }), ['TEST_BEFORE', 'SCHEDULE_INSPECTION', 'TEST_AFTER']);
});
