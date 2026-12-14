import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  EMPTY_TEMPLATE_FILTERS,
  UNASSIGNED,
  filterTemplates,
  filtersForLinkedTemplate,
  hasActiveTemplateFilters,
  hiddenByStatus,
  lifecycleSuffix,
  templateFamily,
  templateFilterOptions,
} from '../templateFilters.js';
import type { TemplateItem } from '../../types/index.js';

/**
 * Template Fields: finding ONE template among ~400 before editing its fields.
 *
 * Every rule here reads structured metadata the server supplies. Production template codes
 * include "1", "7" and "M35-AUX-COMMON", so classifying by name would be wrong for a large part
 * of the list - these tests use those real shapes deliberately.
 */

function template(overrides: Partial<TemplateItem> = {}): TemplateItem {
  return {
    id: 1,
    template_code: 'T1',
    template_name: 'Template One',
    technology: '3-Phase',
    is_active: true,
    section_id: 11,
    section_name: 'M6-HR',
    equipment_id: 6,
    equipment_name: 'Traction Converter',
    schedule_families: ['MINOR'],
    workflow_stage_types: ['SCHEDULE_INSPECTION'],
    ...overrides,
  };
}

const minor = template({ id: 1 });
// A Major template as production actually stores one: no applicability rows at all, numeric code.
const major = template({
  id: 2,
  template_code: '1',
  template_name: 'TMB Checksheet',
  section_id: null,
  section_name: undefined,
  equipment_id: 6,
  equipment_name: 'TMB- Traction Motor Blower',
  schedule_families: [],
  workflow_stage_types: [],
});
const tbta = template({
  id: 3,
  template_code: 'CONV-BOGIE-TBTA',
  template_name: 'Bogie TB/TA',
  section_id: 18,
  section_name: 'SHIFT',
  equipment_id: null,
  equipment_name: undefined,
  schedule_families: ['MINOR'],
  workflow_stage_types: ['TEST_AFTER', 'TEST_BEFORE'],
});
const inactive = template({ id: 4, template_name: 'Retired', is_active: false });
const conventional = template({ id: 5, template_name: 'Conv One', technology: 'Conventional' });

const all = [minor, major, tbta, inactive, conventional];

test('minor directory availability controls Active/Inactive while All retains forms', () => {
  const retiredEquipment = template({ id: 20, is_active: true, effective_is_active: false });
  assert.equal(filterTemplates([retiredEquipment], withFilters({ status: 'ACTIVE' })).length, 0);
  assert.equal(filterTemplates([retiredEquipment], withFilters({ status: 'INACTIVE' })).length, 1);
  assert.equal(filterTemplates([retiredEquipment], withFilters({ status: 'ALL' })).length, 1);
});

test('renamed minor equipment is searchable and cannot collide with ordinary equipment ids', () => {
  const renamed = template({ id: 20, equipment_id: null, minor_inspection_equipment_id: 6,
    equipment_name: 'Auxiliary Minor Testing', display_name: 'M35-Aux Minor Inspection - A - Auxiliary Minor Testing' });
  assert.deepEqual(ids(filterTemplates([renamed, minor], withFilters({ equipmentId: 'minor:6' }))), [20]);
  assert.deepEqual(ids(filterTemplates([renamed, minor], withFilters({ equipmentId: '6' }))), [1]);
  assert.equal(filterTemplates([renamed], withFilters({ equipmentId: UNASSIGNED })).length, 0);
  assert.equal(filterTemplates([renamed], withFilters({ search: 'A - Auxiliary Minor Testing' })).length, 1);
  const options = templateFilterOptions([renamed, minor]).equipment;
  assert.ok(options.some(o => o.value === 'minor:6' && o.label === 'Auxiliary Minor Testing'));
  assert.ok(options.some(o => o.value === '6'));
});

function ids(items: TemplateItem[]) {
  return items.map((t) => t.id).sort((a, b) => Number(a) - Number(b));
}

function withFilters(overrides: Partial<typeof EMPTY_TEMPLATE_FILTERS>) {
  return { ...EMPTY_TEMPLATE_FILTERS, ...overrides };
}

// --- classification -------------------------------------------------------------------------

test('family comes from applicability, never from the template name', () => {
  assert.equal(templateFamily(minor), 'MINOR');
  // No applicability rows is how a MAJOR template looks - its code is "1".
  assert.equal(templateFamily(major), 'MAJOR');
  assert.equal(templateFamily(tbta), 'TEST_BEFORE_AFTER');
});

// --- 1/2: filter by family -------------------------------------------------------------------

test('1. filtering by Minor Schedule returns the Minor templates', () => {
  const got = filterTemplates(all, withFilters({ family: 'MINOR' }));
  // TB/TA is a Minor-schedule template, so asking for Minor must not hide it.
  assert.deepEqual(ids(got), [1, 3, 5]);
});

test('2. filtering by Major Schedule returns only templates with no applicability', () => {
  const got = filterTemplates(all, withFilters({ family: 'MAJOR' }));
  assert.deepEqual(ids(got), [2]);
});

test('2b. TB/TA can be filtered for in its own right', () => {
  const got = filterTemplates(all, withFilters({ family: 'TEST_BEFORE_AFTER' }));
  assert.deepEqual(ids(got), [3]);
});

// --- 3/4/5: section, equipment, technology ----------------------------------------------------

test('3. filtering by section uses the section id, not its printed name', () => {
  assert.deepEqual(ids(filterTemplates(all, withFilters({ sectionId: '18' }))), [3]);
  assert.deepEqual(ids(filterTemplates(all, withFilters({ sectionId: '11' }))), [1, 5]);
});

test('4. filtering by equipment uses the equipment id', () => {
  assert.deepEqual(ids(filterTemplates(all, withFilters({ equipmentId: '6' }))), [1, 2, 5]);
});

test('5. filtering by technology', () => {
  assert.deepEqual(ids(filterTemplates(all, withFilters({ technology: 'Conventional' }))), [5]);
  assert.deepEqual(ids(filterTemplates(all, withFilters({ technology: '3-Phase' }))), [1, 2, 3]);
});

// --- 6: search --------------------------------------------------------------------------------

test('6. search matches template name, code, equipment name and section name', () => {
  assert.deepEqual(ids(filterTemplates(all, withFilters({ search: 'bogie' }))), [3]);
  assert.deepEqual(ids(filterTemplates(all, withFilters({ search: 'CONV-BOGIE' }))), [3]);
  assert.deepEqual(ids(filterTemplates(all, withFilters({ search: 'motor blower' }))), [2]);
  assert.deepEqual(ids(filterTemplates(all, withFilters({ search: 'M6-HR' }))), [1, 5]);
});

test('6b. search is case-insensitive and ignores surrounding space', () => {
  assert.deepEqual(ids(filterTemplates(all, withFilters({ search: '  bOgIe  ' }))), [3]);
});

// --- 7: combined ------------------------------------------------------------------------------

test('7. filters combine, narrowing to a short list', () => {
  const got = filterTemplates(
    all,
    withFilters({ family: 'MINOR', sectionId: '11', technology: '3-Phase' })
  );
  assert.deepEqual(ids(got), [1]);
});

test('7b. a combination that matches nothing returns nothing rather than everything', () => {
  const got = filterTemplates(all, withFilters({ sectionId: '18', technology: 'Conventional' }));
  assert.deepEqual(ids(got), []);
});

// --- 8: legacy / unassigned stay reachable ----------------------------------------------------

test('8. a template with no section is never hidden by an unset filter', () => {
  // This page is the only way to reach a template's fields, so an unassigned template that
  // silently disappeared would be uneditable.
  const got = filterTemplates(all, withFilters({ status: 'ALL' }));
  assert.ok(ids(got).includes(2));
});

test('8b. the Unassigned bucket selects exactly the templates with no section', () => {
  assert.deepEqual(ids(filterTemplates(all, withFilters({ sectionId: UNASSIGNED }))), [2]);
});

test('8c. the no-equipment bucket selects section-wide templates', () => {
  assert.deepEqual(ids(filterTemplates(all, withFilters({ equipmentId: UNASSIGNED }))), [3]);
});

test('8d. the option lists offer those buckets only when such templates exist', () => {
  const options = templateFilterOptions(all);
  assert.ok(options.sections.some((o) => o.value === UNASSIGNED));
  assert.ok(options.equipment.some((o) => o.value === UNASSIGNED));

  const tidy = templateFilterOptions([minor]);
  assert.ok(!tidy.sections.some((o) => o.value === UNASSIGNED));
  assert.ok(!tidy.equipment.some((o) => o.value === UNASSIGNED));
});

// --- status -----------------------------------------------------------------------------------

test('inactive templates are out of the way by default but reachable', () => {
  assert.ok(!ids(filterTemplates(all, EMPTY_TEMPLATE_FILTERS)).includes(4));
  assert.deepEqual(ids(filterTemplates(all, withFilters({ status: 'INACTIVE' }))), [4]);
  assert.ok(ids(filterTemplates(all, withFilters({ status: 'ALL' }))).includes(4));
});

// --- 9: clearing ------------------------------------------------------------------------------

test('9. clearing the filters restores the default list', () => {
  const narrowed = withFilters({ family: 'MAJOR', sectionId: '11', search: 'x' });
  assert.ok(hasActiveTemplateFilters(narrowed));
  assert.ok(!hasActiveTemplateFilters(EMPTY_TEMPLATE_FILTERS));

  const restored = filterTemplates(all, EMPTY_TEMPLATE_FILTERS);
  assert.deepEqual(ids(restored), [1, 2, 3, 5]);
});

test('option lists are built from the templates present, sorted by label', () => {
  const options = templateFilterOptions(all);
  assert.deepEqual(options.technologies.map((o) => o.value), ['3-Phase', 'Conventional']);
  const labels = options.sections.filter((o) => o.value !== UNASSIGNED).map((o) => o.label);
  assert.deepEqual(labels, [...labels].sort((a, b) => a.localeCompare(b)));
});

// --- tolerating a backend that has not been restarted yet -------------------------------------

test('a template from an older backend is unclassifiable, and is never hidden', () => {
  // Frontend and backend do not deploy atomically. Before the backend carries the derived
  // fields it sends neither key; that must not be read as "no applicability rows" (which is how
  // a genuine MAJOR template looks) or every template would classify as Major and the Schedule
  // filter would quietly return the wrong set.
  const legacy = template({ id: 9, schedule_families: undefined, workflow_stage_types: undefined });

  assert.equal(templateFamily(legacy), 'UNKNOWN');
  for (const family of ['ALL', 'MINOR', 'MAJOR', 'TEST_BEFORE_AFTER'] as const) {
    assert.deepEqual(ids(filterTemplates([legacy], withFilters({ family }))), [9]);
  }
});

test('an empty array still means MAJOR - only a missing field is unknown', () => {
  const genuineMajor = template({ id: 10, schedule_families: [], workflow_stage_types: [] });
  assert.equal(templateFamily(genuineMajor), 'MAJOR');
  assert.deepEqual(ids(filterTemplates([genuineMajor], withFilters({ family: 'MINOR' }))), []);
});

test('a linked Draft / Inactive template stays visible instead of falling back to another template', () => {
  const draft = template({ id: 558, is_active: false });
  const filters = filtersForLinkedTemplate(draft);
  assert.deepEqual(filterTemplates([template(), draft], filters).map((t) => t.id), [558]);
  assert.equal(filtersForLinkedTemplate(template({ is_active: true })).status, 'ACTIVE_AND_DRAFTS');
});

// --- Drafts (production template 554: a new Minor performa authored as a DRAFT) ----------------

const markerDraft = template({ id: 554, template_code: 'marker_light-minor', template_name: 'Minor Inspection Checksheet for Marker Light',
  is_active: false, lifecycle_status: 'DRAFT', equipment_name: 'Marker Light' });
const markerOld = template({ id: 322, template_code: 'Checksheet for Marker Light-Minor Inspection', template_name: 'Minor Inspection Checksheet for Marker Light',
  is_active: false, lifecycle_status: 'PUBLISHED' });
const markerLive = template({ id: 390, template_code: 'MINSP-M2HR-CONV-K', template_name: 'M2-HR Minor Inspection - K - Marker Lights', is_active: true, lifecycle_status: 'PUBLISHED' });
const archived = template({ id: 30, template_name: 'Old archived', is_active: false, lifecycle_status: 'ARCHIVED' });
const lifecycleSet = [markerDraft, markerOld, markerLive, archived, minor];

test('Drafts are offered by default, so a new performa can get its first checkpoints', () => {
  assert.deepEqual(ids(filterTemplates(lifecycleSet, EMPTY_TEMPLATE_FILTERS)).sort((a, b) => (a ?? 0) - (b ?? 0)), [1, 390, 554]);
  assert.deepEqual(ids(filterTemplates(lifecycleSet, withFilters({ search: 'marker' }))).sort((a, b) => (a ?? 0) - (b ?? 0)), [390, 554]);
});

test('each status option selects its own lifecycle state', () => {
  const by = (status: Parameters<typeof withFilters>[0]['status']) => ids(filterTemplates(lifecycleSet, withFilters({ status }))).sort((a, b) => (a ?? 0) - (b ?? 0));
  assert.deepEqual(by('ACTIVE'), [1, 390]);
  assert.deepEqual(by('DRAFT'), [554]);
  assert.deepEqual(by('ARCHIVED'), [30]);
  assert.deepEqual(by('INACTIVE'), [30, 322, 554]);
  assert.deepEqual(by('ALL'), [1, 30, 322, 390, 554]);
});

test('the page can say how many matches the Status filter is hiding', () => {
  assert.equal(hiddenByStatus(lifecycleSet, withFilters({ status: 'ACTIVE', search: 'marker' })), 2);   // 554 draft + 322 inactive
  assert.equal(hiddenByStatus(lifecycleSet, withFilters({ search: 'marker' })), 1);                     // only the inactive 322
  assert.equal(hiddenByStatus(lifecycleSet, withFilters({ status: 'ALL' })), 0);
});

test('options show the lifecycle of anything that is not simply live', () => {
  assert.deepEqual([markerDraft, markerOld, markerLive, archived].map(lifecycleSuffix), ['Draft', 'Inactive', '', 'Archived']);
});

test('a linked Draft or Archived template opens with a filter that shows it', () => {
  assert.equal(filtersForLinkedTemplate(markerDraft).status, 'ACTIVE_AND_DRAFTS');
  assert.deepEqual(ids(filterTemplates(lifecycleSet, filtersForLinkedTemplate(markerDraft))).includes(554), true);
  assert.equal(filtersForLinkedTemplate(archived).status, 'ARCHIVED');
  assert.equal(filtersForLinkedTemplate(markerOld).status, 'INACTIVE');
});
