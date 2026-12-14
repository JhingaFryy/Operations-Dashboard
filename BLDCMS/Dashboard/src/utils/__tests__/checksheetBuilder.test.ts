import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  androidComponent,
  androidFieldNotes,
  appliesToSummary,
  duplicateField,
  emptyDocument,
  emptyField,
  FIELD_TYPE_LABEL,
  fieldProblems,
  moveField,
  orderedTree,
  parentChoices,
  parseOptions,
  removeField,
  sameDocument,
  scheduleLabelFrom,
  scheduleLabelParts,
  slugKey,
  uncoveredVariants,
  uniqueKey,
  withFamily,
} from '../checksheetBuilder.js';
import type { BuilderDocument, BuilderField } from '../checksheetBuilder.js';

function field(id: string, over: Partial<BuilderField> = {}): BuilderField {
  return { ...emptyField(over.field_type ?? 'text'), client_id: id, field_key: id, field_label: id.toUpperCase(), ...over };
}

function doc(fields: BuilderField[], over: Partial<BuilderDocument['basic']> = {}): BuilderDocument {
  const d = emptyDocument(9);
  return { ...d, basic: { ...d.basic, ...over }, fields };
}

test('every backend field type has an Android 1.13 component and a label', () => {
  for (const type of Object.keys(FIELD_TYPE_LABEL)) assert.notEqual(androidComponent(type), 'Not supported', type);
  assert.equal(androidComponent('signature'), 'Not supported');
  assert.equal(androidComponent('radio'), 'Dropdown');
  assert.equal(androidComponent('datetime'), 'Date picker');
});

test('android notes flag radio, datetime, default value and validation message', () => {
  assert.deepEqual(androidFieldNotes(field('a')), []);
  const notes = androidFieldNotes(field('a', { field_type: 'datetime', default_value: 'x', validation_message: 'm' }));
  assert.equal(notes.length, 3);
  assert.match(androidFieldNotes(field('r', { field_type: 'radio' }))[0], /dropdown/);
  assert.deepEqual(androidFieldNotes(field('g', { field_type: 'group', default_value: 'x' })), []);
  assert.match(androidFieldNotes(field('n', { field_type: 'number', max_value: 10 }))[0], /does not check these limits/);
  assert.deepEqual(androidFieldNotes(field('n', { field_type: 'numeric_range', max_value: 10 })), []);
  assert.deepEqual(androidFieldNotes(field('n', { field_type: 'number' })), []);
});

test('keys are slugged and made unique', () => {
  assert.equal(slugKey('  Insulation Resistance (MΩ) '), 'insulation_resistance_m');
  assert.equal(slugKey('***'), 'field');
  const fields = [field('voltage'), field('voltage_2')];
  assert.equal(uniqueKey('Voltage', fields), 'voltage_3');
  assert.equal(uniqueKey('Voltage', fields, 'voltage'), 'voltage');
});

test('tree puts children directly under their heading, at any depth', () => {
  const fields = [
    field('h1', { field_type: 'group' }),
    field('top'),
    field('c1', { parent_client_id: 'h1' }),
    field('h2', { field_type: 'group', parent_client_id: 'h1' }),
    field('g1', { parent_client_id: 'h2' }),
  ];
  assert.deepEqual(orderedTree(fields).map((r) => `${r.field.client_id}:${r.depth}`), ['h1:0', 'c1:1', 'h2:1', 'g1:2', 'top:0']);
});

test('tree still lists fields caught in a parent loop', () => {
  const fields = [field('a', { field_type: 'group', parent_client_id: 'b' }), field('b', { field_type: 'group', parent_client_id: 'a' })];
  assert.equal(orderedTree(fields).length, 2);
});

test('removing a heading removes everything nested under it', () => {
  const fields = [field('h', { field_type: 'group' }), field('c', { parent_client_id: 'h' }), field('x')];
  assert.deepEqual(removeField(fields, 'h').map((f) => f.client_id), ['x']);
});

test('move swaps with the neighbouring sibling only', () => {
  const fields = [field('a'), field('h', { field_type: 'group' }), field('c', { parent_client_id: 'h' }), field('b')];
  assert.deepEqual(moveField(fields, 'b', -1).map((f) => f.client_id), ['a', 'b', 'c', 'h']);
  assert.deepEqual(orderedTree(moveField(fields, 'b', -1)).map((r) => r.field.client_id), ['a', 'b', 'h', 'c']);
  assert.equal(moveField(fields, 'a', -1), fields);
  assert.equal(moveField(fields, 'c', 1), fields);
});

test('duplicating a heading copies its children as new rows with unique keys', () => {
  const fields = [
    field('h', { field_type: 'group', source_field_id: 10 }),
    field('c', { parent_client_id: 'h', source_field_id: 11, options: ['A', 'B'] }),
    field('x'),
  ];
  const out = duplicateField(fields, 'h');
  assert.equal(out.length, 5);
  const copies = out.slice(2, 4);
  assert.equal(out[4].client_id, 'x');
  assert.ok(copies.every((f) => f.source_field_id === null));
  assert.equal(copies[0].field_label, 'H (copy)');
  assert.equal(copies[1].parent_client_id, copies[0].client_id);
  assert.equal(new Set(out.map((f) => f.field_key)).size, 5);
  copies[1].options.push('C');
  assert.deepEqual(fields[1].options, ['A', 'B']);
});

test('a heading cannot be placed under itself or its own children', () => {
  const fields = [field('h', { field_type: 'group' }), field('h2', { field_type: 'group', parent_client_id: 'h' }), field('o', { field_type: 'group' })];
  assert.deepEqual(parentChoices(fields, 'h').map((f) => f.client_id), ['o']);
  assert.deepEqual(parentChoices(fields, null).map((f) => f.client_id), ['h', 'h2', 'o']);
});

test('options and schedule labels parse and normalise', () => {
  assert.deepEqual(parseOptions(' OK \n\nNot OK\n'), ['OK', 'Not OK']);
  assert.deepEqual(scheduleLabelParts('ia / IC'), ['IA', 'IC']);
  assert.equal(scheduleLabelFrom(['IC', 'IA', 'IC']), 'IA/IC');
  assert.equal(scheduleLabelFrom([]), null);
});

test('field problems mirror the backend rules', () => {
  const d = doc([field('a'), field('b', { field_key: 'a' })]);
  assert.match(fieldProblems(d.fields[1], d).join(' '), /already uses/);
  const sel = field('s', { field_type: 'select', options: ['OK'] });
  assert.match(fieldProblems(sel, doc([sel])).join(' '), /two choices/);
  const comma = field('s', { field_type: 'radio', options: ['a,b', 'c'] });
  assert.match(fieldProblems(comma, doc([comma])).join(' '), /commas/);
  const range = field('n', { field_type: 'numeric_range', min_value: 5, max_value: 1 });
  assert.match(fieldProblems(range, doc([range])).join(' '), /Minimum/);
  const ok = field('n', { field_type: 'number', min_value: 1, max_value: 5 });
  assert.deepEqual(fieldProblems(ok, doc([ok])), []);
});

test('minor inspection checkpoints need schedules and every chosen schedule must be covered', () => {
  const cp = field('cp', { schedule_label: 'IA' });
  const heading = field('h', { field_type: 'group' });
  const d = doc([heading, cp], { schedule_family: 'MINOR', minor_kind: 'INSPECTION', schedule_variants: ['IA', 'IC'] });
  assert.deepEqual(fieldProblems(heading, d), []);
  assert.deepEqual(uncoveredVariants(d), ['IC']);
  const bare = field('b');
  assert.match(fieldProblems(bare, { ...d, fields: [bare] }).join(' '), /schedule types/);
  assert.deepEqual(uncoveredVariants({ ...d, basic: { ...d.basic, minor_kind: 'TEST_BEFORE' } }), []);
});

test('switching family clears settings that no longer apply', () => {
  const d = doc([field('cp', { schedule_label: 'IA' })], { schedule_family: 'MINOR', minor_kind: 'INSPECTION', schedule_variants: ['IA'] });
  d.equipment.slot_id = 5;
  const major = withFamily(d, 'MAJOR', null);
  assert.equal(major.basic.minor_kind, null);
  assert.deepEqual(major.basic.schedule_variants, []);
  assert.equal(major.equipment.slot_id, null);
  assert.equal(major.fields[0].schedule_label, null);
  const withEq = { ...major, basic: { ...major.basic, maintenance_type: 'GC' }, equipment: { ...major.equipment, mode: 'EXISTING' as const, equipment_id: 3 } };
  const tb = withFamily(withEq, 'MINOR', 'TEST_BEFORE');
  assert.equal(tb.equipment.mode, 'NONE');
  assert.equal(tb.equipment.equipment_id, null);
  assert.equal(tb.basic.maintenance_type, null);
  assert.equal(d.equipment.slot_id, 5, 'input document is not mutated');
});

test('summary and change detection', () => {
  const label = (k: string) => (k === 'TEST_AFTER' ? 'Test After' : k);
  assert.equal(appliesToSummary(doc([], { technology: '3_PHASE' }), label), 'Major schedules (IOH/TOH), 3-Phase locomotives');
  assert.equal(
    appliesToSummary(doc([], { schedule_family: 'MINOR', minor_kind: 'TEST_AFTER', schedule_variants: ['IB'], required: false }), label),
    'Test After on IB, any technology locomotives (optional)',
  );
  const a = doc([field('a')]);
  assert.ok(sameDocument(a, JSON.parse(JSON.stringify(a))));
  assert.ok(!sameDocument(a, doc([])));
});

test('review cycle: returned drafts must be resubmitted before publishing', async () => {
  const m = await import('../checksheetBuilder.js');
  assert.ok(m.canPublishStatus('DRAFT') && m.canPublishStatus('SUBMITTED'));
  assert.ok(!m.canPublishStatus('RETURNED') && !m.canPublishStatus('PUBLISHED') && !m.canPublishStatus('NEW'));
  assert.ok(m.canSubmitStatus('RETURNED') && m.canSubmitStatus('DRAFT') && !m.canSubmitStatus('SUBMITTED'));
  assert.ok(m.isOpenStatus('RETURNED') && !m.isOpenStatus('DISCARDED'));
  assert.equal(m.DRAFT_STATUS_LABEL.SUBMITTED, 'Waiting for Admin review');
});

test('checksheet-level locomotive types are labelled informational unless a new Minor slot applies them', async () => {
  const m = await import('../checksheetBuilder.js');
  const major = doc([], { loco_models: ['WAP7'] });
  const e1 = m.locoTypeEffect(major);
  assert.equal(e1.applied, false);
  assert.match(e1.label, /information only, not a filter/);
  assert.match(e1.helper, /Major/);
  const tb = withFamily(major, 'MINOR', 'TEST_AFTER');
  assert.match(m.locoTypeEffect(tb).helper, /Test Before \/ Test After/);
  const insp = withFamily(major, 'MINOR', 'INSPECTION');
  assert.equal(m.locoTypeEffect(insp).applied, false);
  assert.match(m.locoTypeEffect(insp).helper, /existing Minor Inspection equipment/);
  const newSlot = { ...insp, equipment: { ...insp.equipment, slot_mode: 'NEW' as const } };
  assert.equal(m.locoTypeEffect(newSlot).applied, true);
  assert.match(m.CHECKPOINT_LOCO_HELPER, /still shows/);
});
