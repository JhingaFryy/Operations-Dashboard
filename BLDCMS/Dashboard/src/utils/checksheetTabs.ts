import { isPlanningUser, type CapabilityCarrier } from './sectionCapability.js';
export type ChecksheetTab = 'minor' | 'major' | 'tbta' | 'all';
export function checksheetTabs(user: (CapabilityCarrier & { section_id?: number | null; section_code?: string | null; section_name?: string | null }) | null): ChecksheetTab[] {
  if (!user) return [];
  if (user.role === 'Admin' || (user.role === 'Supervisor' && isPlanningUser(user))) return ['minor', 'major', 'tbta', 'all'];
  if (user.role !== 'Supervisor' || !user.section_id) return [];
  if ([user.section_code, user.section_name].some(value => value?.trim().toUpperCase() === 'SHIFT')) return ['tbta'];
  return ['minor', 'major'];
}
