import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  historyPageCount,
  EMPTY_MINOR_FILTERS,
  approvalSummary,
  canReview,
  canSign,
  filterVisits,
  hasActiveMinorFilters,
  minorFilterOptions,
  orderedChecksheets,
  PINNED_IDS_MISSING_MESSAGE,
  sectionCountBreakdown,
  sectionProgressLabel,
  showsEmptyState,
  visitProgressLabel,
  requirePinnedChecksheetIds,
  sectionBadge,
  sectionKey,
  showsSectionCards,
  signedSummary,
  supervisorSection,
  visitKey,
} from '../minorReview.js';
import type {
  MinorChecksheetItem,
  MinorSectionReview,
  MinorVisitReview,
} from '../minorReview.js';

/**
 * The Checksheets page's Minor Inspection card hierarchy.
 *
 * The two rules worth stating up front, because both are easy to get wrong in a way that only
 * shows up in production: a card's identity is the shed visit (the same locomotive has IA many
 * times), and a Supervisor never sees a section card because they only ever have one section.
 */

function checksheet(overrides: Partial<MinorChecksheetItem> = {}): MinorChecksheetItem {
  return {
    checksheet_id: 1,
    minor_inspection_equipment_id: 10,
    template_id: 100,
    equipment_name: 'HB Cubicle',
    display_order: 1,
    status: 'APPROVED',
    technician_name: 'Tech',
    submitted_at: null,
    approved_at: null,
    rejection_reason: null,
    locked_by_signoff: false,
    ...overrides,
  };
}

function section(overrides: Partial<MinorSectionReview> = {}): MinorSectionReview {
  return {
    section_id: 6,
    section_name: 'M6-HR',
    total_required: 2,
    approved_count: 2,
    submitted_count: 0,
    rejected_count: 0,
    not_started_count: 0,
    readiness: 'READY',
    reason_text: null,
    signoff_status: null,
    signed_at: null,
    signed_by_name: null,
    signoff_id: null,
    signed_document_available: false,
    can_sign: true,
    checksheets: [checksheet(), checksheet({ checksheet_id: 2, equipment_name: 'SB Cubicle', display_order: 2 })],
    ...overrides,
  };
}

function visit(overrides: Partial<MinorVisitReview> = {}): MinorVisitReview {
  return {
    shed_visit_id: 4242,
    loco_number: '30542',
    locomotive_type: 'WAP-7',
    schedule_variant: 'IA',
    technology: '3_PHASE',
    arrival_at: null,
    section_signoff_workflow: true,
    total_required: 2,
    approved_count: 2,
    sections_total: 1,
    sections_signed: 0,
    sections: [section()],
    ...overrides,
  };
}

// ============================================================ card identity ==

test('a visit card is keyed by shed visit id, never by locomotive and schedule', () => {
  const first = visit({ shed_visit_id: 1 });
  const second = visit({ shed_visit_id: 2 });
  // Same locomotive, same schedule - a real situation, since IA recurs over a loco's life.
  assert.equal(first.loco_number, second.loco_number);
  assert.equal(first.schedule_variant, second.schedule_variant);
  assert.notEqual(visitKey(first), visitKey(second));
});

test('a section card is keyed inside its visit', () => {
  const a = visit({ shed_visit_id: 1 });
  const b = visit({ shed_visit_id: 2 });
  const s = section({ section_id: 6 });
  assert.notEqual(sectionKey(a, s), sectionKey(b, s));
});

// ==================================================== who sees section cards ==

test('a Supervisor never gets a section card - they already are in one section', () => {
  assert.equal(showsSectionCards('Supervisor', [section()]), false);
});

test('an Admin gets section cards', () => {
  assert.equal(showsSectionCards('Admin', [section(), section({ section_id: 1, section_name: 'M1-HR' })]), true);
});

test('an Admin with nothing to show gets no section level', () => {
  assert.equal(showsSectionCards('Admin', []), false);
});

test("a Supervisor's own section is the one the server sent", () => {
  const v = visit({ sections: [section({ section_id: 6, section_name: 'M6-HR' })] });
  assert.equal(supervisorSection(v)?.section_name, 'M6-HR');
  assert.equal(supervisorSection(visit({ sections: [] })), null);
});

// =============================================================== section state ==

test('a signed section reads SIGNED whatever its readiness says', () => {
  assert.equal(sectionBadge(section({ signoff_status: 'SIGNED', readiness: 'ALREADY_SIGNED' })), 'SIGNED');
});

test('a ready section reads READY', () => {
  assert.equal(sectionBadge(section({ readiness: 'READY' })), 'READY');
});

test('an outstanding section reads PENDING', () => {
  assert.equal(sectionBadge(section({ readiness: 'NOT_ALL_APPROVED' })), 'PENDING');
  assert.equal(sectionBadge(section({ readiness: 'MISSING_CHECKSHEETS' })), 'PENDING');
});

test('a section whose work package could not be resolved is not shown as merely pending', () => {
  assert.equal(sectionBadge(section({ readiness: 'WORK_PACKAGE_UNAVAILABLE' })), 'UNAVAILABLE');
  assert.equal(sectionBadge(section({ readiness: 'NOT_FROZEN' })), 'UNAVAILABLE');
});

// ================================================================= sign button ==

test('Sign appears only when the server says this user may sign this section', () => {
  assert.equal(canSign(section({ can_sign: true })), true);
  assert.equal(canSign(section({ can_sign: false })), false);
});

test('Sign never appears next to an already-signed section', () => {
  assert.equal(canSign(section({ can_sign: true, signoff_status: 'SIGNED' })), false);
});

// ============================================================ approve / reject ==

test('a submitted checksheet may be reviewed', () => {
  assert.equal(canReview(checksheet({ status: 'SUBMITTED' })), true);
  assert.equal(canReview(checksheet({ status: 'UNDER_REVIEW' })), true);
});

test('an approved or rejected checksheet is not awaiting review', () => {
  assert.equal(canReview(checksheet({ status: 'APPROVED' })), false);
  assert.equal(canReview(checksheet({ status: 'REJECTED' })), false);
  assert.equal(canReview(checksheet({ status: null })), false);
});

test('a checksheet pinned to a signed section can never be reviewed again', () => {
  assert.equal(canReview(checksheet({ status: 'SUBMITTED', locked_by_signoff: true })), false);
});

// ==================================================================== ordering ==

test('checksheets keep the frozen equipment order, not alphabetical order', () => {
  const s = section({
    checksheets: [
      checksheet({ equipment_name: 'Zebra Panel', display_order: 1 }),
      checksheet({ equipment_name: 'Alpha Panel', display_order: 2 }),
    ],
  });
  assert.deepEqual(orderedChecksheets(s).map((c) => c.equipment_name), ['Zebra Panel', 'Alpha Panel']);
});

// ===================================================================== filters ==

test('no filters is not an active filter state', () => {
  assert.equal(hasActiveMinorFilters(EMPTY_MINOR_FILTERS), false);
  assert.equal(hasActiveMinorFilters({ ...EMPTY_MINOR_FILTERS, locoNumber: '305' }), true);
});

test('filtering by locomotive keeps matching visits', () => {
  const visits = [visit({ shed_visit_id: 1, loco_number: '30542' }), visit({ shed_visit_id: 2, loco_number: '31001' })];
  const out = filterVisits(visits, { ...EMPTY_MINOR_FILTERS, locoNumber: '305' });
  assert.deepEqual(out.map((v) => v.shed_visit_id), [1]);
});

test('filtering by schedule and technology narrows the card set', () => {
  const visits = [
    visit({ shed_visit_id: 1, schedule_variant: 'IA', technology: '3_PHASE' }),
    visit({ shed_visit_id: 2, schedule_variant: 'IB', technology: '3_PHASE' }),
    visit({ shed_visit_id: 3, schedule_variant: 'IA', technology: 'CONVENTIONAL' }),
  ];
  assert.deepEqual(
    filterVisits(visits, { ...EMPTY_MINOR_FILTERS, scheduleVariant: 'IA' }).map((v) => v.shed_visit_id),
    [1, 3]
  );
  assert.deepEqual(
    filterVisits(visits, { ...EMPTY_MINOR_FILTERS, technology: 'CONVENTIONAL' }).map((v) => v.shed_visit_id),
    [3]
  );
});

test('a section filter narrows the sections shown and drops a visit with none left', () => {
  const visits = [
    visit({
      shed_visit_id: 1,
      sections: [section({ section_id: 6, section_name: 'M6-HR' }), section({ section_id: 1, section_name: 'M1-HR' })],
    }),
    visit({ shed_visit_id: 2, sections: [section({ section_id: 1, section_name: 'M1-HR' })] }),
  ];
  const out = filterVisits(visits, { ...EMPTY_MINOR_FILTERS, sectionId: '6' });
  assert.deepEqual(out.map((v) => v.shed_visit_id), [1]);
  assert.deepEqual(out[0].sections.map((s) => s.section_id), [6]);
});

test('a section filter never rewrites the visit-wide signed counts', () => {
  const visits = [
    visit({
      shed_visit_id: 1,
      sections_total: 9,
      sections_signed: 4,
      sections: [section({ section_id: 6 }), section({ section_id: 1 })],
    }),
  ];
  const out = filterVisits(visits, { ...EMPTY_MINOR_FILTERS, sectionId: '6' });
  assert.equal(out[0].sections_total, 9);
  assert.equal(out[0].sections_signed, 4);
});

test('filtering by section state finds signed sections', () => {
  const visits = [
    visit({
      shed_visit_id: 1,
      sections: [section({ section_id: 6, signoff_status: 'SIGNED' }), section({ section_id: 1, readiness: 'NOT_ALL_APPROVED' })],
    }),
  ];
  const out = filterVisits(visits, { ...EMPTY_MINOR_FILTERS, sectionState: 'SIGNED' });
  assert.deepEqual(out[0].sections.map((s) => s.section_id), [6]);
});

test('filter options come from the visits actually present', () => {
  const options = minorFilterOptions([
    visit({ shed_visit_id: 1, schedule_variant: 'IA', technology: '3_PHASE', sections: [section({ section_id: 6, section_name: 'M6-HR' })] }),
    visit({ shed_visit_id: 2, schedule_variant: 'IC', technology: 'CONVENTIONAL', sections: [section({ section_id: 1, section_name: 'M1-HR' })] }),
  ]);
  assert.deepEqual(options.scheduleVariants, ['IA', 'IC']);
  assert.deepEqual(options.technologies, ['3_PHASE', 'CONVENTIONAL'].sort());
  assert.deepEqual(options.sections.map((s) => s.label), ['M1-HR', 'M6-HR']);
});

// ==================================================================== summaries ==

test('a locomotive card summarises approvals and signed sections', () => {
  const v = visit({ approved_count: 32, total_required: 45, sections_signed: 4, sections_total: 9 });
  assert.equal(approvalSummary(v), '32 / 45 approved');
  assert.equal(signedSummary(v), '4 / 9 sections signed');
});


// This project pins no @types/node, so the ambient `Assert` type here carries only the equality
// assertions - `assert.throws`/`assert.rejects` are not typed. These two do the same job with
// what is available, and failing to throw is itself a failure rather than a silent pass.
function expectThrows(fn: () => unknown, message?: string): void {
  let threw = false;
  try {
    fn();
  } catch (err) {
    threw = true;
    if (message !== undefined) {
      assert.equal((err as Error).message, message);
    }
  }
  assert.equal(threw, true, 'expected the call to throw, but it returned normally');
}

async function expectRejects(promise: Promise<unknown>, message?: string): Promise<void> {
  let threw = false;
  try {
    await promise;
  } catch (err) {
    threw = true;
    if (message !== undefined) {
      assert.equal((err as Error).message, message);
    }
  }
  assert.equal(threw, true, 'expected the promise to reject, but it resolved');
}

// =============================================================================================
// The pinned checksheet set, PREPARE -> COMPLETE.
//
// The production build broke here: CompleteSectionSignatureRequest.checksheet_ids became required
// and non-empty (so that omitting it can no longer make the server skip the prepare/complete
// identity check), while the SHARED emBridge dialog types the field optional - it is shared with
// the per-checksheet flow, which has no such set. The fix re-asserts the invariant at both ends
// instead of defaulting it, and these tests pin that.
// =============================================================================================

test('a real prepare response yields its ids unchanged', () => {
  assert.deepEqual(requirePinnedChecksheetIds([2003, 2004, 2005]), [2003, 2004, 2005]);
});

test('the returned array is the same array, not a copy or a reordering', () => {
  // COMPLETE must echo back exactly what PREPARE rendered the document from - the server compares
  // the lists positionally (frozen equipment order), so a reordering would be refused.
  const ids = [7, 3, 11];
  assert.equal(requirePinnedChecksheetIds(ids), ids);
  assert.deepEqual(requirePinnedChecksheetIds(ids), [7, 3, 11]);
});

test('an empty set throws - it must never be sent', () => {
  expectThrows(() => requirePinnedChecksheetIds([]), PINNED_IDS_MISSING_MESSAGE);
});

test('a missing set throws rather than falling back to []', () => {
  expectThrows(() => requirePinnedChecksheetIds(undefined), PINNED_IDS_MISSING_MESSAGE);
  expectThrows(() => requirePinnedChecksheetIds(null), PINNED_IDS_MISSING_MESSAGE);
});

test('a malformed set throws - ids must be positive integers', () => {
  for (const bad of [[0], [-1], [1.5], [NaN], ['3' as unknown as number], [null as unknown as number]]) {
    expectThrows(() => requirePinnedChecksheetIds(bad), PINNED_IDS_MISSING_MESSAGE);
  }
});

test('a non-array throws instead of being treated as a set', () => {
  expectThrows(() => requirePinnedChecksheetIds(3 as unknown as number[]));
  expectThrows(() => requirePinnedChecksheetIds({ 0: 3 } as unknown as number[]));
});

// ---------------------------------------------------------------------------------------------
// The carry-through, modelled as the shared dialog actually performs it: prepare -> validate ->
// sign -> complete, where the dialog spreads the ids only if prepare returned them. The point of
// these is the SPY: a bad prepare response must stop the flow BEFORE the token is used and before
// COMPLETE is called.
// ---------------------------------------------------------------------------------------------

interface PreparedShape {
  prepared_pdf_base64: string;
  document_digest_base64: string;
  reserved_region_start: number;
  reserved_region_end: number;
  checksheet_ids?: number[];
}

/** Mirrors DigitalSignatureDialogV2's sequence closely enough to prove the ordering. */
async function runSigningSequence(
  serverPrepare: () => PreparedShape,
  spies: { signed: number[]; completedWith: (number[] | undefined)[] },
) {
  // The section target's own prepare wrapper: validates before anything else happens.
  const prepared = serverPrepare();
  const validated = {
    ...prepared,
    checksheet_ids: requirePinnedChecksheetIds(prepared.checksheet_ids),
  };

  // Only now is the USB token touched.
  spies.signed.push(1);

  // The dialog builds the complete payload, spreading the ids through only if prepare returned
  // them, then the target re-asserts the invariant on the way out.
  const payload: { signed_cms_base64: string; checksheet_ids?: number[] } = {
    signed_cms_base64: 'CC==',
    ...(validated.checksheet_ids ? { checksheet_ids: validated.checksheet_ids } : {}),
  };
  spies.completedWith.push(requirePinnedChecksheetIds(payload.checksheet_ids));
}

test('COMPLETE receives exactly the ids PREPARE returned', async () => {
  const spies = { signed: [] as number[], completedWith: [] as (number[] | undefined)[] };
  await runSigningSequence(
    () => ({
      prepared_pdf_base64: 'AA==',
      document_digest_base64: 'BB==',
      reserved_region_start: 10,
      reserved_region_end: 20,
      checksheet_ids: [2003, 2004],
    }),
    spies,
  );
  assert.equal(spies.signed.length, 1);
  assert.deepEqual(spies.completedWith, [[2003, 2004]]);
});

test('a prepare response with NO ids stops before signing and never calls COMPLETE', async () => {
  const spies = { signed: [] as number[], completedWith: [] as (number[] | undefined)[] };
  await expectRejects(
    runSigningSequence(
      () => ({
        prepared_pdf_base64: 'AA==',
        document_digest_base64: 'BB==',
        reserved_region_start: 10,
        reserved_region_end: 20,
      }),
      spies,
    ),
    PINNED_IDS_MISSING_MESSAGE,
  );
  // Both matter: the Supervisor's token was never used, and no signature was submitted.
  assert.deepEqual(spies.signed, []);
  assert.deepEqual(spies.completedWith, []);
});

test('a prepare response with an EMPTY id list stops before signing and never calls COMPLETE', async () => {
  const spies = { signed: [] as number[], completedWith: [] as (number[] | undefined)[] };
  await expectRejects(
    runSigningSequence(
      () => ({
        prepared_pdf_base64: 'AA==',
        document_digest_base64: 'BB==',
        reserved_region_start: 10,
        reserved_region_end: 20,
        checksheet_ids: [],
      }),
      spies,
    ),
    PINNED_IDS_MISSING_MESSAGE,
  );
  assert.deepEqual(spies.signed, []);
  assert.deepEqual(spies.completedWith, []);
});

// =============================================================================================
// THE EMPTY-STATE CLAIM.
//
// This is the defect that made a healthy backend look like missing data. The page rendered
// "No Minor Inspection work" whenever `shown` was empty and `unavailable` was null - which is
// ALSO the state after a failed request, because the catch sets `error` and leaves `visits` at
// its initial []. So a 403, a 404, a 500, an expired token or a proxy hiccup all displayed as
// "there is nothing to review", beside an error alert the user can dismiss.
// =============================================================================================

test('says "no work" only when the request succeeded and returned nothing', () => {
  assert.equal(
    showsEmptyState({ loading: false, error: null, unavailable: null, shownCount: 0 }),
    true
  );
});

test('NEVER says "no work" when the request failed', () => {
  // The whole point. An error means what is outstanding is UNKNOWN, not that it is nothing.
  assert.equal(
    showsEmptyState({ loading: false, error: 'Request failed with status code 500', unavailable: null, shownCount: 0 }),
    false
  );
  assert.equal(
    showsEmptyState({ loading: false, error: 'Network Error', unavailable: null, shownCount: 0 }),
    false
  );
  assert.equal(
    showsEmptyState({ loading: false, error: 'Request failed with status code 403', unavailable: null, shownCount: 0 }),
    false
  );
});

test('does not say "no work" while still loading', () => {
  assert.equal(
    showsEmptyState({ loading: true, error: null, unavailable: null, shownCount: 0 }),
    false
  );
});

test('does not say "no work" when the Dashboard was unreachable', () => {
  // Unchanged behaviour, re-pinned: "could not determine the work" has its own notice.
  assert.equal(
    showsEmptyState({ loading: false, error: null, unavailable: 'Operations Dashboard could not be reached', shownCount: 0 }),
    false
  );
});

test('does not say "no work" when there is work', () => {
  assert.equal(
    showsEmptyState({ loading: false, error: null, unavailable: null, shownCount: 2 }),
    false
  );
});

test('an error AND an unavailable reason together still suppress the claim', () => {
  assert.equal(
    showsEmptyState({ loading: false, error: 'boom', unavailable: 'down', shownCount: 0 }),
    false
  );
});

// =============================================================================================
// THE SECTION LEVEL. A Supervisor used to skip it entirely, which also removed the section's
// name and its required/submitted/approved/not-started breakdown - exactly what is needed to
// judge how close a section is to being signable.
// =============================================================================================

function sectionFixture(over: Partial<MinorSectionReview> = {}): MinorSectionReview {
  return {
    section_id: 8,
    section_name: 'M2-HR',
    total_required: 19,
    approved_count: 0,
    submitted_count: 14,
    rejected_count: 0,
    not_started_count: 5,
    readiness: 'NOT_ALL_APPROVED',
    reason_text: null,
    signoff_status: null,
    signed_at: null,
    signed_by_name: null,
    signoff_id: null,
    signed_document_available: false,
    can_sign: false,
    checksheets: [],
    ...over,
  };
}

test('the section progress line reads as the brief specifies', () => {
  // "14 submitted / 19 required" - visit 60's real shape.
  assert.equal(sectionProgressLabel(sectionFixture()), '14 submitted / 19 required');
  assert.equal(
    sectionProgressLabel(sectionFixture({ submitted_count: 18, not_started_count: 1 })),
    '18 submitted / 19 required'
  );
});

test('the section breakdown carries every count the API sent, in a fixed order', () => {
  assert.deepEqual(sectionCountBreakdown(sectionFixture()), [
    { label: 'required', value: 19 },
    { label: 'submitted', value: 14 },
    { label: 'approved', value: 0 },
    { label: 'rejected', value: 0 },
    { label: 'not started', value: 5 },
  ]);
});

test('the breakdown reports the API counts verbatim, never a re-tally', () => {
  // The backend owns what "required" means (the frozen package). A second tally here could
  // disagree with the locomotive header sitting directly above it.
  const section = sectionFixture({ total_required: 19, submitted_count: 14, checksheets: [] });
  const required = sectionCountBreakdown(section).find((e) => e.label === 'required')!;
  assert.equal(required.value, 19);
  assert.equal(section.checksheets.length, 0);
});

test('a visit progress line sums only the sections the user can see', () => {
  const visit = {
    shed_visit_id: 60,
    loco_number: '43570',
    locomotive_type: 'WAG-9',
    schedule_variant: 'IC',
    technology: '3_PHASE',
    arrival_at: null,
    section_signoff_workflow: true,
    total_required: 19,
    approved_count: 0,
    sections_total: 9,
    sections_signed: 0,
    sections: [sectionFixture()],
  } as MinorVisitReview;
  assert.equal(visitProgressLabel(visit), '14 submitted / 19 required');
});

test('a visit with no visible section does not divide by anything', () => {
  const visit = { sections: [] } as unknown as MinorVisitReview;
  assert.equal(visitProgressLabel(visit), '0 submitted / 0 required');
});


test('shed-out history rows are never reviewable, whatever their status', () => {
  assert.equal(canReview(checksheet({ status: 'SUBMITTED', read_only: true })), false);
  assert.equal(canReview(checksheet({ status: 'UNDER_REVIEW', read_only: true })), false);
  assert.equal(canReview(checksheet({ status: 'SUBMITTED', read_only: false })), true);
});

test('history page count is bounded and never zero', () => {
  assert.equal(historyPageCount(0, 10), 1);
  assert.equal(historyPageCount(null, 10), 1);
  assert.equal(historyPageCount(21, 10), 3);
});
