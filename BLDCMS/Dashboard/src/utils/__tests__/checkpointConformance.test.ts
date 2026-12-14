import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  FAIL_STATUS,
  PASS_STATUS,
  countNonConforming,
  evaluateConformance,
  isNonConforming,
  nonConformanceLabel
} from '../checkpointConformance.js';

// ===============================================================================================
// PDF PARITY.
//
// The decision is the BACKEND's: validation_service.validate_checksheet_values is the single
// evaluator, and pdf_service renders exactly its FAIL results in red. The API has carried that
// verdict per value as `validation_status` since Module 29.9. These tests pin that the review
// screen reads the verdict and nothing else - no range, standard or enum comparison happens in
// React, so there is no second parser that could disagree with the signed document.
//
// Each case below names the backend rule that produces the status it feeds in.
// ===============================================================================================

test('a value the evaluator marked FAIL is non-conforming', () => {
  assert.equal(isNonConforming({ validation_status: FAIL_STATUS, field_value: '4.2' }), true);
  assert.equal(evaluateConformance({ validation_status: FAIL_STATUS, field_value: '4.2' }).state, 'NON_CONFORMING');
});

test('a value the evaluator marked PASS is not', () => {
  assert.equal(isNonConforming({ validation_status: PASS_STATUS, field_value: '2.0' }), false);
  assert.equal(evaluateConformance({ validation_status: PASS_STATUS, field_value: '2.0' }).state, 'OK');
});

test('numeric UPPER-bound violation (_validate_numeric_range max_value)', () => {
  // The backend sends FAIL "4.2 is above the maximum 3.5"; the screen only reads the status.
  assert.equal(isNonConforming({ validation_status: 'FAIL', field_value: '4.2' }), true);
});

test('numeric LOWER-bound violation (_validate_numeric_range min_value)', () => {
  assert.equal(isNonConforming({ validation_status: 'FAIL', field_value: '0.4' }), true);
});

test('a valid numeric value inside the range is left alone', () => {
  assert.equal(isNonConforming({ validation_status: 'PASS', field_value: '2.5' }), false);
});

test('a select/enum answer in the template negative_values list (_validate_negative_values)', () => {
  // e.g. "Not in Green Zone", "Crack Found", "Wave form Not OK", or "false" for a boolean.
  assert.equal(isNonConforming({ validation_status: 'FAIL', field_value: 'Not in Green Zone' }), true);
  assert.equal(isNonConforming({ validation_status: 'PASS', field_value: 'In Green Zone' }), false);
});

test('a cross-field group failure (_validate_percentage_difference) flags each reading', () => {
  // The engine marks EVERY reading in the group FAIL; the screen reddens each of them, matching
  // the PDF, rather than trying to pick a culprit.
  const readings = [
    { validation_status: 'FAIL', field_value: '1.0' },
    { validation_status: 'FAIL', field_value: '1.4' },
    { validation_status: 'FAIL', field_value: '1.1' }
  ];
  assert.equal(countNonConforming(readings), 3);
});

test('a field the engine has NO opinion on creates no false red', () => {
  // No min/max and no negative_values: validate_checksheet_values returns PASS, and a response
  // from a build predating the field sends nothing at all. Neither may render red.
  assert.equal(isNonConforming({ field_value: 'Checked', standard_value: null } as never), false);
  assert.equal(isNonConforming({ validation_status: null, field_value: 'Checked' }), false);
  assert.equal(isNonConforming({ validation_status: undefined, field_value: 'Checked' }), false);
  assert.equal(isNonConforming({ validation_status: '', field_value: 'Checked' }), false);
});

test('a missing standard_value does not make a value red', () => {
  // Standard/Authority are display metadata. The evaluator reads min/max and negative_values, not
  // the printed standard text, so an absent standard can never imply non-conformance.
  assert.equal(
    isNonConforming({ validation_status: 'PASS', field_value: '7', standard_value: null } as never),
    false
  );
});

test('an EMPTY observation follows the PDF rule - missing, not non-conforming', () => {
  // _validate_numeric_range: "nothing entered, or not a number - not this rule's concern". So the
  // PDF does not colour it, and neither does this; the screen already flags missing separately.
  assert.equal(evaluateConformance({ required: true, field_value: '' }).state, 'MISSING');
  assert.equal(evaluateConformance({ required: true, field_value: null }).state, 'MISSING');
  assert.equal(isNonConforming({ required: true, field_value: '' }), false);
  // An OPTIONAL blank is neither.
  assert.equal(evaluateConformance({ required: false, field_value: '' }).state, 'OK');
});

test('a FAIL on an empty required observation is still reported as non-conforming', () => {
  // If the backend ever does decide FAIL for a blank, the server wins - this module never
  // overrides the evaluator with a rule of its own.
  assert.equal(
    evaluateConformance({ validation_status: 'FAIL', required: true, field_value: '' }).state,
    'NON_CONFORMING'
  );
});

test('the status is read case-insensitively and whitespace-tolerantly', () => {
  assert.equal(isNonConforming({ validation_status: 'fail' }), true);
  assert.equal(isNonConforming({ validation_status: ' FAIL ' }), true);
});

test('an unrecognised status is treated as no opinion, never as failure', () => {
  assert.equal(isNonConforming({ validation_status: 'UNKNOWN' }), false);
  assert.equal(isNonConforming({ validation_status: 'WARN' }), false);
});

test('the indicator appears only on an offending value', () => {
  assert.equal(nonConformanceLabel({ validation_status: 'FAIL' }), 'Out of specification');
  assert.equal(nonConformanceLabel({ validation_status: 'PASS' }), null);
  assert.equal(nonConformanceLabel({ required: true, field_value: '' }), null);
  assert.equal(nonConformanceLabel(null), null);
});

test('null / undefined is safe and never red', () => {
  assert.equal(evaluateConformance(null).state, 'OK');
  assert.equal(evaluateConformance(undefined).state, 'OK');
  assert.equal(countNonConforming([]), 0);
});

test('the status constants match the backend verbatim', () => {
  // validation_service.PASS_STATUS / FAIL_STATUS.
  assert.equal(FAIL_STATUS, 'FAIL');
  assert.equal(PASS_STATUS, 'PASS');
});
