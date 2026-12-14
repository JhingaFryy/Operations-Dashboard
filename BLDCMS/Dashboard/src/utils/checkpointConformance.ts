/**
 * Whether a reviewed observation is NON-CONFORMING, for the Supervisor Review screen.
 *
 * ONE EVALUATOR, TWO RENDERERS. The decision is not made here and must never be: the backend's
 * `app/services/validation_service.validate_checksheet_values` is the single source of truth for
 * PASS/FAIL, and `pdf_service` already renders exactly that result in red (its own comment: "This
 * file never decides PASS/FAIL itself; it only renders whichever style a caller already
 * resolved"). The API has carried the answer per value as `validation_status` since Module 29.9 -
 * the Dashboard simply never read it, which is the entire reason a value shown red in the PDF
 * printed as ordinary text on screen.
 *
 * So this module parses a server verdict; it contains no range, standard or enum comparison of its
 * own. Re-deriving any of that in React would create a second parser that can disagree with the
 * signed document - the one thing the review screen must never do.
 */

export const FAIL_STATUS = 'FAIL';
export const PASS_STATUS = 'PASS';

export interface ConformanceInput {
  validation_status?: string | null;
  field_value?: string | null;
  required?: boolean | null;
}

export type Conformance =
  /** The backend marked this observation FAIL. Rendered red, exactly as the PDF does. */
  | { state: 'NON_CONFORMING' }
  /** A required observation with nothing entered. Already flagged separately on this screen. */
  | { state: 'MISSING' }
  /** Conforming, or a field the engine has no opinion on. Rendered as ordinary text. */
  | { state: 'OK' };

/**
 * FAIL is the only thing that turns a value red, and only a server-sent FAIL does.
 *
 * MISSING is reported separately and NOT as non-conformance, because the evaluator deliberately
 * passes an empty observation (`_validate_numeric_range`: "nothing entered, or not a number - not
 * this rule's concern"), so the PDF does not colour it either. This screen already counts and
 * marks missing required observations through its own existing badge; conflating the two would
 * make the review screen redder than the document it is reviewing.
 */
export function evaluateConformance(point: ConformanceInput | null | undefined): Conformance {
  if (!point) {
    return { state: 'OK' };
  }
  if (typeof point.validation_status === 'string' && point.validation_status.trim().toUpperCase() === FAIL_STATUS) {
    return { state: 'NON_CONFORMING' };
  }
  if (point.required === true && !point.field_value) {
    return { state: 'MISSING' };
  }
  return { state: 'OK' };
}

/** Whether this observation renders in the theme's danger colour. */
export function isNonConforming(point: ConformanceInput | null | undefined): boolean {
  return evaluateConformance(point).state === 'NON_CONFORMING';
}

/**
 * The short reason chip shown beside an offending value, or null.
 *
 * Deliberately generic. The backend's ValidationResult carries a precise `reason` ("4.2 is above
 * the maximum 3.5", "Difference exceeds 10"), but that string is NOT exposed by the API, and
 * inventing wording here from min/max would be exactly the second parser this module exists to
 * avoid. Until the API carries the reason, the chip says only that the value is out of
 * specification - which is true for every rule the engine implements.
 */
export function nonConformanceLabel(point: ConformanceInput | null | undefined): string | null {
  return isNonConforming(point) ? 'Out of specification' : null;
}

/** How many of a checksheet's observations the backend marked FAIL. */
export function countNonConforming(points: readonly ConformanceInput[]): number {
  return points.filter((p) => isNonConforming(p)).length;
}
