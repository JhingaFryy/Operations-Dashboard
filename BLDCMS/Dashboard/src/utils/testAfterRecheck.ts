/**
 * Post-maintenance recheck of PROVISIONAL / stale Test After readings, and the revalidation of submitted
 * readings invalidated by a later maintenance change (BL-DCMS migration 091, gate B3).
 *
 * ONE checksheet-level confirmation: every recorded reading is listed with its value; the SHIFT Supervisor
 * edits only the readings that changed (only where correction is permitted - an open DRAFT/REJECTED form;
 * a submitted form is never edited here) and confirms once that ALL readings were reviewed on the
 * locomotive after the maintenance. Each reading's decision is derived - unchanged = CONFIRMED, edited =
 * UPDATED - and the request still lists every displayed reading, so the server's "every reading reviewed"
 * rule is met by the confirmation, not by a click per row. The server re-checks everything, including that
 * the page is not stale (`review_token`).
 *
 * Pure logic, unit-tested with `node --test` like the other Dashboard utilities.
 */

export type RecheckDecision = 'CONFIRMED' | 'UPDATED';

export interface RecheckRow {
  fieldId: number;
  label: string;
  unit?: string | null;
  required: boolean;
  /** The reading as recorded (read-only; the original is kept in the server's audit history). */
  original: string;
  /** The reading being confirmed now; starts equal to the recorded one. */
  value: string;
}

export interface RecheckSourceValue {
  field_id: number;
  field_label: string;
  required?: boolean;
  unit?: string | null;
  field_value?: string | null;
}

export interface RecheckPayload {
  fields: { field_id: number; value: string; decision: RecheckDecision }[];
  all_readings_reviewed: true;
  review_token: string;
  remarks?: string;
}

/** One row per recorded reading, in the checksheet's own order. Blank readings were never recorded and
 *  are left out (there is nothing to confirm). */
export function buildRecheckRows(values: RecheckSourceValue[]): RecheckRow[] {
  return values
    .filter((v) => (v.field_value ?? '').trim() !== '')
    .map((v) => ({
      fieldId: v.field_id,
      label: v.field_label,
      unit: v.unit ?? null,
      required: Boolean(v.required),
      original: (v.field_value ?? '').trim(),
      value: (v.field_value ?? '').trim(),
    }));
}

export function editRowValue(row: RecheckRow, value: string): RecheckRow {
  return { ...row, value };
}

export function resetRow(row: RecheckRow): RecheckRow {
  return { ...row, value: row.original };
}

export function rowDecision(row: RecheckRow): RecheckDecision {
  return row.value.trim() === row.original ? 'CONFIRMED' : 'UPDATED';
}

/** `allowEdits` is false for a submitted form: its readings can only be confirmed (correction is by rejection). */
export function rowProblem(row: RecheckRow, allowEdits: boolean): string | null {
  const value = row.value.trim();
  if (!allowEdits && value !== row.original) {
    return 'A submitted reading cannot be changed here. Reject the checksheet to correct it.';
  }
  if (row.required && value === '') return 'A value is required.';
  return null;
}

export function reviewSummary(rows: RecheckRow[]): { total: number; unchanged: number; modified: number } {
  const modified = rows.filter((r) => rowDecision(r) === 'UPDATED').length;
  return { total: rows.length, unchanged: rows.length - modified, modified };
}

export function reviewReady(
  rows: RecheckRow[],
  opts: { allowEdits: boolean; attested: boolean; reviewToken?: string | null },
): boolean {
  return Boolean(
    rows.length > 0 && opts.attested && opts.reviewToken && rows.every((r) => rowProblem(r, opts.allowEdits) === null),
  );
}

/** The complete request: every displayed reading, with its derived decision, plus the single confirmation. */
export function buildReviewPayload(
  rows: RecheckRow[],
  opts: { allowEdits: boolean; attested: boolean; reviewToken?: string | null; remarks?: string },
): RecheckPayload {
  if (!reviewReady(rows, opts)) {
    throw new Error('Review every reading and confirm before finalizing.');
  }
  const payload: RecheckPayload = {
    fields: rows.map((r) => ({ field_id: r.fieldId, value: r.value.trim(), decision: rowDecision(r) })),
    all_readings_reviewed: true,
    review_token: opts.reviewToken as string,
  };
  if (opts.remarks?.trim()) payload.remarks = opts.remarks.trim();
  return payload;
}

/** The server refused the confirmation because the page is stale (maintenance or readings changed). */
export function isStaleReview(error: unknown): boolean {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return Boolean(detail && typeof detail === 'object' && (detail as { code?: unknown }).code === 'TEST_AFTER_REVIEW_STALE');
}

/** Whether to offer the Recheck action on a checksheet row: SHIFT Supervisors only (server capability). Presentation only. */
export function shouldOfferRecheck(
  item: { workflow_stage_type?: string | null; status?: string | null; ta_recheck_required?: boolean | null },
  canRecheck: boolean,
): boolean {
  return Boolean(
    canRecheck && item.workflow_stage_type === 'TEST_AFTER' && item.ta_recheck_required &&
      (item.status === 'DRAFT' || item.status === 'REJECTED'),
  );
}

const SUBMITTED_STATES = ['SUBMITTED', 'UNDER_REVIEW', 'APPROVED'];

/** Workflow v2 (migration 099): a submitted Test After is final - there is never anything to revalidate. */
export const V2_EVIDENCE_BASIS = 'v2';

/** Whether to offer Revalidate on a submitted Test After row: SHIFT Supervisors only, and only for a form
 *  submitted under the maintenance-state check (it carries an evidence stamp). Whether the evidence is
 *  actually stale is decided by the server when the dialog loads. Presentation only. */
export function shouldOfferRevalidate(
  item: { workflow_stage_type?: string | null; status?: string | null; ta_evidence_basis?: string | null },
  canRecheck: boolean,
): boolean {
  return Boolean(
    canRecheck && item.workflow_stage_type === 'TEST_AFTER' && item.ta_evidence_basis &&
      item.ta_evidence_basis !== V2_EVIDENCE_BASIS &&
      SUBMITTED_STATES.includes(item.status ?? ''),
  );
}

export type RevalidationState = 'INVALIDATED' | 'CURRENT' | 'UNKNOWN';

export function revalidationState(evidenceInvalidated: boolean | null | undefined): RevalidationState {
  if (evidenceInvalidated === true) return 'INVALIDATED';
  if (evidenceInvalidated === false) return 'CURRENT';
  return 'UNKNOWN';
}
