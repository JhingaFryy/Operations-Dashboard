/**
 * Who may see the "Under AMC" control, and what the row should say.
 *
 * WHY THIS IS A SEPARATE MODULE. The Dashboard has no component-rendering test harness - no vitest,
 * no Testing Library, no jsdom; `npm test` compiles src/utils/__tests__ and runs it under
 * `node --test`. A visibility rule left inline in PendingChecksheetsPage.tsx would therefore be
 * untestable, and the first version of this feature shipped with exactly that problem: nothing could
 * have caught that the toggle never appeared. The page imports these functions rather than repeating
 * the conditions, so what is tested here is the decision the page actually makes.
 *
 * WHAT THE DECISION IS ALLOWED TO DEPEND ON - and what it must not:
 *   * `amc_eligible`, decided SERVER-SIDE (MINOR/MAJOR schedule work only, never Test Before or Test
 *     After). The page never works out eligibility for itself, so it cannot offer a control the
 *     server would refuse.
 *   * the user's role, and for a Supervisor their section.
 *   * `is_active`, because a deactivated requirement is not expected on this visit at all, so AMC
 *     would say nothing about it.
 *
 * It must NOT depend on an existing checksheet. A requirement with no checksheet_header at all is the
 * MAIN case: 914 of production's active requirements have none, because unstarted work is what the
 * Pending Checksheets panel is for. AMC is stored on the requirement, not on a checksheet.
 */

export type AmcRole = string | null | undefined;

/** Only what the decision reads. Structural, so a PendingRequirementItem satisfies it without this
 *  module depending on that interface - and so the tests' fixtures are exactly the real input. */
export interface AmcRequirementView {
  amc_eligible?: boolean;
  is_active?: boolean;
  is_required?: boolean;
  section_id?: number | null;
  effective_state?: string;
  under_amc?: boolean;
}

/** The three roles BL-DCMS stores, compared case-insensitively.
 *
 * `users.role` is a free VARCHAR written by several systems with no CHECK constraint, and the backend
 * already normalizes it case-insensitively (Operations Dashboard's core/roles.py). A strict
 * `role === 'Supervisor'` here would hide the control from a legitimately-Supervisor account whose row
 * happens to read 'supervisor' - the UI would silently disagree with the server about who may act.
 */
function normalizedRole(role: AmcRole): 'ADMIN' | 'SUPERVISOR' | 'TECHNICIAN' | null {
  const value = (role ?? '').trim().toUpperCase();
  if (value === 'ADMIN') return 'ADMIN';
  if (value === 'SUPERVISOR') return 'SUPERVISOR';
  if (value === 'TECHNICIAN') return 'TECHNICIAN';
  // Anything unrecognised gets nothing. Failing closed matches the backend, which refuses an unknown
  // role rather than treating it as harmless.
  return null;
}

export interface AmcViewer {
  role: AmcRole;
  sectionId?: number | null;
}

/** Whether `viewer` may change this requirement's AMC state at all, ignoring the row. */
export function canToggleAmc(viewer: AmcViewer | null | undefined): boolean {
  const role = normalizedRole(viewer?.role);
  // Admin and Supervisor only. A Technician has no override authority of any kind.
  return role === 'ADMIN' || role === 'SUPERVISOR';
}

/**
 * Whether the AMC control should be rendered on THIS row for THIS viewer.
 *
 * A Supervisor is limited to their own section. The list endpoint already scopes a Supervisor's
 * response to their section, so in practice every row they see is theirs - but the rule is checked
 * here too, because "the server probably filtered it" is not a reason to render a control that would
 * be refused. Operations Dashboard enforces the same rule against the requirement's section snapshot,
 * and that enforcement - not this function - is the authorization.
 */
export function shouldShowAmcToggle(
  item: AmcRequirementView,
  viewer: AmcViewer | null | undefined,
): boolean {
  if (!canToggleAmc(viewer)) return false;
  // Server-decided eligibility: MINOR/MAJOR schedule work only, never TB/TA.
  if (!item.amc_eligible) return false;
  // Deactivated means "not expected on this visit at all", so AMC adds nothing to it.
  if (item.is_active === false) return false;

  if (normalizedRole(viewer?.role) === 'ADMIN') return true;
  // Supervisor: own section only. A row with no section cannot be attributed to one, so no
  // Supervisor owns it - Admin-only, matching the backend's AMC_SECTION_UNKNOWN refusal.
  if (item.section_id == null) return false;
  return viewer?.sectionId != null && viewer.sectionId === item.section_id;
}

/** True when this row is currently Under AMC, from the server's resolved state. */
export function isUnderAmc(item: AmcRequirementView): boolean {
  // effective_state is the server's single resolved answer and is preferred; under_amc is the
  // fallback for a response from a backend that predates it.
  if (item.effective_state) return item.effective_state === 'UNDER_AMC';
  return item.under_amc === true;
}

/**
 * The badge this row should show for its requirement state - exactly one of them.
 *
 * Three states that mean different things, and the page must never let one be read as another:
 * DEACTIVATED (not expected at all), UNDER AMC (applicable, but outside Firm Staff own it under
 * contract) and OPTIONAL (may be done, never blocks). Resolved in the same precedence order the
 * server uses.
 */
export function amcRequirementBadge(
  item: AmcRequirementView,
): 'DEACTIVATED' | 'UNDER AMC' | 'Optional' | 'Required' {
  if (item.is_active === false) return 'DEACTIVATED';
  if (isUnderAmc(item)) return 'UNDER AMC';
  return item.is_required ? 'Required' : 'Optional';
}

/** The label for the toggle itself. */
export function amcToggleLabel(item: AmcRequirementView): 'Under AMC' | 'Remove from AMC' {
  return isUnderAmc(item) ? 'Remove from AMC' : 'Under AMC';
}
