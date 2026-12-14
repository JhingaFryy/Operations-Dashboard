import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  INDIVIDUAL_DSC_DISABLED_CODE,
  MODE_PER_CHECKSHEET_DSC,
  MODE_SECTION_SIGNOFF,
  APPROVE_WITHOUT_SIGNATURE_CONFIRMATION,
  SECTION_SIGNOFF_NOTICE,
  apiErrorText,
  approvalRequiresSignature,
  approveButtonLabel,
  canDecideIndividually,
  evaluateIndividualDscGate,
  individualDscErrorMessage,
  isIndividualDscDisabledError
} from '../individualDsc.js';

// ---------------------------------------------------------------------------
// The legacy workflow must be untouched. These are the cases that were working before the fix
// and must keep working after it.
// ---------------------------------------------------------------------------

test('a submitted legacy (non-Minor) checksheet still offers individual sign', () => {
  const gate = evaluateIndividualDscGate({ status: 'SUBMITTED', signoff_mode: null });
  assert.equal(gate.decision, 'ALLOWED');
});

test('a submitted Minor checksheet on a PER_CHECKSHEET_DSC visit still offers individual sign', () => {
  const gate = evaluateIndividualDscGate({
    status: 'SUBMITTED',
    signoff_mode: MODE_PER_CHECKSHEET_DSC,
    individual_dsc_allowed: true,
    minor_inspection_equipment_id: 134
  });
  assert.equal(gate.decision, 'ALLOWED');
});

test('UNDER_REVIEW is decidable on a legacy visit, exactly as before', () => {
  assert.equal(
    evaluateIndividualDscGate({ status: 'UNDER_REVIEW', signoff_mode: MODE_PER_CHECKSHEET_DSC }).decision,
    'ALLOWED'
  );
});

test('a response carrying NEITHER new field falls through to the legacy behaviour', () => {
  // An older backend, or any row the serializer reports as non-Minor. Guessing SECTION_SIGNOFF
  // here would strip the Sign button from historical visits that still need it.
  assert.equal(evaluateIndividualDscGate({ status: 'SUBMITTED' }).decision, 'ALLOWED');
});

// ---------------------------------------------------------------------------
// The bug: individual DSC under SECTION_SIGNOFF.
// ---------------------------------------------------------------------------

test('a SECTION_SIGNOFF Minor checksheet does not offer individual sign', () => {
  const gate = evaluateIndividualDscGate({
    status: 'SUBMITTED',
    signoff_mode: MODE_SECTION_SIGNOFF,
    individual_dsc_allowed: false,
    minor_inspection_equipment_id: 134
  });
  assert.equal(gate.decision, 'APPROVE_WITHOUT_SIGNATURE');
  assert.match(gate.decision === 'APPROVE_WITHOUT_SIGNATURE' ? gate.message : '', /section/i);
});

test('individual_dsc_allowed === false alone is enough to block', () => {
  assert.equal(
    evaluateIndividualDscGate({ status: 'SUBMITTED', individual_dsc_allowed: false }).decision,
    'APPROVE_WITHOUT_SIGNATURE'
  );
});

test('signoff_mode SECTION_SIGNOFF alone blocks when it is a Minor equipment instance', () => {
  assert.equal(
    evaluateIndividualDscGate({
      status: 'SUBMITTED',
      signoff_mode: MODE_SECTION_SIGNOFF,
      minor_inspection_equipment_id: 9
    }).decision,
    'APPROVE_WITHOUT_SIGNATURE'
  );
});

test('UNDER_REVIEW on a SECTION_SIGNOFF visit is blocked too, not just SUBMITTED', () => {
  assert.equal(
    evaluateIndividualDscGate({
      status: 'UNDER_REVIEW',
      signoff_mode: MODE_SECTION_SIGNOFF,
      individual_dsc_allowed: false,
      minor_inspection_equipment_id: 134
    }).decision,
    'APPROVE_WITHOUT_SIGNATURE'
  );
});

// ---------------------------------------------------------------------------
// Statuses that were never decidable stay that way, and stay distinguishable from the new branch.
// ---------------------------------------------------------------------------

for (const status of ['DRAFT', 'APPROVED', 'REJECTED', 'SIGNED', '', null, undefined]) {
  test(`status ${JSON.stringify(status)} is NOT_DECIDABLE, not SECTION_SIGNOFF`, () => {
    assert.equal(
      evaluateIndividualDscGate({ status: status as string | null | undefined }).decision,
      'NOT_DECIDABLE'
    );
  });
}

test('an APPROVED SECTION_SIGNOFF checksheet reports NOT_DECIDABLE, so no notice is shown', () => {
  // It is already approved; the section card - not this modal - is where the remaining work is.
  assert.equal(
    evaluateIndividualDscGate({
      status: 'APPROVED',
      signoff_mode: MODE_SECTION_SIGNOFF,
      individual_dsc_allowed: false,
      minor_inspection_equipment_id: 134
    }).decision,
    'NOT_DECIDABLE'
  );
});

test('null / undefined checksheet is NOT_DECIDABLE and never throws', () => {
  assert.equal(evaluateIndividualDscGate(null).decision, 'NOT_DECIDABLE');
  assert.equal(evaluateIndividualDscGate(undefined).decision, 'NOT_DECIDABLE');
});

// ---------------------------------------------------------------------------
// canDecideIndividually mirrors the gate.
// ---------------------------------------------------------------------------

test('canDecideIndividually is true under EITHER workflow, false only when undecidable', () => {
  // A section-sign-off checksheet IS decidable - that was the bug: the modal showed no buttons at
  // all, so there was no way to approve it without a signature.
  assert.equal(canDecideIndividually({ status: 'SUBMITTED' }), true);
  assert.equal(canDecideIndividually({ status: 'SUBMITTED', individual_dsc_allowed: false }), true);
  assert.equal(canDecideIndividually({ status: 'APPROVED' }), false);
  assert.equal(canDecideIndividually(null), false);
});

// ---------------------------------------------------------------------------
// Recognising the backend's refusal, for the case where the gate was bypassed.
// ---------------------------------------------------------------------------

test('the backend 409 detail code is recognised', () => {
  assert.equal(isIndividualDscDisabledError({ code: INDIVIDUAL_DSC_DISABLED_CODE }), true);
  assert.equal(
    isIndividualDscDisabledError({ code: INDIVIDUAL_DSC_DISABLED_CODE, message: 'anything' }),
    true
  );
});

test('an unrelated or malformed error detail is not mistaken for it', () => {
  assert.equal(isIndividualDscDisabledError({ code: 'SOMETHING_ELSE' }), false);
  assert.equal(isIndividualDscDisabledError('a plain string detail'), false);
  assert.equal(isIndividualDscDisabledError(null), false);
  assert.equal(isIndividualDscDisabledError(undefined), false);
  assert.equal(isIndividualDscDisabledError({}), false);
});

test('the code constant matches the backend constant verbatim', () => {
  // Kept identical to digital_signature_v2_service.INDIVIDUAL_DSC_DISABLED_CODE.
  assert.equal(INDIVIDUAL_DSC_DISABLED_CODE, 'INDIVIDUAL_DSC_DISABLED_FOR_SECTION_SIGNOFF');
});

// ---------------------------------------------------------------------------
// Surfacing the refusal. The 409 detail is an OBJECT, which the page's old
// `alert(detail || fallback)` rendered as "[object Object]".
// ---------------------------------------------------------------------------

test('the section sign-off refusal message is surfaced verbatim', () => {
  assert.equal(
    individualDscErrorMessage({ code: INDIVIDUAL_DSC_DISABLED_CODE, message: 'Sign the section.' }),
    'Sign the section.'
  );
});

test('a refusal with no message falls back to the standing notice, never to null', () => {
  assert.equal(
    individualDscErrorMessage({ code: INDIVIDUAL_DSC_DISABLED_CODE }),
    SECTION_SIGNOFF_NOTICE
  );
  assert.equal(
    individualDscErrorMessage({ code: INDIVIDUAL_DSC_DISABLED_CODE, message: '   ' }),
    SECTION_SIGNOFF_NOTICE
  );
});

test('an unrelated failure yields null so the caller keeps its own text', () => {
  assert.equal(individualDscErrorMessage({ code: 'OTHER' }), null);
  assert.equal(individualDscErrorMessage('plain string'), null);
  assert.equal(individualDscErrorMessage(null), null);
});

test('apiErrorText never renders an object as [object Object]', () => {
  assert.equal(apiErrorText({ unexpected: 'shape' }, 'fallback'), 'fallback');
  assert.equal(apiErrorText({}, 'fallback'), 'fallback');
  assert.equal(apiErrorText([], 'fallback'), 'fallback');
});

test('apiErrorText passes a plain string detail through, as before', () => {
  assert.equal(apiErrorText('Checksheet not found', 'fallback'), 'Checksheet not found');
  assert.equal(apiErrorText('', 'fallback'), 'fallback');
  assert.equal(apiErrorText(undefined, 'fallback'), 'fallback');
});

test('apiErrorText prefers the section sign-off explanation over the fallback', () => {
  assert.equal(
    apiErrorText({ code: INDIVIDUAL_DSC_DISABLED_CODE, message: 'Sign the section.' }, 'fallback'),
    'Sign the section.'
  );
});

// ---------------------------------------------------------------------------
// WHICH ROUTE APPROVE TAKES. The backend already approves a section-sign-off checksheet without
// a signature and refuses the DSC endpoints with 409; the frontend was still launching emBridge
// first and discovering that afterwards.
// ---------------------------------------------------------------------------

test('a section sign-off checksheet is approved WITHOUT a signature', () => {
  const cs = {
    status: 'SUBMITTED',
    signoff_mode: MODE_SECTION_SIGNOFF,
    individual_dsc_allowed: false,
    minor_inspection_equipment_id: 134
  };
  assert.equal(approvalRequiresSignature(cs), false);
  assert.equal(approveButtonLabel(cs), 'Approve');
  assert.equal(evaluateIndividualDscGate(cs).decision, 'APPROVE_WITHOUT_SIGNATURE');
});

test('a legacy checksheet still goes through emBridge, with the same label as before', () => {
  const cs = {
    status: 'SUBMITTED',
    signoff_mode: MODE_PER_CHECKSHEET_DSC,
    individual_dsc_allowed: true,
    minor_inspection_equipment_id: 134
  };
  assert.equal(approvalRequiresSignature(cs), true);
  assert.equal(approveButtonLabel(cs), 'Approve & Sign (emBridge)');
});

test('a non-Minor checksheet still goes through emBridge', () => {
  assert.equal(approvalRequiresSignature({ status: 'SUBMITTED' }), true);
  assert.equal(approveButtonLabel({ status: 'SUBMITTED' }), 'Approve & Sign (emBridge)');
});

test('an undecidable checksheet never claims to need a signature', () => {
  // The page branches on this before anything else, so the answer for a decided checksheet must
  // not be "open the signing dialog".
  assert.equal(approvalRequiresSignature({ status: 'APPROVED' }), false);
  assert.equal(approvalRequiresSignature(null), false);
});

test('the confirmation text says plainly that no signature is involved', () => {
  assert.match(APPROVE_WITHOUT_SIGNATURE_CONFIRMATION, /without a digital signature/i);
  assert.match(APPROVE_WITHOUT_SIGNATURE_CONFIRMATION, /all required checksheets/i);
});


test('Test Before offers approval only with paired-report instructions', () => {
  const gate = evaluateIndividualDscGate({status: 'UNDER_REVIEW', signoff_mode: 'TBTA_PAIRED', individual_dsc_allowed: false});
  assert.equal(gate.decision, 'APPROVE_WITHOUT_SIGNATURE');
  assert.match(gate.decision === 'APPROVE_WITHOUT_SIGNATURE' ? gate.message : '', /Test After/);
  assert.equal(approvalRequiresSignature({status: 'UNDER_REVIEW', signoff_mode: 'TBTA_PAIRED', individual_dsc_allowed: false}), false);
});
