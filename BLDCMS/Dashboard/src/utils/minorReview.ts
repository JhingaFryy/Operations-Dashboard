/**
 * The Checksheets page's Minor Inspection card hierarchy, as pure functions.
 *
 * WHY THIS IS NOT IN THE COMPONENT. The rules below decide what a Supervisor and an Admin each
 * see, which cards exist, which are expandable, and whether a Sign button may appear - decisions
 * that must be identical every time and are worth testing directly rather than through a render.
 * This deployment has no browser test runner installed (see tsconfig.tests.json), so logic that
 * lives here is genuinely covered by `npm test` while logic buried in JSX would not be.
 *
 * AUTHORIZATION IS NOT DECIDED HERE. `canSign` below reads a flag the SERVER computed from the
 * authenticated user row; nothing in this file grants anything. The backend refuses an
 * unauthorized approve/reject/sign regardless of what these functions return.
 */

export type SectionReadiness =
  | 'READY'
  | 'NOT_SECTION_SIGNOFF_VISIT'
  | 'WORK_PACKAGE_UNAVAILABLE'
  | 'NOT_FROZEN'
  | 'NO_REQUIREMENTS'
  | 'MISSING_CHECKSHEETS'
  | 'NOT_ALL_APPROVED'
  | 'ALREADY_SIGNED'
  | 'SIGNOFF_SCOPE_MISMATCH';

export interface MinorChecksheetItem {
  /** Shed-out history view: listed for reference only, never reviewed from there. */
  read_only?: boolean;
  /** Shed-Out (CLOSED) visit: a checksheet submitted before Shed Out may be approved, never rejected. */
  approve_only?: boolean;
  requirement_id?: number | null;
  checksheet_id: number | null;
  minor_inspection_equipment_id: number | null;
  template_id: number;
  equipment_name: string;
  display_order: number;
  status: string | null;
  technician_name?: string | null;
  submitted_at?: string | null;
  approved_at?: string | null;
  rejection_reason?: string | null;
  locked_by_signoff: boolean;
  /** PPIO Phase 2: recorded under an earlier schedule of this visit and carried into the current scope. */
  carried_forward?: boolean;
  recorded_schedule_variant?: string | null;
}

export interface MinorSectionReview {
  section_id: number;
  section_name: string;
  total_required: number;
  approved_count: number;
  submitted_count: number;
  rejected_count: number;
  not_started_count: number;
  readiness: SectionReadiness;
  reason_text?: string | null;
  signoff_status?: string | null;
  signed_at?: string | null;
  signed_by_name?: string | null;
  signoff_id?: number | null;
  signed_document_available: boolean;
  can_sign: boolean;
  checksheets: MinorChecksheetItem[];
  /** PPIO Phase 2: revised maintenance scope. */
  signoff_scope_version?: number | null;
  signoff_carried_forward?: boolean;
  signoff_scope_mismatch?: boolean;
  resign_required?: boolean;
  historical_signoffs?: HistoricalSignoff[];
}

/** A superseded sign-off: it attests ONLY the scope it was signed for, up to its own signing time. */
export interface HistoricalSignoff {
  signoff_id: number;
  scope_version: number;
  schedule_variant?: string | null;
  signed_at?: string | null;
  signed_by_name?: string | null;
  signed_by_employee_id?: string | null;
  superseded_at?: string | null;
  checksheet_count: number;
  signed_document_available: boolean;
}

export interface MinorVisitReview {
  shed_visit_id: number;
  loco_number: string;
  locomotive_type?: string | null;
  schedule_variant?: string | null;
  technology?: string | null;
  arrival_at?: string | null;
  section_signoff_workflow: boolean;
  total_required: number;
  approved_count: number;
  sections_total: number;
  sections_signed: number;
  sections: MinorSectionReview[];
  scope_version?: number | null;
  scope_revised?: boolean;
  sections_resign_required?: number;
  /** Shed-out history view (read-only): the visit has left the shed. */
  read_only?: boolean;
  status?: string | null;
  departed_at?: string | null;
}

export interface MinorReviewResponse {
  visits: MinorVisitReview[];
  unavailable_reason?: string | null;
  /** History mode: one bounded server-side page of shed-out visits. */
  history?: boolean;
  total?: number | null;
  page?: number | null;
  page_size?: number | null;
}

/** Search for the shed-out history view (server-side, paginated). */
export interface MinorHistoryQuery {
  loco_number?: string;
  shed_visit_id?: number;
  page: number;
  page_size: number;
}

/** Total pages of a history response (at least 1). */
export function historyPageCount(total: number | null | undefined, pageSize: number): number {
  return Math.max(1, Math.ceil((total ?? 0) / Math.max(1, pageSize)));
}

/**
 * A visit card's stable identity.
 *
 * shed_visit_id ALONE, never loco_number + schedule. The same locomotive has IA many times over
 * its life; keying on the displayed text would merge two unrelated visits into one card, so
 * expanding one would expand the other and a Sign action could land on the wrong visit.
 */
export function visitKey(visit: Pick<MinorVisitReview, 'shed_visit_id'>): string {
  return `visit:${visit.shed_visit_id}`;
}

/** A section card's identity, scoped inside its visit for the same reason. */
export function sectionKey(
  visit: Pick<MinorVisitReview, 'shed_visit_id'>,
  section: Pick<MinorSectionReview, 'section_id'>
): string {
  return `visit:${visit.shed_visit_id}::section:${section.section_id}`;
}

/**
 * Whether this user sees section cards inside a locomotive card.
 *
 * A Supervisor already operates inside ONE section - `users.section_id` is a single column and
 * there is no multi-section assignment anywhere in the schema - so rendering a section card for
 * them is a redundant click that shows exactly what its parent already said. They go straight
 * from the locomotive to their own checksheets. An Admin sees every section, so the section level
 * is real for them and is where the hierarchy belongs.
 */
export function showsSectionCards(role: string | undefined, sections: MinorSectionReview[]): boolean {
  if (role === 'Supervisor') return false;
  return sections.length > 0;
}

/** The progress line for a locomotive header: "M2-HR  14 submitted / 19 required".
 *
 * Built from the counts the API already sent, never recomputed from the checksheet list - the
 * backend owns what "required" means (the frozen package), and a second tally here could disagree
 * with the section subheader sitting directly below it.
 */
export function sectionProgressLabel(section: MinorSectionReview): string {
  return `${section.submitted_count} submitted / ${section.total_required} required`;
}

/** The same line for a whole visit, summing only the sections this user can see. */
export function visitProgressLabel(visit: MinorVisitReview): string {
  const submitted = visit.sections.reduce((n, s) => n + s.submitted_count, 0);
  const required = visit.sections.reduce((n, s) => n + s.total_required, 0);
  return `${submitted} submitted / ${required} required`;
}

/** The section subheader's own breakdown, in a fixed order, from the API's counts. */
export function sectionCountBreakdown(
  section: MinorSectionReview
): { label: string; value: number }[] {
  return [
    { label: 'required', value: section.total_required },
    { label: 'submitted', value: section.submitted_count },
    { label: 'approved', value: section.approved_count },
    { label: 'rejected', value: section.rejected_count },
    { label: 'not started', value: section.not_started_count },
  ];
}

/**
 * Whether the page may tell the user there is no work.
 *
 * THE BUG THIS EXISTS TO PREVENT. The empty state used to render whenever `shown` was empty and
 * `unavailable` was null - which is ALSO the state after a failed request, because the catch sets
 * `error` and leaves `visits` at its initial []. So a 403, a 404, a 500, an expired token or a
 * proxy hiccup all displayed "No Minor Inspection work" next to a dismissible error alert. That is
 * an active falsehood: it says the shed has nothing to review when in fact nothing was learned.
 * It is also why a perfectly healthy backend looked like missing data for days.
 */
export function showsEmptyState(args: {
  loading: boolean;
  error: string | null;
  unavailable: string | null;
  shownCount: number;
}): boolean {
  return !args.loading && !args.error && !args.unavailable && args.shownCount === 0;
}

/** The single section a Supervisor works in, or null if the response carried none for this visit. */
export function supervisorSection(visit: MinorVisitReview): MinorSectionReview | null {
  return visit.sections.length > 0 ? visit.sections[0] : null;
}

/** Checksheets in the frozen equipment order the backend sent - never re-sorted alphabetically. */
export function orderedChecksheets(section: MinorSectionReview): MinorChecksheetItem[] {
  return [...section.checksheets].sort(
    (a, b) => a.display_order - b.display_order || a.equipment_name.localeCompare(b.equipment_name)
  );
}

export type SectionBadge = 'SIGNED' | 'READY' | 'PENDING' | 'UNAVAILABLE';

/** The one-word state shown on a collapsed section card. */
export function sectionBadge(section: MinorSectionReview): SectionBadge {
  if (section.signoff_status === 'SIGNED') return 'SIGNED';
  if (section.readiness === 'WORK_PACKAGE_UNAVAILABLE' || section.readiness === 'NOT_FROZEN') {
    return 'UNAVAILABLE';
  }
  if (section.readiness === 'READY') return 'READY';
  return 'PENDING';
}

/**
 * Whether the Sign button is offered.
 *
 * Every condition comes from the server: `can_sign` already encodes role, section ownership and
 * readiness. This function only refuses to show a button for something already signed, so a
 * stale response cannot render a second Sign action next to a SIGNED badge.
 */
export function canSign(section: MinorSectionReview): boolean {
  return section.can_sign && section.signoff_status !== 'SIGNED';
}

/** Whether a row may still be approved or rejected. A signed section's rows are immutable. */
export function canReview(item: MinorChecksheetItem): boolean {
  if (item.read_only) return false;
  if (item.locked_by_signoff) return false;
  return item.status === 'SUBMITTED' || item.status === 'UNDER_REVIEW';
}

export interface MinorReviewFilters {
  locoNumber: string;
  scheduleVariant: string;
  /** Admin only - '' means every section. */
  sectionId: string;
  /** '' = every state; otherwise a SectionBadge. */
  sectionState: string;
  technology: string;
}

export const EMPTY_MINOR_FILTERS: MinorReviewFilters = {
  locoNumber: '',
  scheduleVariant: '',
  sectionId: '',
  sectionState: '',
  technology: '',
};

export function hasActiveMinorFilters(filters: MinorReviewFilters): boolean {
  return (
    filters.locoNumber.trim() !== '' ||
    filters.scheduleVariant !== '' ||
    filters.sectionId !== '' ||
    filters.sectionState !== '' ||
    filters.technology !== ''
  );
}

/**
 * Filters applied to the CARD SET, not by flattening everything into one list.
 *
 * A section filter narrows which section cards a visit shows and drops a visit that then has
 * none - it never turns the page back into a flat table, and it never changes a visit's own
 * signed/total counts, which describe the whole visit regardless of what is being looked at.
 */
export function filterVisits(
  visits: MinorVisitReview[],
  filters: MinorReviewFilters
): MinorVisitReview[] {
  const loco = filters.locoNumber.trim().toLowerCase();

  const out: MinorVisitReview[] = [];
  for (const visit of visits) {
    if (loco && !visit.loco_number.toLowerCase().includes(loco)) continue;
    if (filters.scheduleVariant && (visit.schedule_variant ?? '') !== filters.scheduleVariant) continue;
    if (filters.technology && (visit.technology ?? '') !== filters.technology) continue;

    let sections = visit.sections;
    if (filters.sectionId) {
      sections = sections.filter((s) => String(s.section_id) === filters.sectionId);
    }
    if (filters.sectionState) {
      sections = sections.filter((s) => sectionBadge(s) === filters.sectionState);
    }
    if ((filters.sectionId || filters.sectionState) && sections.length === 0) continue;

    out.push(sections === visit.sections ? visit : { ...visit, sections });
  }
  return out;
}

/** The choices the filter dropdowns offer, built from what is actually present. */
export function minorFilterOptions(visits: MinorVisitReview[]): {
  scheduleVariants: string[];
  technologies: string[];
  sections: { value: string; label: string }[];
} {
  const variants = new Set<string>();
  const technologies = new Set<string>();
  const sections = new Map<string, string>();
  for (const visit of visits) {
    if (visit.schedule_variant) variants.add(visit.schedule_variant);
    if (visit.technology) technologies.add(visit.technology);
    for (const section of visit.sections) {
      sections.set(String(section.section_id), section.section_name);
    }
  }
  return {
    scheduleVariants: [...variants].sort(),
    technologies: [...technologies].sort(),
    sections: [...sections]
      .map(([value, label]) => ({ value, label }))
      .sort((a, b) => a.label.localeCompare(b.label)),
  };
}

/** "32 / 45 approved" for a locomotive card. */
export function approvalSummary(visit: MinorVisitReview): string {
  return `${visit.approved_count} / ${visit.total_required} approved`;
}

/** "4 / 9 sections signed" - shown for Admin, where the section level is meaningful. */
export function signedSummary(visit: MinorVisitReview): string {
  return `${visit.sections_signed} / ${visit.sections_total} sections signed`;
}

// ---------------------------------------------------------------------------------------------
// The pinned checksheet set, carried from PREPARE to COMPLETE.
// ---------------------------------------------------------------------------------------------
//
// The section signature is a cryptographic commitment to one combined PDF rendered from one exact
// set of checksheets. PREPARE returns that set; COMPLETE must echo it back, and the server refuses
// the signature unless it is still precisely the set that satisfies the section. Omitting it used
// to make the server SKIP that comparison, so the field is now required and non-empty on both
// sides (PrepareSectionSignatureResponse.checksheet_ids, CompleteSectionSignatureRequest.
// checksheet_ids).
//
// The shared emBridge dialog (DigitalSignatureDialogV2's SigningTarget) must keep the field
// OPTIONAL, because the per-checksheet flow that shares that dialog genuinely has no such set.
// That makes it `number[] | undefined` by the time it reaches this flow's `complete`, so this
// flow re-asserts its own invariant at both ends rather than papering over the gap with a `?? []`
// or a cast - either of which would hand the server an empty set and re-open the bypass this was
// closed to prevent.

export const PINNED_IDS_MISSING_MESSAGE =
  'The server did not say which checksheets this section document was prepared from, so it ' +
  'cannot be signed safely. Reload the page and try again.';

/**
 * The pinned set, or a throw. FAILS CLOSED: there is no fallback value, because every fallback
 * here is a wrong answer - an empty set is exactly what the server used to accept as "skip the
 * check", and a guessed set would be a signature over checksheets nobody verified.
 *
 * Called in `prepare` (before the token is used, so a bad response costs the Supervisor nothing)
 * and again in `complete` (where it also narrows the shared dialog's optional type).
 */
export function requirePinnedChecksheetIds(ids: number[] | null | undefined): number[] {
  if (!Array.isArray(ids) || ids.length === 0) {
    throw new Error(PINNED_IDS_MISSING_MESSAGE);
  }
  if (!ids.every((id) => Number.isInteger(id) && id > 0)) {
    throw new Error(PINNED_IDS_MISSING_MESSAGE);
  }
  return ids;
}
