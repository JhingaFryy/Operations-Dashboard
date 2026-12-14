import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import {
  buildRecheckRows,
  buildReviewPayload,
  editRowValue,
  isStaleReview,
  resetRow,
  reviewReady,
  reviewSummary,
  revalidationState,
  rowDecision,
  rowProblem,
  shouldOfferRecheck,
  shouldOfferRevalidate,
} from '../testAfterRecheck.js';

const values = [
  { field_id: 1, field_label: 'Insulation', required: true, field_value: '500' },
  { field_id: 2, field_label: 'Brake pressure', required: true, field_value: '5.0' },
  { field_id: 3, field_label: 'Remark', required: false, field_value: '' },
];
const TOKEN = 'tok-from-the-page';
const open = { allowEdits: true, attested: true, reviewToken: TOKEN };

describe('one checksheet-level confirmation', () => {
  it('lists every recorded reading with its value, blank ones left out, nothing to click per row', () => {
    const rows = buildRecheckRows(values);
    assert.deepEqual(rows.map((r) => [r.fieldId, r.original, r.value, rowDecision(r)]),
      [[1, '500', '500', 'CONFIRMED'], [2, '5.0', '5.0', 'CONFIRMED']]);
    assert.deepEqual(reviewSummary(rows), { total: 2, unchanged: 2, modified: 0 });
  });

  it('confirm all without modifications: every reading CONFIRMED, one attestation, the page token', () => {
    const payload = buildReviewPayload(buildRecheckRows(values), { ...open, remarks: '  re-checked  ' });
    assert.deepEqual(payload, {
      fields: [
        { field_id: 1, value: '500', decision: 'CONFIRMED' },
        { field_id: 2, value: '5.0', decision: 'CONFIRMED' },
      ],
      all_readings_reviewed: true,
      review_token: TOKEN,
      remarks: 're-checked',
    });
  });

  it('confirm all with selected changed readings: only edited ones are UPDATED, the rest CONFIRMED', () => {
    const rows = buildRecheckRows(values).map((r) => (r.fieldId === 2 ? editRowValue(r, '5.4') : r));
    assert.deepEqual(reviewSummary(rows), { total: 2, unchanged: 1, modified: 1 });
    assert.deepEqual(buildReviewPayload(rows, open).fields, [
      { field_id: 1, value: '500', decision: 'CONFIRMED' },
      { field_id: 2, value: '5.4', decision: 'UPDATED' },
    ]);
    assert.equal(rowDecision(resetRow(rows[1])), 'CONFIRMED');            // restoring the value undoes the edit
  });

  it('needs the explicit confirmation and the page token - never a blind or stale confirmation', () => {
    const rows = buildRecheckRows(values);
    assert.equal(reviewReady(rows, { ...open, attested: false }), false);
    assert.equal(reviewReady(rows, { ...open, reviewToken: null }), false);
    assert.equal(reviewReady([], open), false);
    assert.equal(reviewReady(rows, open), true);
    let refused = false;
    try {
      buildReviewPayload(rows, { ...open, attested: false });
    } catch {
      refused = true;
    }
    assert.equal(refused, true);
  });

  it('a required reading cannot be blanked', () => {
    const rows = buildRecheckRows(values).map((r) => (r.fieldId === 1 ? editRowValue(r, '  ') : r));
    assert.equal(rowProblem(rows[0], true), 'A value is required.');
    assert.equal(reviewReady(rows, open), false);
  });

  it('a submitted form is confirm-only: an edited reading blocks finalizing (correction is by rejection)', () => {
    const rows = buildRecheckRows(values).map((r) => (r.fieldId === 2 ? editRowValue(r, '5.4') : r));
    const submitted = { ...open, allowEdits: false };
    assert.match(rowProblem(rows[1], false) ?? '', /cannot be changed here/);
    assert.equal(reviewReady(rows, submitted), false);
    assert.equal(reviewReady(rows.map(resetRow), submitted), true);
  });

  it('a large conventional checksheet is one payload, counts included', () => {
    const many = Array.from({ length: 120 }, (_, i) => ({ field_id: i + 1, field_label: `CP ${i + 1}`, required: true, field_value: String(i + 1) }));
    const rows = buildRecheckRows(many).map((r) => ([10, 60, 120].includes(r.fieldId) ? editRowValue(r, `${r.original}.5`) : r));
    assert.deepEqual(reviewSummary(rows), { total: 120, unchanged: 117, modified: 3 });
    const payload = buildReviewPayload(rows, open);
    assert.equal(payload.fields.length, 120);
    assert.equal(payload.fields.filter((f) => f.decision === 'UPDATED').length, 3);
  });

  it('recognises the server refusing a stale page', () => {
    assert.equal(isStaleReview({ response: { data: { detail: { code: 'TEST_AFTER_REVIEW_STALE' } } } }), true);
    assert.equal(isStaleReview({ response: { data: { detail: { code: 'MAINTENANCE_NOT_COMPLETE' } } } }), false);
    assert.equal(isStaleReview({ response: { data: { detail: 'x' } } }), false);
    assert.equal(isStaleReview(new Error('network')), false);
  });

  it('offers the action only for an editable Test After that needs a recheck, to a SHIFT Supervisor', () => {
    const item = { workflow_stage_type: 'TEST_AFTER', status: 'DRAFT', ta_recheck_required: true };
    assert.equal(shouldOfferRecheck(item, true), true);
    assert.equal(shouldOfferRecheck(item, false), false);
    assert.equal(shouldOfferRecheck({ ...item, status: 'SUBMITTED' }, true), false);
    assert.equal(shouldOfferRecheck({ ...item, ta_recheck_required: false }, true), false);
    assert.equal(shouldOfferRecheck({ ...item, workflow_stage_type: 'TEST_BEFORE' }, true), false);
  });
});

// ---- gate B3: revalidation ----

it('revalidate is offered to SHIFT Supervisors on stamped submitted Test After only', () => {
  const ta = { workflow_stage_type: 'TEST_AFTER', ta_evidence_basis: 'm1:abc' };
  for (const status of ['SUBMITTED', 'UNDER_REVIEW', 'APPROVED']) assert.equal(shouldOfferRevalidate({ ...ta, status }, true), true);
  assert.equal(shouldOfferRevalidate({ ...ta, status: 'APPROVED' }, false), false);
  assert.equal(shouldOfferRevalidate({ ...ta, status: 'DRAFT' }, true), false);
  assert.equal(shouldOfferRevalidate({ workflow_stage_type: 'TEST_AFTER', status: 'APPROVED', ta_evidence_basis: null }, true), false);
  assert.equal(shouldOfferRevalidate({ workflow_stage_type: 'TEST_BEFORE', status: 'APPROVED', ta_evidence_basis: 'm1:abc' }, true), false);
});

it('revalidation state maps the advisory flag', () => {
  assert.equal(revalidationState(true), 'INVALIDATED');
  assert.equal(revalidationState(false), 'CURRENT');
  assert.equal(revalidationState(null), 'UNKNOWN');
  assert.equal(revalidationState(undefined), 'UNKNOWN');
});


it('workflow v2 Test After (basis "v2") is never offered Revalidate; v1 unchanged', () => {
  const ta = { workflow_stage_type: 'TEST_AFTER', status: 'SUBMITTED' };
  assert.equal(shouldOfferRevalidate({ ...ta, ta_evidence_basis: 'v2' }, true), false);
  assert.equal(shouldOfferRevalidate({ ...ta, ta_evidence_basis: 'provisional' }, true), true);
  assert.equal(shouldOfferRevalidate({ ...ta, ta_evidence_basis: 'd1:abc' }, true), true);
});
