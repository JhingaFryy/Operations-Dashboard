/**
 * Admin customization decisions (backend migrations/090), kept out of JSX so they are tested.
 *
 * The backend is authoritative for every rule here - these only decide what the screens OFFER, so an
 * Admin is not walked into a refusal: which lifecycle actions a template has, whether a field edit
 * will save in place or needs a revision, and how bounds and dependencies read. A screen that got any
 * of this wrong would still be refused by the server.
 */

// ------------------------------------------------------------------------------- lifecycle ==

export type TemplateStatus = 'DRAFT' | 'PUBLISHED' | 'INACTIVE' | 'ARCHIVED';

export type LifecycleAction =
  | 'edit'
  | 'fields'
  | 'preview'
  | 'duplicate'
  | 'newVersion'
  | 'publish'
  | 'archive'
  | 'restore'
  | 'usage'
  | 'delete';

export interface LifecycleTemplate {
  status?: string | null;
  lifecycle_status?: string | null;
  is_active?: boolean | null;
  is_source_controlled?: boolean | null;
}

/** DRAFT / PUBLISHED / INACTIVE / ARCHIVED. A server older than 090 sends no status: is_active decides. */
export function templateStatus(template: LifecycleTemplate): TemplateStatus {
  const status = (template.status ?? '').toUpperCase();
  if (status === 'DRAFT' || status === 'PUBLISHED' || status === 'INACTIVE' || status === 'ARCHIVED') {
    return status;
  }
  const lifecycle = (template.lifecycle_status ?? 'PUBLISHED').toUpperCase();
  if (lifecycle === 'DRAFT' || lifecycle === 'ARCHIVED') return lifecycle;
  return template.is_active === false ? 'INACTIVE' : 'PUBLISHED';
}

export const STATUS_CHIP: Record<TemplateStatus, { label: string; color: 'default' | 'success' | 'warning' | 'info'; hint: string }> = {
  DRAFT: { label: 'Draft', color: 'info', hint: 'Being authored. Never offered to technicians until published.' },
  PUBLISHED: { label: 'Published', color: 'success', hint: 'Live: offered for new work.' },
  INACTIVE: { label: 'Inactive', color: 'warning', hint: 'Published but switched off: not offered for new work.' },
  ARCHIVED: { label: 'Archived', color: 'default', hint: 'Retired. Kept with all its checksheets; restore to use again.' },
};

/**
 * Actions offered for a template. Admins manage the whole lifecycle; Supervisors keep exactly what
 * they always had on non-source templates (edit / delete metadata) and never see drafts.
 */
export function lifecycleActions(template: LifecycleTemplate, isAdmin: boolean): LifecycleAction[] {
  const status = templateStatus(template);
  if (!isAdmin) {
    if (template.is_source_controlled || status === 'DRAFT' || status === 'ARCHIVED') return [];
    return ['edit', 'delete'];
  }
  switch (status) {
    case 'DRAFT':
      return ['edit', 'fields', 'preview', 'publish', 'duplicate', 'archive', 'delete'];
    case 'PUBLISHED':
    case 'INACTIVE':
      return ['edit', 'fields', 'preview', 'newVersion', 'duplicate', 'usage', 'archive', 'delete'];
    case 'ARCHIVED':
      return ['preview', 'usage', 'duplicate', 'restore'];
  }
}

// --------------------------------------------------------------------------------- fields ==

/** Every type the backend validator, Android renderer and PDF can handle (app/schemas/template_field.py). */
export const FIELD_TYPES = [
  'text', 'textarea', 'number', 'numeric_range', 'group', 'boolean', 'select', 'radio', 'checkbox', 'date', 'datetime',
] as const;

export const FIELD_TYPE_LABELS: Record<string, string> = {
  text: 'Text',
  textarea: 'Long text',
  number: 'Number',
  numeric_range: 'Number with limits',
  group: 'Heading / group',
  boolean: 'Yes / No',
  select: 'Dropdown',
  radio: 'Single choice',
  checkbox: 'Checkbox',
  date: 'Date',
  datetime: 'Date and time',
};

export const OPTION_TYPES = ['select', 'radio'];
// Inside this family a saved text answer reads the same whatever the control, so the backend still
// lets the type change in place once a field has answers.
export const TEXT_FAMILY = ['text', 'textarea', 'select', 'radio'];
// Mirrors template_field_revision.MEANING_ATTRIBUTES.
export const MEANING_ATTRIBUTES = [
  'field_type', 'field_label', 'unit', 'standard_value', 'authority_reference',
  'min_value', 'max_value', 'min_inclusive', 'max_inclusive', 'decimal_precision',
] as const;

export const ATTRIBUTE_LABELS: Record<string, string> = {
  field_type: 'input type',
  field_label: 'label',
  unit: 'unit',
  standard_value: 'standard',
  authority_reference: 'authority',
  min_value: 'lower limit',
  max_value: 'upper limit',
  min_inclusive: 'lower-limit inclusivity',
  max_inclusive: 'upper-limit inclusivity',
  decimal_precision: 'decimal places',
  options: 'removed options',
};

export function splitOptions(raw: string | null | undefined): string[] {
  return (raw ?? '').split(',').map((option) => option.trim()).filter(Boolean);
}

export interface FieldDefinition {
  field_type?: string | null;
  field_label?: string | null;
  unit?: string | null;
  standard_value?: string | null;
  authority_reference?: string | null;
  min_value?: number | null;
  max_value?: number | null;
  min_inclusive?: boolean | null;
  max_inclusive?: boolean | null;
  decimal_precision?: number | null;
  options?: string | null;
  has_checksheet_values?: boolean | null;
}

function same(a: unknown, b: unknown): boolean {
  const norm = (v: unknown) => (typeof v === 'string' ? v.trim() : v ?? null);
  const left = norm(a);
  const right = norm(b);
  if ((left === null || left === '') && (right === null || right === '')) return true;
  return left === right;
}

/**
 * Which edits would change how a field's SAVED answers are read. Empty for a field with no answers:
 * anything may change there. The backend refuses these in place (409 FIELD_REVISION_REQUIRED).
 */
export function meaningChanges(current: FieldDefinition, draft: FieldDefinition): string[] {
  if (!current.has_checksheet_values) return [];
  const changed: string[] = MEANING_ATTRIBUTES.filter(
    (attr) => attr in draft && draft[attr] !== undefined && !same(current[attr], draft[attr]),
  );
  const typeIndex = changed.indexOf('field_type');
  if (typeIndex >= 0
      && TEXT_FAMILY.includes(current.field_type ?? '')
      && TEXT_FAMILY.includes(draft.field_type ?? '')) {
    changed.splice(typeIndex, 1);
  }
  if (draft.options !== undefined && draft.options !== null) {
    const kept = new Set(splitOptions(draft.options));
    if (splitOptions(current.options).some((option) => !kept.has(option))) changed.push('options');
  }
  return changed;
}

export function describeChanges(changed: string[]): string {
  return changed.map((attr) => ATTRIBUTE_LABELS[attr] ?? attr.replace(/_/g, ' ')).join(', ');
}

/** The server's structured refusal, when this is one: { code, message, ...extra }. */
export function apiErrorDetail(error: unknown): { code?: string; message?: string; [key: string]: unknown } | null {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return detail && typeof detail === 'object' && !Array.isArray(detail)
    ? (detail as { code?: string; message?: string })
    : null;
}

export function isRevisionRequired(error: unknown): boolean {
  return apiErrorDetail(error)?.code === 'FIELD_REVISION_REQUIRED';
}

/** "1 ≤ value < 2.5 mm" - how a numeric checkpoint's limits read to an Admin. */
export function boundsSummary(field: FieldDefinition): string {
  const unit = field.unit ? ` ${field.unit}` : '';
  const hasMin = field.min_value !== null && field.min_value !== undefined;
  const hasMax = field.max_value !== null && field.max_value !== undefined;
  if (!hasMin && !hasMax) return 'No limits';
  const lower = hasMin ? `${field.min_value} ${field.min_inclusive === false ? '<' : '≤'} ` : '';
  const upper = hasMax ? ` ${field.max_inclusive === false ? '<' : '≤'} ${field.max_value}` : '';
  return `${lower}value${upper}${unit}`;
}

/** Same rule as template_field_revision.validate_configuration for the parts a form can check. */
export function boundsProblem(field: FieldDefinition): string | null {
  const hasMin = field.min_value !== null && field.min_value !== undefined;
  const hasMax = field.max_value !== null && field.max_value !== undefined;
  if (hasMin && hasMax) {
    if ((field.min_value as number) > (field.max_value as number)) return 'The lower limit is above the upper limit.';
    if (field.min_value === field.max_value && (field.min_inclusive === false || field.max_inclusive === false)) {
      return 'Equal limits must both be inclusive.';
    }
  }
  // A number-with-limits field without limits is legal (hundreds exist in production; it behaves as a number).
  if (field.decimal_precision !== null && field.decimal_precision !== undefined
      && (field.decimal_precision < 0 || field.decimal_precision > 6)) {
    return 'Decimal places must be between 0 and 6.';
  }
  return null;
}

/**
 * Configuration the Android app installed on technicians' devices would misrepresent; the backend refuses
 * it (CONFIGURATION_NOT_SUPPORTED_BY_INSTALLED_CLIENTS). That app renders model-scoped rows to every
 * locomotive and enforces `required` on whatever it renders, and it shows/checks limits as inclusive.
 */
export function installedClientProblem(field: { required?: boolean | null; loco_models?: string[] | null;
  min_inclusive?: boolean | null; max_inclusive?: boolean | null }): string | null {
  if (field.min_inclusive === false || field.max_inclusive === false) {
    return 'Exclusive limits are not supported by the Android app on technicians\' devices; keep limits inclusive.';
  }
  if (field.required && field.loco_models && field.loco_models.length > 0) {
    return 'A field limited to some locomotive models must be optional: the Android app on technicians\' devices '
      + 'shows it to every model and would make every technician fill it.';
  }
  return null;
}

/** Canonical locomotive model keys, as the backend stores them ("WAP-7" -> "WAP7"). */
export function canonicalLocoModels(raw: string): string[] {
  const out: string[] = [];
  for (const part of raw.split(/[,\s]+/)) {
    const model = part.trim().toUpperCase().replace(/-/g, '');
    if (model && !out.includes(model)) out.push(model);
  }
  return out;
}

// ------------------------------------------------------------------------------- equipment ==

export interface EquipmentDependencies {
  mapping_count: number;
  active_mapping_count: number;
  template_count: number;
  active_template_count: number;
  checksheet_count: number;
  open_checksheet_count: number;
  deletable: boolean;
}

/** One sentence for the deactivate / delete confirmation. */
export function dependencySummary(deps: EquipmentDependencies): string {
  const parts: string[] = [];
  if (deps.active_mapping_count) parts.push(`${deps.active_mapping_count} active section mapping(s) will be switched off`);
  if (deps.template_count) parts.push(`${deps.template_count} template(s) stay as they are`);
  if (deps.checksheet_count) {
    parts.push(`${deps.checksheet_count} checksheet(s) keep their history`
      + (deps.open_checksheet_count ? ` (${deps.open_checksheet_count} still open)` : ''));
  }
  return parts.length ? `${parts.join('; ')}.` : 'Nothing refers to this equipment.';
}

export type EquipmentStatusFilter = 'all' | 'active' | 'inactive';

export interface DirectoryRow {
  equipment_code?: string | null;
  equipment_name?: string | null;
  description?: string | null;
  is_active?: boolean | null;
}

export function filterEquipment<T extends DirectoryRow>(rows: T[], query: string, status: EquipmentStatusFilter): T[] {
  const needle = query.trim().toLowerCase();
  return rows.filter((row) => {
    if (status === 'active' && row.is_active === false) return false;
    if (status === 'inactive' && row.is_active !== false) return false;
    if (!needle) return true;
    return [row.equipment_code, row.equipment_name, row.description]
      .some((value) => (value ?? '').toLowerCase().includes(needle));
  });
}
