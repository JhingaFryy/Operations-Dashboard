import type { UserProfile } from '../types/index.js';

/**
 * Who is offered the "Operations Dashboard" button on the BL-DCMS Dashboard.
 *
 * THIS IS PRESENTATION, NOT A BOUNDARY. Clicking the button mints a single-use handoff code;
 * the Operations Dashboard then redeems it and applies its OWN authorization - it owns the
 * dashboard_access entitlement and re-checks it every time. Nothing here can grant access, and
 * relaxing it cannot weaken anything.
 *
 * WHY IT DOES NOT CONSULT OD ENTITLEMENT. BL-DCMS has no dashboard_access model - that table
 * belongs to the Operations Dashboard. Guessing at it here would be a second, drifting copy of
 * a rule this application cannot see. So the test is deliberately coarse and uses only what
 * BL-DCMS knows reliably about its own users: their role.
 *
 * A TECHNICIAN IS THE ONE EXCLUSION, and it is a certainty rather than a guess: the Operations
 * Dashboard refuses every Technician outright, under any entitlement, so offering them a button
 * that can only fail is worse than not offering it. Everyone else is offered it and the
 * Operations Dashboard decides - which is the right way round when BL-DCMS cannot know.
 */
export function canOpenOperationsDashboard(user: Pick<UserProfile, 'role'> | null | undefined): boolean {
  if (!user) return false;
  return user.role !== 'Technician';
}
