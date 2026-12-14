import type { TemplateItem } from '../types/index.js';
import { templateStatus } from './adminCustomization.js';

/**
 * Narrowing hundreds of templates down to the one an Admin wants to edit.
 *
 * WHY THIS IS A PURE FUNCTION. The Template Fields page has to pick one template out of ~400
 * before any field editing can start. The rules below decide what an Admin sees, so they are
 * unit-tested here rather than buried in a component's render.
 *
 * EVERYTHING IS DECIDED FROM STRUCTURED METADATA the server supplies, never from the shape of a
 * template's name or code. That matters: production template codes include "1", "7" and
 * "M35-AUX-COMMON", so name-sniffing would misclassify a large part of the list.
 */

export type ScheduleFamilyFilter = 'ALL' | 'MINOR' | 'MAJOR' | 'TEST_BEFORE_AFTER';
/**
 * ACTIVE_AND_DRAFTS (default): live templates plus Drafts - a Draft is never live (its is_active is
 * always false) but it is exactly what an Admin opens this page for: adding its first checkpoints
 * before publishing. ACTIVE: live only. DRAFT / ARCHIVED: that lifecycle state. INACTIVE: everything
 * not live (unchanged meaning - includes drafts and archived). ALL: everything.
 */
export type StatusFilter = 'ALL' | 'ACTIVE_AND_DRAFTS' | 'ACTIVE' | 'DRAFT' | 'INACTIVE' | 'ARCHIVED';

export const STATUS_FILTER_OPTIONS: { value: StatusFilter; label: string }[] = [
  { value: 'ACTIVE_AND_DRAFTS', label: 'Active + Drafts' },
  { value: 'ACTIVE', label: 'Active (live)' },
  { value: 'DRAFT', label: 'Drafts' },
  { value: 'INACTIVE', label: 'Not live (inactive, drafts, archived)' },
  { value: 'ARCHIVED', label: 'Archived' },
  { value: 'ALL', label: 'All' },
];

export interface TemplateFilters {
  family: ScheduleFamilyFilter;
  /** Section id as a string, or '' for every section, or UNASSIGNED for templates with none. */
  sectionId: string;
  /** Equipment id as a string, or '' for all, or UNASSIGNED for section-wide templates. */
  equipmentId: string;
  /** '' for every technology. */
  technology: string;
  status: StatusFilter;
  search: string;
}

export const UNASSIGNED = 'UNASSIGNED';

export const EMPTY_TEMPLATE_FILTERS: TemplateFilters = {
  family: 'ALL',
  sectionId: '',
  equipmentId: '',
  technology: '',
  status: 'ACTIVE_AND_DRAFTS',
  search: '',
};

/** True when any filter is narrowing the list away from "everything". */
export function hasActiveTemplateFilters(filters: TemplateFilters): boolean {
  return (
    filters.family !== EMPTY_TEMPLATE_FILTERS.family ||
    filters.sectionId !== '' ||
    filters.equipmentId !== '' ||
    filters.technology !== '' ||
    filters.status !== EMPTY_TEMPLATE_FILTERS.status ||
    filters.search.trim() !== ''
  );
}

/**
 * Which schedule family a template belongs to, from its applicability rows.
 *
 * A template with TEST_BEFORE/TEST_AFTER stages is reported as TB/TA in its own right, because
 * that is how an Admin looks for it - it is still MINOR by family, so a MINOR filter matches it
 * too (see matchesFamily). A template with NO applicability rows is MAJOR: Major checksheets
 * resolve through section_equipment_map and deliberately write no applicability.
 */
export function templateFamily(
  template: TemplateItem
): 'MINOR' | 'MAJOR' | 'TEST_BEFORE_AFTER' | 'UNKNOWN' {
  // ABSENT IS NOT EMPTY. A backend that has not yet been restarted with the derived fields
  // sends neither key at all; a current backend sends an empty array for a Major template.
  // Conflating the two would classify every template as Major against an older backend and
  // make the Schedule filter silently wrong, so an absent field means "cannot tell" and the
  // family filter declines to exclude on it.
  if (template.schedule_families === undefined && template.workflow_stage_types === undefined) {
    return 'UNKNOWN';
  }
  const stages = template.workflow_stage_types ?? [];
  if (stages.some((s: string) => s === 'TEST_BEFORE' || s === 'TEST_AFTER')) return 'TEST_BEFORE_AFTER';
  const families = template.schedule_families ?? [];
  if (families.length === 0) return 'MAJOR';
  return families.includes('MINOR') ? 'MINOR' : 'MAJOR';
}

function matchesFamily(template: TemplateItem, filter: ScheduleFamilyFilter): boolean {
  if (filter === 'ALL') return true;
  const family = templateFamily(template);
  // Unclassifiable (older backend): never hidden. Showing a template that might not match is
  // recoverable; hiding the only route to its fields is not.
  if (family === 'UNKNOWN') return true;
  if (filter === 'MINOR') {
    // A TB/TA template is a Minor-schedule template; asking for Minor should not hide it.
    return family === 'MINOR' || family === 'TEST_BEFORE_AFTER';
  }
  return family === filter;
}

/** Search across the three identifiers an Admin actually knows a template by. */
function matchesSearch(template: TemplateItem, term: string): boolean {
  if (!term) return true;
  const haystack = [
    template.display_name,
    template.template_name,
    template.template_code,
    template.equipment_name,
    template.section_name,
  ]
    .filter(Boolean)
    .join(' ')
    .toLowerCase();
  return haystack.includes(term);
}

// The two equipment directories have independent primary keys.
function equipmentKey(template: TemplateItem): string {
  if (template.minor_inspection_equipment_id != null) return `minor:${template.minor_inspection_equipment_id}`;
  return template.equipment_id == null ? '' : String(template.equipment_id);
}

/**
 * Apply every filter. Legacy templates are NEVER hidden by an unset field: a template with no
 * section or no equipment drops out only when the Admin explicitly asks for a specific one, or
 * explicitly asks for the "Unassigned" bucket. Hiding them would make them uneditable, since
 * this page is the only way to reach their fields.
 */
export function filterTemplates(templates: TemplateItem[], filters: TemplateFilters): TemplateItem[] {
  const term = filters.search.trim().toLowerCase();
  return templates.filter((template) => {
    if (!matchesFamily(template, filters.family)) return false;

    if (filters.sectionId === UNASSIGNED) {
      if (template.section_id != null) return false;
    } else if (filters.sectionId && String(template.section_id ?? '') !== filters.sectionId) {
      return false;
    }

    if (filters.equipmentId === UNASSIGNED) {
      if (equipmentKey(template)) return false;
    } else if (filters.equipmentId && equipmentKey(template) !== filters.equipmentId) {
      return false;
    }

    if (filters.technology && (template.technology ?? '') !== filters.technology) return false;

    if (!matchesStatus(template, filters.status)) return false;

    return matchesSearch(template, term);
  });
}

function matchesStatus(template: TemplateItem, status: StatusFilter): boolean {
  const live = (template.effective_is_active ?? template.is_active) !== false;
  const lifecycle = templateStatus(template);
  switch (status) {
    case 'ACTIVE': return live;
    case 'ACTIVE_AND_DRAFTS': return live || lifecycle === 'DRAFT';
    case 'DRAFT': return lifecycle === 'DRAFT';
    case 'ARCHIVED': return lifecycle === 'ARCHIVED';
    case 'INACTIVE': return !live;
    default: return true;
  }
}

/** How many more templates would match if only the Status filter were "All" - so the page can say
 * that Status, not the search, is hiding them. */
export function hiddenByStatus(templates: TemplateItem[], filters: TemplateFilters): number {
  if (filters.status === 'ALL') return 0;
  return filterTemplates(templates, { ...filters, status: 'ALL' }).length - filterTemplates(templates, filters).length;
}

/** Short lifecycle label for a template that is not simply live ('' for a live Published one). */
export function lifecycleSuffix(template: TemplateItem): string {
  const lifecycle = templateStatus(template);
  if (lifecycle === 'DRAFT') return 'Draft';
  if (lifecycle === 'ARCHIVED') return 'Archived';
  return (template.effective_is_active ?? template.is_active) === false ? 'Inactive' : '';
}

export interface FilterOption {
  value: string;
  label: string;
}

/** The choices the dropdowns offer, built from the templates actually present so an Admin is
 * never offered a filter that would return nothing. */
export function templateFilterOptions(templates: TemplateItem[]): {
  sections: FilterOption[];
  equipment: FilterOption[];
  technologies: FilterOption[];
} {
  const sections = new Map<string, string>();
  const equipment = new Map<string, string>();
  const technologies = new Set<string>();
  let unassignedSection = false;
  let unassignedEquipment = false;

  for (const template of templates) {
    if (template.section_id != null) {
      sections.set(String(template.section_id), template.section_name || `Section ${template.section_id}`);
    } else {
      unassignedSection = true;
    }
    if (equipmentKey(template)) {
      equipment.set(
        equipmentKey(template),
        template.equipment_name || `Equipment ${template.minor_inspection_equipment_id ?? template.equipment_id}`
      );
    } else {
      unassignedEquipment = true;
    }
    if (template.technology) technologies.add(template.technology);
  }

  const byLabel = (a: FilterOption, b: FilterOption) => a.label.localeCompare(b.label);
  const sectionOptions = Array.from(sections, ([value, label]) => ({ value, label })).sort(byLabel);
  const equipmentOptions = Array.from(equipment, ([value, label]) => ({ value, label })).sort(byLabel);

  // The "no section"/"no equipment" buckets are offered only when such templates exist, and are
  // named so it is obvious they are reachable rather than missing.
  if (unassignedSection) sectionOptions.push({ value: UNASSIGNED, label: 'Unassigned / Legacy' });
  if (unassignedEquipment) equipmentOptions.push({ value: UNASSIGNED, label: 'No equipment (section-wide)' });

  return {
    sections: sectionOptions,
    equipment: equipmentOptions,
    technologies: Array.from(technologies).sort().map((value) => ({ value, label: value })),
  };
}

/**
 * Filters for opening ONE template by link (/template-fields?template=<id>, from the Templates page's
 * "Edit fields"). The default filter shows active templates only, so a Draft, Inactive or Archived
 * template would be filtered out and the page would silently switch to another template's fields.
 */
export function filtersForLinkedTemplate(template: TemplateItem): TemplateFilters {
  const lifecycle = templateStatus(template);
  const live = (template.effective_is_active ?? template.is_active) !== false;
  const status: StatusFilter = live || lifecycle === 'DRAFT' ? 'ACTIVE_AND_DRAFTS' : lifecycle === 'ARCHIVED' ? 'ARCHIVED' : 'INACTIVE';
  return { ...EMPTY_TEMPLATE_FILTERS, status };
}
