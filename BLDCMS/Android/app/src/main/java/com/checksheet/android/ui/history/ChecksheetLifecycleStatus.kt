package com.checksheet.android.ui.history

/**
 * The backend's real ChecksheetStatus enum (app/schemas/checksheet_header.py) is only
 * DRAFT, SUBMITTED, UNDER_REVIEW, APPROVED, REJECTED - there is no SIGNED and no NEEDS_CORRECTION
 * anywhere in the backend. This maps that onto the Android vocabulary without any backend change.
 *
 * WHY APPROVED SPLITS IN TWO (Minor Inspection section sign-off, BL-DCMS migration 076).
 * APPROVED used to imply a Digital Signature: the only way a checksheet could reach it was the
 * Supervisor's approve-and-sign flow, so presenting it as "Signed" was accurate. That is still
 * true for Major, Test Before, Test After and standalone performas.
 *
 * It is NOT true for a Minor Inspection equipment checksheet any more. The Supervisor now reviews
 * each one individually - APPROVED means reviewed and accepted, with deliberately NO signature -
 * and signs ONCE for the whole section, over a combined document that is not this checksheet.
 * Calling such a row "Signed" would tell the technician something that did not happen.
 *
 * A Minor Inspection equipment checksheet is identified the same way the backend's own schema
 * identifies it: schedule_family = MINOR together with workflow_stage_type = SCHEDULE_INSPECTION.
 * Test Before and Test After are also MINOR but carry a different stage, so they keep SIGNED.
 *
 * Historical rows: a Minor checksheet approved under the OLD workflow was signed individually, and
 * this now shows it as "Approved" rather than "Signed". That under-claims slightly for those rows,
 * which is the safe direction - the opposite would claim a signature that a new row does not have.
 * The signed artifact for a section is a Dashboard document; this app never displayed certificate
 * details anyway.
 *
 * NEEDS_CORRECTION is kept as a genuinely forward-compatible slot - [deriveLifecycleStatus] never
 * produces it from real data today, exactly like this module's own "unknown status -> UNKNOWN,
 * never crash" instruction already anticipates for values the backend doesn't send.
 */
enum class ChecksheetLifecycleStatus {
    SUBMITTED,
    UNDER_REVIEW,
    SIGNED,
    APPROVED,
    REJECTED,
    NEEDS_CORRECTION,
    UNKNOWN
}

private const val MINOR = "MINOR"
private const val SCHEDULE_INSPECTION = "SCHEDULE_INSPECTION"

/**
 * True for a Minor Inspection equipment checksheet - the kind reviewed individually and signed
 * only at section level. Null fields (an older backend, or a legacy row) fall back to false, so
 * an unknown row keeps the long-standing behaviour rather than silently changing label.
 */
fun isMinorInspectionChecksheet(scheduleFamily: String?, workflowStageType: String?): Boolean =
    scheduleFamily?.trim()?.uppercase() == MINOR &&
        workflowStageType?.trim()?.uppercase() == SCHEDULE_INSPECTION

fun deriveLifecycleStatus(
    rawStatus: String?,
    scheduleFamily: String? = null,
    workflowStageType: String? = null
): ChecksheetLifecycleStatus =
    when (rawStatus?.trim()?.uppercase()) {
        "SUBMITTED" -> ChecksheetLifecycleStatus.SUBMITTED
        "UNDER_REVIEW" -> ChecksheetLifecycleStatus.UNDER_REVIEW
        "APPROVED" ->
            if (isMinorInspectionChecksheet(scheduleFamily, workflowStageType)) {
                ChecksheetLifecycleStatus.APPROVED
            } else {
                ChecksheetLifecycleStatus.SIGNED
            }
        "REJECTED" -> ChecksheetLifecycleStatus.REJECTED
        else -> ChecksheetLifecycleStatus.UNKNOWN
    }
