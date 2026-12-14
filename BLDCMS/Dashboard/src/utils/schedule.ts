/**
 * Schedule presentation helpers.
 *
 * Schedule is ALWAYS read from a checksheet's own schedule_family/schedule_variant columns, which
 * the backend copies from the owning shed visit at creation time and validates against it
 * (checksheet_service._ensure_active_shed_visit_ownership). Nothing here - and nothing anywhere
 * in this Dashboard - infers a schedule by parsing a template name.
 */

/** Minor variants, then Major. TI/GC are intentionally absent until actually implemented. */
export const SCHEDULE_FAMILIES = ['MINOR', 'MAJOR'] as const;

export const SCHEDULE_VARIANTS: Record<string, string[]> = {
  // IA0/IC0 are distinct Minor variants - never folded into IA/IC in filters or labels.
  MINOR: ['IA', 'IA0', 'IB', 'IC', 'IC0'],
  MAJOR: ['IOH', 'TOH']
};

/** Flat list for filter dropdowns: IA, IA0, IB, IC, IC0, IOH, TOH. */
export const ALL_SCHEDULE_VARIANTS = [
  ...SCHEDULE_VARIANTS.MINOR,
  ...SCHEDULE_VARIANTS.MAJOR
];

/**
 * Human label for a schedule pair. The variant alone is what shed staff say ("39018 is on IA"),
 * so it leads; the family is only shown when the variant is missing, which is the one case where
 * the variant cannot carry the meaning on its own.
 */
export function scheduleLabel(
  family?: string | null,
  variant?: string | null
): string {
  if (variant) return variant;
  if (family) return family;
  return 'Unscheduled';
}

/** Family implied by a variant - used when only the variant is known. */
export function familyForVariant(variant?: string | null): string | null {
  if (!variant) return null;
  if (SCHEDULE_VARIANTS.MINOR.includes(variant)) return 'MINOR';
  if (SCHEDULE_VARIANTS.MAJOR.includes(variant)) return 'MAJOR';
  return null;
}
