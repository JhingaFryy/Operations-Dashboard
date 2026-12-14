/**
 * One applicability configuration per (template, schedule family, workflow stage).
 *
 * Storage is still one row per Minor schedule variant (backend checksheet_template_applicability -
 * resolvers, frozen work packages and history depend on it). The Dashboard shows and edits those rows
 * as ONE configuration per template/stage. Rows of a group are only presented as one when their
 * required/active state matches; differences are kept as separate configurations, never merged.
 */
export const MINOR_VARIANTS = ['IA', 'IA0', 'IB', 'IC', 'IC0'] as const;
export const WORKFLOW_STAGES = ['TEST_BEFORE', 'SCHEDULE_INSPECTION', 'TEST_AFTER'] as const;
export const STAGE_LABELS: Record<string, string> = {
  TEST_BEFORE: 'Test Before',
  SCHEDULE_INSPECTION: 'Schedule Inspection',
  TEST_AFTER: 'Test After',
};

export interface ApplicabilityRow {
  id?: number;
  template_id?: number;
  schedule_family?: string;
  schedule_variant?: string;
  workflow_stage_type?: string;
  is_required?: boolean;
  is_active?: boolean;
}

export interface ApplicabilityConfiguration {
  required: boolean;
  active: boolean;
  variants: string[];
  ids: number[];
}

export interface ApplicabilityGroup {
  key: string;
  template_id: number;
  schedule_family: string;
  workflow_stage_type: string;
  rows: ApplicabilityRow[];
  /** One entry per distinct (required, active) combination - active ones first. */
  configurations: ApplicabilityConfiguration[];
  activeVariants: string[];
  /** Every row of the group shares one required/active state. */
  uniform: boolean;
}

const VARIANT_ORDER = new Map<string, number>(MINOR_VARIANTS.map((v, i) => [v, i]));
const STAGE_ORDER = new Map<string, number>(WORKFLOW_STAGES.map((s, i) => [s, i]));

export function sortVariants(variants: Iterable<string>): string[] {
  return [...new Set(variants)].sort((a, b) => (VARIANT_ORDER.get(a) ?? 99) - (VARIANT_ORDER.get(b) ?? 99));
}

export function groupKey(templateId: number, family: string, stage: string): string {
  return `${templateId}|${family}|${stage}`;
}

export function groupApplicability(rows: ApplicabilityRow[]): ApplicabilityGroup[] {
  const groups = new Map<string, ApplicabilityGroup>();
  for (const row of rows) {
    if (row.template_id == null || !row.schedule_family || !row.workflow_stage_type || !row.schedule_variant) continue;
    const key = groupKey(row.template_id, row.schedule_family, row.workflow_stage_type);
    let group = groups.get(key);
    if (!group) {
      group = { key, template_id: row.template_id, schedule_family: row.schedule_family, workflow_stage_type: row.workflow_stage_type,
        rows: [], configurations: [], activeVariants: [], uniform: true };
      groups.set(key, group);
    }
    group.rows.push(row);
  }
  for (const group of groups.values()) {
    group.rows.sort((a, b) => (VARIANT_ORDER.get(a.schedule_variant ?? '') ?? 99) - (VARIANT_ORDER.get(b.schedule_variant ?? '') ?? 99));
    const configs = new Map<string, ApplicabilityConfiguration>();
    for (const row of group.rows) {
      const required = Boolean(row.is_required);
      const active = Boolean(row.is_active);
      const k = `${active}|${required}`;
      const c = configs.get(k) ?? { required, active, variants: [], ids: [] };
      c.variants.push(row.schedule_variant as string);
      if (row.id != null) c.ids.push(row.id);
      configs.set(k, c);
    }
    group.configurations = [...configs.values()].sort((a, b) => Number(b.active) - Number(a.active) || Number(b.required) - Number(a.required));
    group.activeVariants = sortVariants(group.rows.filter((r) => r.is_active).map((r) => r.schedule_variant as string));
    group.uniform = group.configurations.length === 1;
  }
  return [...groups.values()].sort((a, b) => a.template_id - b.template_id
    || (STAGE_ORDER.get(a.workflow_stage_type) ?? 9) - (STAGE_ORDER.get(b.workflow_stage_type) ?? 9));
}

export function toggleVariant(selected: string[], variant: string): string[] {
  return selected.includes(variant) ? selected.filter((v) => v !== variant) : sortVariants([...selected, variant]);
}

/** Editor starting point from a group's existing rows: the ACTIVE variants are checked; required is
 * the active rows' shared value (true when there are none); mixedRequired flags a group whose active
 * rows disagree, so the editor can say that saving will make them consistent. */
export function editorDefaults(rows: ApplicabilityRow[]): { selected: string[]; required: boolean; mixedRequired: boolean } {
  const active = rows.filter((r) => r.is_active);
  const requiredValues = new Set(active.map((r) => Boolean(r.is_required)));
  return {
    selected: sortVariants(active.map((r) => r.schedule_variant as string)),
    required: requiredValues.size === 1 ? [...requiredValues][0] : true,
    mixedRequired: requiredValues.size > 1,
  };
}

export interface BulkChange {
  schedule_variant: string;
  action: 'CREATE' | 'REACTIVATE' | 'UPDATE' | 'DEACTIVATE' | 'UNCHANGED' | string;
}

/** Variants grouped by what a save does to them, for the review summary. */
export function summarizeChanges(changes: BulkChange[]): Record<'added' | 'reactivated' | 'updated' | 'removed' | 'unchanged', string[]> {
  const out = { added: [] as string[], reactivated: [] as string[], updated: [] as string[], removed: [] as string[], unchanged: [] as string[] };
  for (const c of changes) {
    const bucket = c.action === 'CREATE' ? 'added' : c.action === 'REACTIVATE' ? 'reactivated' : c.action === 'UPDATE' ? 'updated'
      : c.action === 'DEACTIVATE' ? 'removed' : 'unchanged';
    out[bucket].push(c.schedule_variant);
  }
  return out;
}

export function hasChanges(changes: BulkChange[]): boolean {
  return changes.some((c) => c.action !== 'UNCHANGED');
}

/** Stages a template may be configured for: a Minor Inspection performa only ever applies to Schedule
 * Inspection (the backend enforces this); other templates keep every stage. */
export function stagesForTemplate(template: { minor_inspection_equipment_id?: number | null } | undefined): string[] {
  return template?.minor_inspection_equipment_id != null ? ['SCHEDULE_INSPECTION'] : [...WORKFLOW_STAGES];
}
