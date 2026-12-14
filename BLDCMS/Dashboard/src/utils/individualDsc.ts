/**
 * Whether the generic checksheet review modal may offer individual "Approve & Sign (emBridge)"
 * on a given checksheet.
 *
 * WHY THIS IS NOT IN THE COMPONENT. This deployment has no browser test runner (see
 * tsconfig.tests.json), so a decision written inline in JSX is untestable - which is exactly how
 * the modal came to offer individual DSC on Minor Inspection checksheets that are governed by the
 * section sign-off workflow, where one combined section signature replaces them. Keeping the rule
 * here makes it covered by `npm test`.
 *
 * THIS DOES NOT ENFORCE ANYTHING. The signing endpoints refuse individual DSC on a SECTION_SIGNOFF
 * visit themselves (digital_signature_v2_service._load_header_for_signing returns 409
 * INDIVIDUAL_DSC_DISABLED_FOR_SECTION_SIGNOFF), so a stale bundle, a hand-built request or a
 * reopened tab cannot sign around what this file hides. This exists so the Supervisor is not
 * offered an action that is going to be refused.
 */

export const MODE_SECTION_SIGNOFF = 'SECTION_SIGNOFF';
export const MODE_PER_CHECKSHEET_DSC = 'PER_CHECKSHEET_DSC';

/** The 409 `detail.code` the signing endpoints use when individual DSC is not permitted. */
export const INDIVIDUAL_DSC_DISABLED_CODE = 'INDIVIDUAL_DSC_DISABLED_FOR_SECTION_SIGNOFF';

export interface DscGateInput {
  /** Checksheet status, as the backend reports it. */
  status?: string | null;
  /**
   * Server-computed: false only under SECTION_SIGNOFF. Absent on a response from a backend
   * that predates this field.
   */
  individual_dsc_allowed?: boolean | null;
  /** Server-computed: null for anything that is not a Minor Inspection equipment checksheet. */
  signoff_mode?: string | null;
  /** Non-null only for a Minor Inspection equipment instance. */
  minor_inspection_equipment_id?: number | null;
}

export type DscGate =
  /** Legacy PER_CHECKSHEET_DSC: Reject + "Approve & Sign (emBridge)", exactly as before. */
  | { decision: 'ALLOWED' }
  /** A decided checksheet (APPROVED/REJECTED/DRAFT) - no decision buttons, as before. */
  | { decision: 'NOT_DECIDABLE' }
  /**
   * Section sign-off visit. Reject is unchanged, but approval is a REVIEW DECISION WITH NO
   * SIGNATURE: a plain "Approve" behind a confirmation, calling the ordinary status endpoint.
   * emBridge must never be launched from here - the single real DSC happens later, once, over
   * the whole section's combined document.
   */
  | { decision: 'APPROVE_WITHOUT_SIGNATURE'; message: string };

export const TBTA_APPROVAL_NOTICE =
  'Test Before requires supervisor approval only. After Test After is reviewed, both sets of readings will be digitally signed together in one report.';

export const SECTION_SIGNOFF_NOTICE =
  'This checksheet is approved without an individual digital signature. The section is ' +
  'digitally signed once, from the section card, after every required checksheet in it has been ' +
  'approved - one signature covers them all.';

/** The confirmation modal's body. Approval is deliberately not one click. */
export const APPROVE_WITHOUT_SIGNATURE_CONFIRMATION =
  'You are approving this equipment checksheet without a digital signature. The section will be ' +
  'digitally signed once all required checksheets in this section are approved.';

/**
 * Only SUBMITTED/UNDER_REVIEW were ever decidable here; that is unchanged.
 *
 * The SECTION_SIGNOFF branch is deliberately keyed on an EXPLICIT server answer. A checksheet
 * whose response carries neither field - any legacy row, and anything served by an older backend -
 * falls through to ALLOWED, because the user's requirement is that PER_CHECKSHEET_DSC visits keep
 * behaving exactly as they do today. Guessing "section sign-off" from a missing field would
 * silently strip the Sign button from the historical visits that still legitimately need it.
 */
export function evaluateIndividualDscGate(checksheet: DscGateInput | null | undefined): DscGate {
  if (!checksheet) {
    return { decision: 'NOT_DECIDABLE' };
  }

  const decidable = checksheet.status === 'SUBMITTED' || checksheet.status === 'UNDER_REVIEW';
  if (!decidable) {
    return { decision: 'NOT_DECIDABLE' };
  }

  const blocked =
    checksheet.individual_dsc_allowed === false ||
    (checksheet.signoff_mode === MODE_SECTION_SIGNOFF &&
      checksheet.minor_inspection_equipment_id != null);

  if (blocked) {
    return { decision: 'APPROVE_WITHOUT_SIGNATURE', message: checksheet.signoff_mode === 'TBTA_PAIRED' ? TBTA_APPROVAL_NOTICE : SECTION_SIGNOFF_NOTICE };
  }

  return { decision: 'ALLOWED' };
}

/** Whether a Supervisor may decide this checksheet at all, under EITHER workflow. */
export function canDecideIndividually(checksheet: DscGateInput | null | undefined): boolean {
  return evaluateIndividualDscGate(checksheet).decision !== 'NOT_DECIDABLE';
}

/**
 * Whether approving must go through the emBridge signing dialog.
 *
 * THE BUG THIS EXISTS TO PREVENT. The modal offered "Approve & Sign (emBridge)" on every
 * decidable checksheet, so a section-sign-off checksheet launched the USB-token flow and only
 * then hit the backend's 409 - after the Supervisor had already chosen a certificate. Approval on
 * a SECTION_SIGNOFF visit carries no signature at all, so the dialog must not open in the first
 * place. False here means: confirm, then PATCH the status.
 */
export function approvalRequiresSignature(checksheet: DscGateInput | null | undefined): boolean {
  return evaluateIndividualDscGate(checksheet).decision === 'ALLOWED';
}

/** The label the Approve button carries, which differs per workflow. */
export function approveButtonLabel(checksheet: DscGateInput | null | undefined): string {
  return approvalRequiresSignature(checksheet) ? 'Approve & Sign (emBridge)' : 'Approve';
}

/**
 * Turn a signing-endpoint failure into something a Supervisor can act on. Used when the gate was
 * bypassed anyway - a tab left open from before a visit's mode was assigned, or a stale bundle.
 */
export function isIndividualDscDisabledError(detail: unknown): boolean {
  if (detail == null || typeof detail !== 'object') {
    return false;
  }
  const code = (detail as { code?: unknown }).code;
  return code === INDIVIDUAL_DSC_DISABLED_CODE;
}

/**
 * The message to show when a signing/status call was refused because the visit is under section
 * sign-off. Returns null for every other failure, so a caller can fall through to its own text.
 *
 * This also exists because the refusal's `detail` is an OBJECT ({code, message}), and the page's
 * usual `alert(detail || fallback)` would render it as "[object Object]" - a user-visible dead end
 * rather than an explanation.
 */
export function individualDscErrorMessage(detail: unknown): string | null {
  if (!isIndividualDscDisabledError(detail)) {
    return null;
  }
  const message = (detail as { message?: unknown }).message;
  return typeof message === 'string' && message.trim().length > 0 ? message : SECTION_SIGNOFF_NOTICE;
}

/**
 * Narrow an API error `detail` of unknown shape to something safe to show. Never returns
 * "[object Object]": an object detail falls back to the caller's own text.
 */
export function apiErrorText(detail: unknown, fallback: string): string {
  const dsc = individualDscErrorMessage(detail);
  if (dsc) {
    return dsc;
  }
  if (typeof detail === 'string' && detail.trim().length > 0) {
    return detail;
  }
  if (detail != null && typeof detail === 'object') {
    const message = (detail as { message?: unknown }).message;
    if (typeof message === 'string' && message.trim().length > 0) {
      return message;
    }
  }
  return fallback;
}
