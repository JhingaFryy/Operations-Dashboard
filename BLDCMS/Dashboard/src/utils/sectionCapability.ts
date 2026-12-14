/**
 * What the signed-in account's SECTION permits, as the server computed it.
 *
 * PPIO is a planning section: planning staff belong to it so they can be authorised and scoped,
 * and so they can route bookings in the Operations Dashboard - but it performs no checksheet
 * work. In BL-DCMS that means a PPIO account sees a much smaller application.
 *
 * THE RULE IS NOT DUPLICATED HERE. The backend sends `capabilities.can_perform_checksheet_work`
 * on /auth/me (computed by app/domain/section_capability), and this module only reads it. BL-DCMS
 * authorization is role-only underneath, so "Supervisor" alone cannot distinguish a planner from
 * a maintenance Supervisor - which is exactly why the capability is server-issued rather than
 * re-derived from a section name in the browser. A second copy of the rule here is how the
 * sidebar would start hiding actions the backend allows, or showing ones it refuses.
 *
 * NAVIGATION IS A CONVENIENCE, NEVER THE BOUNDARY. Every page below is independently guarded on
 * the server, and the route guards in AppRoutes.tsx apply regardless of what the sidebar shows.
 * Hiding a link stops nobody from typing the URL.
 */

export interface CapabilityCarrier {
  role?: string | null;
  /** Server-issued. Absent on a response from a build predating it. */
  capabilities?: {
    can_perform_checksheet_work?: boolean | null;
    is_planning_section?: boolean | null;
    is_ppio_member?: boolean | null;
    can_use_web_dashboard?: boolean | null;
    can_plan_schedules?: boolean | null;
  } | null;
}

/**
 * Whether this account may take part in the checksheet workflow.
 *
 * DEFAULTS TO TRUE when the server said nothing. That is the safe direction HERE and only here:
 * a missing capability means an older backend, and every existing account is a maintenance
 * account, so defaulting to false would empty the sidebar for the entire shed on a version skew.
 * It costs nothing in security terms, because this value only decides what is DISPLAYED - the
 * server refuses the action either way.
 */
export function canPerformChecksheetWork(user: CapabilityCarrier | null | undefined): boolean {
  const flag = user?.capabilities?.can_perform_checksheet_work;
  return flag === undefined || flag === null ? true : Boolean(flag);
}

/** Whether this account belongs to a planning section. */
export function isPlanningUser(user: CapabilityCarrier | null | undefined): boolean {
  if (!user) return false;
  const explicit = user.capabilities?.is_planning_section;
  if (explicit !== undefined && explicit !== null) return Boolean(explicit);
  // Derived from the other flag rather than from a section name, so there is still only one rule.
  return user.capabilities?.can_perform_checksheet_work === false;
}

/**
 * Whether this account may read the user directory (GET /users/). Mirrors the backend's
 * require_users_view exactly: Admin, or a planning-section account. A maintenance Supervisor may
 * not - so pages must not request the directory for one (the 403 used to take every other filter
 * lookup down with it). Display only; the server enforces the rule either way.
 */
export function canViewUserDirectory(user: CapabilityCarrier | null | undefined): boolean {
  if (!user) return false;
  return user.role === 'Admin' || isPlanningUser(user);
}

/** The nav entry shape this module needs. */
export interface NavVisibilityItem {
  label: string;
  path: string;
  adminOnly: boolean;
}

/**
 * The paths a planning account may navigate to. An ALLOW-LIST, not a deny-list: a page added
 * later is hidden from planners until someone decides it belongs here, rather than appearing by
 * default. Matches the specified PPIO sidebar exactly.
 */
export const PLANNING_NAV_PATHS: readonly string[] = [
  '/dashboard',
  '/checksheets',
  // '/users' REMOVED 2026-11-26: the Users page is Admin-only (route guard ADMIN_ONLY), so offering
  // it to a planner only led to the Forbidden page. Users stays visible to Admin alone.
  '/checksheet-applicability', // "Pending Checksheets"
  '/shed-visit-history',       // "Shed Visits"
  '/reports',
  '/settings',
  '/schedule-planning',        // PPIO Schedule Planning (opens the Operations Dashboard page)
];

/**
 * Which nav items to show.
 *
 * A maintenance account keeps exactly the behaviour it had: everything that is not `adminOnly`,
 * plus everything if Admin. A planning account instead gets the allow-list above - which both
 * ADDS Users (ordinarily Admin-only, and genuinely needed for planning) and REMOVES the
 * maintenance pages, so it is not expressible as a tweak to the adminOnly flag.
 */
export function visibleNavItems<T extends NavVisibilityItem>(
  items: readonly T[],
  user: CapabilityCarrier | null | undefined
): T[] {
  if (isPlanningUser(user)) {
    const allowed = new Set(PLANNING_NAV_PATHS);
    return items.filter((item) => allowed.has(item.path));
  }
  return items.filter((item) => !item.adminOnly || user?.role === 'Admin');
}

/**
 * PPIO centralized planning, decision D1 (2026-11-26): an active PPIO Technician holds EXACTLY the
 * PPIO Supervisor's capabilities, including this web Dashboard.
 *
 * The Dashboard's pages branch on `role === 'Supervisor'` in many places, and every one of those
 * branches already handles a PPIO Supervisor as a planner (read-only, no checksheet work). So the
 * faithful way to give a PPIO Technician the identical experience is to PRESENT them with the
 * Supervisor role for UI decisions only, and nothing else:
 *   - the stored account role is untouched and still displayed (accountRole);
 *   - the server still receives and enforces "Technician" - every refusal is server-side;
 *   - it applies only when the SERVER says is_ppio_member AND can_use_web_dashboard. Any other
 *     Technician keeps role 'Technician' and is refused a session exactly as before.
 */
export function presentationRole(rawRole: string, user: CapabilityCarrier | null | undefined): string {
  if (rawRole === 'Technician' && user?.capabilities?.is_ppio_member === true
      && user.capabilities.can_use_web_dashboard === true) {
    return 'Supervisor';
  }
  return rawRole;
}

/** Whether a web Dashboard session may be held: everyone except a Technician the server has not
 *  admitted. Mirrors section_capability.can_use_web_dashboard; the server refuses regardless. */
export function canUseWebDashboard(role: string, user: CapabilityCarrier | null | undefined): boolean {
  if (role !== 'Technician') return true;
  return user?.capabilities?.can_use_web_dashboard === true;
}

/** Schedule Planning (in the Operations Dashboard): Admin and PPIO members, server-decided. */
export function canPlanSchedules(user: CapabilityCarrier | null | undefined): boolean {
  return user?.capabilities?.can_plan_schedules === true;
}
