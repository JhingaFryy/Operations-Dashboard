/** Presentation helpers for Shed Visit History - grouping and labels only. The backend has already
 * scoped everything it returns; nothing here decides what a user may see. Mirrors the Operations
 * Dashboard page's grouping so both archives read the same. */
import type { ShedVisitChecksheetHistory, ShedVisitHistoryRow } from '../types';

export const NOT_RECORDED = 'Not recorded';

const GROUP_ORDER = ['TEST_BEFORE', 'SCHEDULE_INSPECTION', 'TEST_AFTER', 'MAJOR'];
const GROUP_LABELS: Record<string, string> = {
  TEST_BEFORE: 'Test Before',
  SCHEDULE_INSPECTION: 'Minor Inspection',
  TEST_AFTER: 'Test After',
  MAJOR: 'Major schedule',
  UNCLASSIFIED: 'Other checksheets'
};

/** A group this page does not know yet (a future TI or GC workflow) keeps its own name. */
export function checksheetGroupLabel(group: string): string {
  return GROUP_LABELS[group] ?? group.replace(/_/g, ' ');
}

export interface ChecksheetGroup {
  key: string;
  label: string;
  count: number;
  sections: { sectionName: string; items: ShedVisitChecksheetHistory[] }[];
}

export function groupChecksheets(items: ShedVisitChecksheetHistory[]): ChecksheetGroup[] {
  const groups = new Map<string, ShedVisitChecksheetHistory[]>();
  for (const item of items) {
    groups.set(item.workflow_group, [...(groups.get(item.workflow_group) ?? []), item]);
  }
  const rank = (key: string) => {
    const i = GROUP_ORDER.indexOf(key);
    return i === -1 ? GROUP_ORDER.length : i;
  };
  return Array.from(groups.entries())
    .sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b))
    .map(([key, list]) => {
      const sections = new Map<string, ShedVisitChecksheetHistory[]>();
      for (const item of list) {
        const name = item.section_name ?? 'Section not recorded';
        sections.set(name, [...(sections.get(name) ?? []), item]);
      }
      return {
        key,
        label: checksheetGroupLabel(key),
        count: list.length,
        sections: Array.from(sections.entries())
          .sort(([a], [b]) => a.localeCompare(b))
          .map(([sectionName, bucket]) => ({
            sectionName,
            items: [...bucket].sort(
              (a, b) =>
                (a.equipment_label ?? a.template_name ?? '').localeCompare(b.equipment_label ?? b.template_name ?? '') ||
                a.checksheet_id - b.checksheet_id
            )
          }))
      };
    });
}

export function familyLabel(family: string | null | undefined): string {
  if (family === 'MINOR') return 'Minor';
  if (family === 'MAJOR') return 'Major';
  return family ?? NOT_RECORDED;
}

export function isAdminReset(row: ShedVisitHistoryRow): boolean {
  return row.closure?.kind === 'ADMIN_RESET';
}

export function historyStatusLabel(row: ShedVisitHistoryRow): string {
  if (row.status === 'CLOSED') return row.closure?.label ?? 'Closed';
  if (row.status === 'READY') return 'Ready';
  return 'In shed';
}

/** "2h 14m" / "38m" / "3d 4h"; null is "Not recorded", never a zero. */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || seconds < 0) return NOT_RECORDED;
  const totalMinutes = Math.floor(seconds / 60);
  if (totalMinutes < 1) return '<1m';
  const days = Math.floor(totalMinutes / 1440);
  const hours = Math.floor((totalMinutes % 1440) / 60);
  const minutes = totalMinutes % 60;
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return `${hours}h ${minutes}m`;
  return `${minutes}m`;
}

/** Only this backend's own signed-document route is ever fetched. */
export function signedDocumentChecksheetId(url: string | null): number | null {
  const match = url ? /^\/checksheet\/(\d+)\/signed-document$/.exec(url) : null;
  return match ? Number(match[1]) : null;
}
