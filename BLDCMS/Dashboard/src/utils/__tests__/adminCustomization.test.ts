import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  apiErrorDetail,
  boundsProblem,
  boundsSummary,
  canonicalLocoModels,
  dependencySummary,
  describeChanges,
  filterEquipment,
  installedClientProblem,
  isRevisionRequired,
  lifecycleActions,
  meaningChanges,
  templateStatus,
} from '../adminCustomization.js';

/**
 * What the Admin configuration screens offer. The backend refuses anything these get wrong; these
 * tests pin that the screens do not walk an Admin into those refusals - and that Supervisors keep
 * exactly what they had.
 */

test('template status reads the server lifecycle and falls back to is_active for an older server', () => {
  assert.equal(templateStatus({ status: 'DRAFT' }), 'DRAFT');
  assert.equal(templateStatus({ status: 'INACTIVE', is_active: false }), 'INACTIVE');
  assert.equal(templateStatus({ lifecycle_status: 'ARCHIVED', is_active: false }), 'ARCHIVED');
  assert.equal(templateStatus({ is_active: true }), 'PUBLISHED');
  assert.equal(templateStatus({ is_active: false }), 'INACTIVE');
});

test('lifecycle actions follow the status, and only a draft can be published', () => {
  assert.ok(lifecycleActions({ status: 'DRAFT' }, true).includes('publish'));
  assert.ok(!lifecycleActions({ status: 'PUBLISHED' }, true).includes('publish'));
  assert.ok(lifecycleActions({ status: 'PUBLISHED' }, true).includes('newVersion'));
  assert.deepEqual(lifecycleActions({ status: 'ARCHIVED' }, true), ['preview', 'usage', 'duplicate', 'restore']);
});

test('a supervisor keeps metadata edit/delete on ordinary templates and gains nothing else', () => {
  assert.deepEqual(lifecycleActions({ status: 'PUBLISHED' }, false), ['edit', 'delete']);
  assert.deepEqual(lifecycleActions({ status: 'PUBLISHED', is_source_controlled: true }, false), []);
  assert.deepEqual(lifecycleActions({ status: 'DRAFT' }, false), []);
});

test('an unanswered field may change anything in place', () => {
  assert.deepEqual(meaningChanges({ field_type: 'number', has_checksheet_values: false }, { field_type: 'select' }), []);
});

test('an answered field needs a revision for format or meaning changes', () => {
  const answered = { field_type: 'number', unit: 'mm', min_value: 1, options: null, has_checksheet_values: true };
  assert.deepEqual(meaningChanges(answered, { field_type: 'select' }), ['field_type']);
  assert.deepEqual(meaningChanges(answered, { unit: 'in', min_value: 1 }), ['unit']);
  assert.deepEqual(meaningChanges(answered, { unit: ' mm ' }), []);
  assert.equal(describeChanges(['field_type', 'min_value']), 'input type, lower limit');
});

test('the free-text family stays in place, and options may be added but not removed', () => {
  const select = { field_type: 'select', options: 'OK, Not OK', has_checksheet_values: true };
  assert.deepEqual(meaningChanges(select, { field_type: 'radio' }), []);
  assert.deepEqual(meaningChanges(select, { options: 'Not OK, OK, Needs attention' }), []);
  assert.deepEqual(meaningChanges(select, { options: 'OK, Needs attention' }), ['options']);
});

test('bounds read like the rule they enforce', () => {
  assert.equal(boundsSummary({ min_value: 1, max_value: 2.5, max_inclusive: false, unit: 'mm' }), '1 ≤ value < 2.5 mm');
  assert.equal(boundsSummary({ min_value: 1 }), '1 ≤ value');
  assert.equal(boundsSummary({}), 'No limits');
  assert.equal(boundsProblem({ min_value: 3, max_value: 2 }), 'The lower limit is above the upper limit.');
  assert.equal(boundsProblem({ min_value: 2, max_value: 2, max_inclusive: false }), 'Equal limits must both be inclusive.');
  assert.equal(boundsProblem({ field_type: 'numeric_range' }), null, 'legacy limit-less ranges stay editable');
  assert.equal(boundsProblem({ min_value: 1, max_value: 2 }), null);
});

test('structured refusals are recognised and other errors are not', () => {
  const revision = { response: { data: { detail: { code: 'FIELD_REVISION_REQUIRED', message: 'x', changed: ['unit'] } } } };
  assert.equal(isRevisionRequired(revision), true);
  assert.deepEqual(apiErrorDetail(revision)?.changed, ['unit']);
  assert.equal(isRevisionRequired({ response: { data: { detail: 'Field not found' } } }), false);
  assert.equal(apiErrorDetail(new Error('network')), null);
});

test('locomotive models are stored in canonical form', () => {
  assert.deepEqual(canonicalLocoModels('wap-7, WAG-9  WAP7'), ['WAP7', 'WAG9']);
  assert.deepEqual(canonicalLocoModels('  '), []);
});

test('equipment search and the dependency sentence', () => {
  const rows = [
    { equipment_code: 'HRPT-1', equipment_name: 'HR Pantograph', is_active: true },
    { equipment_code: 'TMB-9', equipment_name: 'Blower', description: 'TM cooling', is_active: false },
  ];
  assert.deepEqual(filterEquipment(rows, 'cooling', 'all').map((r) => r.equipment_code), ['TMB-9']);
  assert.deepEqual(filterEquipment(rows, '', 'active').map((r) => r.equipment_code), ['HRPT-1']);
  assert.deepEqual(filterEquipment(rows, 'hr', 'inactive'), []);
  assert.equal(
    dependencySummary({ mapping_count: 1, active_mapping_count: 1, template_count: 2, active_template_count: 1,
      checksheet_count: 5, open_checksheet_count: 1, deletable: false }),
    '1 active section mapping(s) will be switched off; 2 template(s) stay as they are; 5 checksheet(s) keep their history (1 still open).',
  );
  assert.equal(dependencySummary({ mapping_count: 0, active_mapping_count: 0, template_count: 0, active_template_count: 0,
    checksheet_count: 0, open_checksheet_count: 0, deletable: true }), 'Nothing refers to this equipment.');
});

test('configuration the installed Android app would misrepresent is caught before saving', () => {
  assert.match(installedClientProblem({ max_inclusive: false }) ?? '', /Exclusive limits/);
  assert.match(installedClientProblem({ required: true, loco_models: ['WAP7'] }) ?? '', /must be optional/);
  assert.equal(installedClientProblem({ required: false, loco_models: ['WAP7'] }), null);
  assert.equal(installedClientProblem({ required: true, loco_models: [] }), null);
  assert.equal(installedClientProblem({ required: true, min_inclusive: true, max_inclusive: true }), null);
});
