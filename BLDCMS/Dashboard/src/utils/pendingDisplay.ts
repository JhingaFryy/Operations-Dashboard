/**
 * Display helpers for the Pending Checksheets panel.
 *
 * Rule for this page: operational users never see a raw backend enum. TEST_BEFORE becomes
 * "Test Before", OVERHAUL becomes "Overhauling", and the schedule badge shows the variant alone
 * (IA / IOH) rather than "MINOR IA" - the family is an implementation detail of which resolver
 * produced the row, not something shed staff say.
 */

import type { PendingRequirementItem, PendingVisitGroup } from '../types';

const WORKFLOW_STAGE_LABELS: Record<string, string> = {
  TEST_BEFORE: 'Test Before',
  SCHEDULE_INSPECTION: 'Schedule Inspection',
  TEST_AFTER: 'Test After'
};

const MAINTENANCE_TYPE_LABELS: Record<string, string> = {
  OVERHAUL: 'Overhauling',
  GC: 'GC'
};

/** Minor only. Null for Major, which is equipment-wise and has no stage. */
export function workflowStageLabel(stage?: string | null): string | null {
  if (!stage) return null;
  return WORKFLOW_STAGE_LABELS[stage] ?? titleise(stage);
}

export function maintenanceTypeLabel(maintenanceType?: string | null): string | null {
  if (!maintenanceType) return null;
  return MAINTENANCE_TYPE_LABELS[maintenanceType] ?? titleise(maintenanceType);
}

/**
 * The schedule badge: IA / IB / IC / IOH / TOH. Falls back to the family only when the variant is
 * genuinely absent, which is the one case where the variant cannot carry the meaning alone.
 */
export function scheduleBadgeLabel(group: Pick<PendingVisitGroup, 'schedule_family' | 'schedule_variant'>): string {
  return group.schedule_variant || group.schedule_family || 'Unscheduled';
}

/** "IN_SHED" -> "In Shed". */
export function visitStatusLabel(status?: string | null): string {
  if (!status) return 'Unknown';
  return titleise(status);
}

/**
 * The line that names the work itself, beneath the section heading.
 *
 * MINOR performa rows (Test Before / Test After) legitimately have no equipment and live under
 * SHIFT - they read as just "Test Before". MINOR inspection and MAJOR rows lead with the
 * equipment. MAJOR additionally distinguishes maintenance type, because one equipment can resolve
 * to several templates separated only by it (Traction Motor GC vs Overhauling).
 *
 * Never emits an "Equipment: —" placeholder: an absent dimension is simply omitted. A Major
 * direct checksheet (M6-HR) has no equipment and never gets a fabricated one.
 */
export function requirementWorkLabel(item: PendingRequirementItem): string {
  // Minor Inspection directory equipment reads as its section performa prints it: the frozen
  // server label ("A - VCD" where the letter is printed, "HB CUBICLE-1" where no code is printed).
  // Older snapshots without a label fall back to code - name. Never hardcoded here.
  if (item.minor_inspection_equipment_label) return item.minor_inspection_equipment_label;
  if (item.minor_inspection_equipment_code && item.minor_inspection_equipment_name) {
    return `${item.minor_inspection_equipment_code} - ${item.minor_inspection_equipment_name}`;
  }
  const parts: string[] = [];
  if (item.equipment_name) parts.push(item.equipment_name);

  const stage = workflowStageLabel(item.workflow_stage_type);
  if (stage) parts.push(stage);

  const maintenance = maintenanceTypeLabel(item.maintenance_type);
  if (maintenance) parts.push(maintenance);

  // Nothing else identified the work (a Major direct checksheet, say) - the template name is the
  // only meaningful descriptor left, so it leads instead of merely annotating.
  if (parts.length === 0) return item.template_name;
  return parts.join(' / ');
}

/**
 * Secondary line: the template that will actually be filled in. Suppressed when it would just
 * repeat the work label above it.
 */
export function requirementTemplateSubLabel(item: PendingRequirementItem): string | null {
  // A Minor Inspection equipment checksheet's template is that equipment itself - the sub-label
  // names the stage instead of repeating "<Section> Minor Inspection - A - VCD".
  if (item.minor_inspection_equipment_code) return workflowStageLabel(item.workflow_stage_type);
  const work = requirementWorkLabel(item);
  return work === item.template_name ? null : item.template_name;
}

function titleise(value: string): string {
  return value
    .toLowerCase()
    .split(/[_\s]+/)
    .filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ');
}
