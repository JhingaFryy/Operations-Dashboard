/**
 * Checksheet Builder - pure document logic (no React, no network) so it is covered by `npm test`.
 *
 * The document mirrors the backend `BuilderDocument` (backend app/schemas/checksheet_builder.py).
 * The backend `/admin/checksheet-builder/plan` endpoint remains the authority on validation; the checks
 * here only give immediate feedback while editing.
 */

export type ScheduleFamily = 'MAJOR' | 'MINOR';
export type MinorKind = 'INSPECTION' | 'TEST_BEFORE' | 'TEST_AFTER' | 'TEST_BEFORE_AND_AFTER';
export type Technology = '3_PHASE' | 'CONVENTIONAL';

export interface BuilderBasic {
  name: string;
  description: string | null;
  schedule_family: ScheduleFamily;
  minor_kind: MinorKind | null;
  schedule_variants: string[];
  required: boolean;
  maintenance_type: string | null;
  section_id: number | null;
  technology: Technology | null;
  loco_models: string[];
}

export interface BuilderEquipment {
  mode: 'NONE' | 'EXISTING' | 'NEW';
  equipment_id: number | null;
  new_code: string | null;
  new_name: string | null;
  new_description: string | null;
  allow_shared_mapping: boolean;
  slot_mode: 'EXISTING' | 'NEW';
  slot_id: number | null;
  new_slot_name: string | null;
  new_slot_code: string | null;
  performa_variant: string | null;
}

export interface BuilderTemplate {
  mode: 'NEW' | 'CLONE' | 'NEW_VERSION';
  source_template_id: number | null;
  template_code: string | null;
}

export interface BuilderField {
  client_id: string;
  source_field_id: number | null;
  field_key: string;
  field_label: string;
  field_type: string;
  required: boolean;
  unit: string | null;
  default_value: string | null;
  options: string[];
  help_text: string | null;
  min_value: number | null;
  max_value: number | null;
  decimal_precision: number | null;
  standard_value: string | null;
  authority_reference: string | null;
  validation_message: string | null;
  parent_client_id: string | null;
  page_number: number;
  schedule_label: string | null;
  loco_models: string[] | null;
  instance_metadata: boolean;
}

export interface BuilderDocument {
  basic: BuilderBasic;
  equipment: BuilderEquipment;
  template: BuilderTemplate;
  fields: BuilderField[];
}

export interface BuilderPlan {
  valid: boolean;
  errors: string[];
  warnings: string[];
  compatibility: string[];
  changes: { kind: string; text: string }[];
  requires_admin: string[];
  template_code: string | null;
  revision?: number;
}

export const FIELD_TYPE_LABEL: Record<string, string> = {
  text: 'Short text',
  textarea: 'Long text',
  number: 'Number',
  numeric_range: 'Number with limits',
  group: 'Heading (groups checkpoints)',
  select: 'Dropdown',
  radio: 'Choice (single)',
  checkbox: 'Tick box',
  date: 'Date',
  datetime: 'Date and time',
  boolean: 'Yes / No',
};

export const OPTION_TYPES = new Set(['select', 'radio']);
export const NUMERIC_TYPES = new Set(['number', 'numeric_range']);

/** What Android 1.13 (renderer/FieldType.kt) draws for each backend field type. */
export function androidComponent(fieldType: string): string {
  switch (fieldType) {
    case 'text': return 'Text box';
    case 'textarea': return 'Multi-line text box';
    case 'number':
    case 'numeric_range': return 'Number keypad';
    case 'group': return 'Heading';
    case 'select':
    case 'radio': return 'Dropdown';
    case 'checkbox': return 'Tick box';
    case 'date':
    case 'datetime': return 'Date picker';
    case 'boolean': return 'Yes / No switch';
    default: return 'Not supported';
  }
}

/** Per-field notes on how Android 1.13 differs from the desktop preview. */
export function androidFieldNotes(field: BuilderField): string[] {
  const notes: string[] = [];
  if (androidComponent(field.field_type) === 'Not supported') notes.push('Android cannot show this field type.');
  if (field.field_type === 'radio') notes.push('Shown as a dropdown on Android.');
  if (field.field_type === 'datetime') notes.push('Android records the date only.');
  if (field.default_value && field.field_type !== 'group') notes.push('Android does not pre-fill the default value.');
  if (field.validation_message) notes.push('Android does not show the custom validation message.');
  if (field.field_type === 'number' && (field.min_value != null || field.max_value != null)) {
    notes.push("Android 1.13 does not check these limits; use 'Number with limits' to make technicians confirm out-of-range readings.");
  }
  return notes;
}

let counter = 0;
export function newClientId(): string {
  counter += 1;
  return `n${Date.now().toString(36)}${counter}`;
}

export function slugKey(label: string): string {
  const slug = label.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 60);
  return slug || 'field';
}

/** A field key not yet used in the document ("voltage", "voltage_2", ...). */
export function uniqueKey(label: string, fields: BuilderField[], ignoreClientId?: string): string {
  const used = new Set(fields.filter((f) => f.client_id !== ignoreClientId).map((f) => f.field_key));
  const base = slugKey(label);
  if (!used.has(base)) return base;
  let n = 2;
  while (used.has(`${base}_${n}`)) n += 1;
  return `${base}_${n}`;
}

export function emptyField(fieldType = 'text', parentClientId: string | null = null): BuilderField {
  return {
    client_id: newClientId(),
    source_field_id: null,
    field_key: '',
    field_label: '',
    field_type: fieldType,
    required: fieldType !== 'group',
    unit: null,
    default_value: null,
    options: [],
    help_text: null,
    min_value: null,
    max_value: null,
    decimal_precision: null,
    standard_value: null,
    authority_reference: null,
    validation_message: null,
    parent_client_id: parentClientId,
    page_number: 1,
    schedule_label: null,
    loco_models: null,
    instance_metadata: false,
  };
}

export function emptyDocument(sectionId: number | null = null): BuilderDocument {
  return {
    basic: {
      name: '', description: null, schedule_family: 'MAJOR', minor_kind: null, schedule_variants: [],
      required: true, maintenance_type: null, section_id: sectionId, technology: null, loco_models: [],
    },
    equipment: {
      mode: 'NONE', equipment_id: null, new_code: null, new_name: null, new_description: null,
      allow_shared_mapping: false, slot_mode: 'EXISTING', slot_id: null, new_slot_name: null,
      new_slot_code: null, performa_variant: null,
    },
    template: { mode: 'NEW', source_template_id: null, template_code: null },
    fields: [],
  };
}

export interface TreeRow {
  field: BuilderField;
  depth: number;
}

/** Fields in display order: each heading followed by its children (same rule as the backend). */
export function orderedTree(fields: BuilderField[]): TreeRow[] {
  const ids = new Set(fields.map((f) => f.client_id));
  const children = new Map<string | null, BuilderField[]>();
  for (const f of fields) {
    const parent = f.parent_client_id && ids.has(f.parent_client_id) && f.parent_client_id !== f.client_id
      ? f.parent_client_id : null;
    const list = children.get(parent) ?? [];
    list.push(f);
    children.set(parent, list);
  }
  const out: TreeRow[] = [];
  const seen = new Set<string>();
  const walk = (parent: string | null, depth: number) => {
    for (const f of children.get(parent) ?? []) {
      if (seen.has(f.client_id)) continue;
      seen.add(f.client_id);
      out.push({ field: f, depth });
      walk(f.client_id, depth + 1);
    }
  };
  walk(null, 0);
  // Anything only reachable through a loop is still listed (the backend reports the loop).
  for (const f of fields) if (!seen.has(f.client_id)) out.push({ field: f, depth: 0 });
  return out;
}

function descendantIds(fields: BuilderField[], clientId: string): Set<string> {
  const result = new Set<string>([clientId]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const f of fields) {
      if (f.parent_client_id && result.has(f.parent_client_id) && !result.has(f.client_id)) {
        result.add(f.client_id);
        grew = true;
      }
    }
  }
  return result;
}

/** Removes a field and everything nested under it. */
export function removeField(fields: BuilderField[], clientId: string): BuilderField[] {
  const drop = descendantIds(fields, clientId);
  return fields.filter((f) => !drop.has(f.client_id));
}

/** Moves a field one place up or down among its siblings (children travel with their heading). */
export function moveField(fields: BuilderField[], clientId: string, direction: -1 | 1): BuilderField[] {
  const target = fields.find((f) => f.client_id === clientId);
  if (!target) return fields;
  const siblings = fields.filter((f) => f.parent_client_id === target.parent_client_id);
  const pos = siblings.findIndex((f) => f.client_id === clientId);
  const swapWith = siblings[pos + direction];
  if (!swapWith) return fields;
  const a = fields.indexOf(target);
  const b = fields.indexOf(swapWith);
  const next = [...fields];
  next[a] = swapWith;
  next[b] = target;
  return next;
}

/** Copies a field (and, for a heading, its children) directly after the original. New rows only. */
export function duplicateField(fields: BuilderField[], clientId: string): BuilderField[] {
  const source = fields.find((f) => f.client_id === clientId);
  if (!source) return fields;
  const ids = descendantIds(fields, clientId);
  const idMap = new Map<string, string>();
  for (const id of ids) idMap.set(id, newClientId());
  let working = [...fields];
  const copies: BuilderField[] = [];
  for (const f of fields.filter((row) => ids.has(row.client_id))) {
    const copy: BuilderField = {
      ...f,
      client_id: idMap.get(f.client_id)!,
      source_field_id: null,
      instance_metadata: false,
      field_label: f.client_id === clientId ? `${f.field_label} (copy)` : f.field_label,
      parent_client_id: f.client_id === clientId ? f.parent_client_id : idMap.get(f.parent_client_id ?? '') ?? null,
      options: [...f.options],
      loco_models: f.loco_models ? [...f.loco_models] : null,
    };
    copy.field_key = uniqueKey(copy.field_label || copy.field_key, [...working, ...copies]);
    copies.push(copy);
  }
  working = [...fields];
  const lastIndex = Math.max(...[...ids].map((id) => working.findIndex((f) => f.client_id === id)));
  working.splice(lastIndex + 1, 0, ...copies);
  return working;
}

/** Headings a field may be placed under (never itself or one of its own children). */
export function parentChoices(fields: BuilderField[], clientId: string | null): BuilderField[] {
  const blocked = clientId ? descendantIds(fields, clientId) : new Set<string>();
  return fields.filter((f) => f.field_type === 'group' && !blocked.has(f.client_id));
}

export function parseOptions(text: string): string[] {
  return text.split('\n').map((s) => s.trim()).filter(Boolean);
}

/** The schedule types offered in a checkpoint's schedule picker, from a label like 'IA/IB/IC'. */
export function scheduleLabelParts(label: string | null): string[] {
  return (label ?? '').split('/').map((s) => s.trim().toUpperCase()).filter(Boolean);
}

export function scheduleLabelFrom(parts: string[]): string | null {
  const order = ['IA', 'IA0', 'IB', 'IC', 'IC0'];
  const sorted = [...new Set(parts)].sort((a, b) => order.indexOf(a) - order.indexOf(b));
  return sorted.length ? sorted.join('/') : null;
}

export function isMinorInspection(doc: BuilderDocument): boolean {
  return doc.basic.schedule_family === 'MINOR' && doc.basic.minor_kind === 'INSPECTION';
}

/** Immediate per-field problems (the plan endpoint repeats these authoritatively). */
export function fieldProblems(field: BuilderField, doc: BuilderDocument): string[] {
  const problems: string[] = [];
  if (!field.field_label.trim()) problems.push('Enter a label.');
  if (!field.field_key.trim()) problems.push('Enter a key.');
  else if (doc.fields.some((f) => f.client_id !== field.client_id && f.field_key === field.field_key)) {
    problems.push('Another field already uses this key.');
  }
  if (OPTION_TYPES.has(field.field_type)) {
    if (field.options.length < 2) problems.push('Give at least two choices.');
    if (new Set(field.options.map((o) => o.toLowerCase())).size !== field.options.length) problems.push('Choices must be different.');
    if (field.options.some((o) => o.includes(','))) problems.push('Choices cannot contain commas.');
  }
  if (field.min_value != null && field.max_value != null && field.min_value > field.max_value) {
    problems.push('Minimum is above maximum.');
  }
  if (field.decimal_precision != null && (field.decimal_precision < 0 || field.decimal_precision > 6)) {
    problems.push('Decimal places must be 0 to 6.');
  }
  if (isMinorInspection(doc) && field.field_type !== 'group' && !field.instance_metadata && !field.schedule_label) {
    problems.push('Choose the schedule types this checkpoint appears on.');
  }
  return problems;
}

/** Schedule types chosen for the checksheet that no checkpoint covers (Minor Inspection only). */
export function uncoveredVariants(doc: BuilderDocument): string[] {
  if (!isMinorInspection(doc)) return [];
  const covered = new Set<string>();
  for (const f of doc.fields) {
    if (f.field_type === 'group' || f.instance_metadata) continue;
    for (const part of scheduleLabelParts(f.schedule_label)) covered.add(part);
  }
  return doc.basic.schedule_variants.filter((v) => !covered.has(v));
}

/** Plain-language summary of where the checksheet appears, for the preview header. */
export function appliesToSummary(doc: BuilderDocument, kindLabel: (k: MinorKind) => string): string {
  const b = doc.basic;
  const tech = b.technology === '3_PHASE' ? '3-Phase' : b.technology === 'CONVENTIONAL' ? 'Conventional' : 'any technology';
  if (b.schedule_family === 'MAJOR') return `Major schedules (IOH/TOH), ${tech} locomotives`;
  const kind = b.minor_kind ? kindLabel(b.minor_kind) : 'Minor';
  const variants = b.schedule_variants.length ? b.schedule_variants.join(', ') : 'no schedule chosen';
  return `${kind} on ${variants}, ${tech} locomotives${b.required ? '' : ' (optional)'}`;
}

/** Changing schedule family / kind clears the parts that no longer apply, so nothing stale is saved. */
export function withFamily(doc: BuilderDocument, family: ScheduleFamily, kind: MinorKind | null): BuilderDocument {
  const next: BuilderDocument = { ...doc, basic: { ...doc.basic, schedule_family: family, minor_kind: family === 'MINOR' ? kind : null } };
  if (family === 'MAJOR') {
    next.basic.schedule_variants = [];
    next.equipment = { ...next.equipment, slot_id: null, new_slot_name: null, new_slot_code: null, performa_variant: null, slot_mode: 'EXISTING' };
    next.fields = next.fields.map((f) => ({ ...f, schedule_label: null }));
  } else {
    next.basic.maintenance_type = null;
    next.equipment = { ...next.equipment, mode: 'NONE', equipment_id: null, new_code: null, new_name: null, new_description: null, allow_shared_mapping: false };
    if (kind !== 'INSPECTION') {
      next.equipment = { ...next.equipment, slot_id: null, new_slot_name: null, new_slot_code: null, performa_variant: null, slot_mode: 'EXISTING' };
      next.fields = next.fields.map((f) => ({ ...f, schedule_label: null }));
    }
  }
  return next;
}

/** Stable comparison used for the "unsaved changes" indicator. */
export function sameDocument(a: BuilderDocument | null, b: BuilderDocument | null): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

/* ------------------------------------------------------------------ review cycle */

export type DraftStatus = 'NEW' | 'DRAFT' | 'SUBMITTED' | 'RETURNED' | 'PUBLISHED' | 'DISCARDED';

export const DRAFT_STATUS_LABEL: Record<DraftStatus, string> = {
  NEW: 'Not saved yet',
  DRAFT: 'Draft',
  SUBMITTED: 'Waiting for Admin review',
  RETURNED: 'Returned for correction',
  PUBLISHED: 'Published',
  DISCARDED: 'Discarded',
};

export function isOpenStatus(status: string): boolean {
  return status === 'NEW' || status === 'DRAFT' || status === 'SUBMITTED' || status === 'RETURNED';
}

/** Same rule as the backend: a returned draft must be submitted again before an Admin can publish it. */
export function canPublishStatus(status: string): boolean {
  return status === 'DRAFT' || status === 'SUBMITTED';
}

export function canSubmitStatus(status: string): boolean {
  return status === 'DRAFT' || status === 'RETURNED';
}

/* ------------------------------------------------------------------ locomotive types */

export interface LocoTypeEffect {
  /** True only when the chosen types are actually written (a NEW Minor Inspection equipment). */
  applied: boolean;
  label: string;
  helper: string;
}

/** What the checksheet-level locomotive-type choice really does, so it is never mistaken for a filter. */
export function locoTypeEffect(doc: BuilderDocument): LocoTypeEffect {
  const b = doc.basic;
  if (isMinorInspection(doc) && doc.equipment.slot_mode === 'NEW') {
    return {
      applied: true,
      label: 'Locomotive types for the new equipment',
      helper: 'Applied: the new Minor Inspection equipment appears only on these locomotive types (empty = all).',
    };
  }
  const why = b.schedule_family === 'MAJOR'
    ? 'Major checksheets are offered to every locomotive of the chosen technology whose section has the equipment.'
    : isMinorInspection(doc)
      ? "The existing Minor Inspection equipment's own locomotive types apply."
      : 'Test Before / Test After checksheets are offered on every locomotive of the chosen technology and schedules.';
  return {
    applied: false,
    label: 'Locomotive types (information only, not a filter)',
    helper: `Not applied. ${why} To limit a checkpoint, set locomotive types on that checkpoint.`,
  };
}

export const CHECKPOINT_LOCO_HELPER =
  'Android 1.13 still shows this checkpoint on every locomotive; answers from other types are discarded on submission and it is not required for them.';
