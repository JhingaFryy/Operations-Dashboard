package com.checksheet.android.domain.draft

/**
 * The identity of one *local, unsent* checksheet form on this device.
 *
 * Deliberately NOT keyed by template id alone: the same template is legitimately filled more than
 * once (different locomotive, different equipment, different shed visit, different Minor Schedule
 * stage), and two technicians can share one physical device. Every field below is taken verbatim
 * from the navigation arguments the checksheet screen is already opened with (see
 * MainActivity's "checksheet/{templateId}/{locomotiveId}/{sectionId}/{workType}?..." route and
 * ChecksheetViewModel's SavedStateHandle reads) plus the authenticated technician's employee id -
 * nothing here is invented or derived from template text.
 *
 * The backend `checksheet_id` is deliberately NOT part of the key. A Minor Schedule checksheet
 * starts with no backend row at all and acquires one on first submit attempt; if the id were part
 * of the identity, the draft written before that point would be orphaned by the id appearing.
 * It is stored as a *field* on the draft instead (see [LocalChecksheetDraft.checksheetId]).
 *
 * This is a purely client-side "did the technician finish typing" concern. It carries no status, is
 * never sent to the backend, and never participates in any workflow decision (Test After unlock,
 * read-only rules, Shed Out, stage reconciliation) - see MinorScheduleWorkflow.kt, unchanged.
 */
data class ChecksheetDraftContext(
    /** The employee_id of the technician who created this draft (UserProfileResponse.employeeId). */
    val employeeId: String,
    val templateId: Int,
    val locomotiveId: Int?,
    val sectionId: Int?,
    val equipmentId: Int?,
    val workType: String?,
    val tractionMotorNumber: String? = null,
    val maintenanceType: String? = null,
    // shedVisitId/scheduleFamily/scheduleVariant are populated for BOTH Minor and Major (Major's
    // MajorScheduleWorkspaceScreen navigation passes its own active shed visit's id/family/variant
    // the same way Minor's does - see com.checksheet.android.MainActivity's "major-schedule/..."
    // destination). Only workflowStageType stays null for Major: Major has no TEST_BEFORE/
    // SCHEDULE_INSPECTION/TEST_AFTER workflow stage concept at all, unlike Minor. Including
    // shedVisitId in the key for Major is what keeps two different IOH/TOH visits for the same
    // locomotive/template/equipment from colliding into one local draft.
    val shedVisitId: Int? = null,
    val scheduleFamily: String? = null,
    val scheduleVariant: String? = null,
    val workflowStageType: String? = null
) {
    /**
     * A stable, deterministic primary key for this draft. Stable across process death and app
     * restart because every component comes from navigation arguments (which survive in
     * SavedStateHandle / the nav back stack) plus the logged-in employee id.
     */
    val draftKey: String
        get() = listOf(
            "emp=$employeeId",
            "tpl=$templateId",
            "loco=${locomotiveId ?: ""}",
            "sec=${sectionId ?: ""}",
            "eq=${equipmentId ?: ""}",
            "wt=${workType ?: ""}",
            "tm=${tractionMotorNumber ?: ""}",
            "mt=${maintenanceType ?: ""}",
            "visit=${shedVisitId ?: ""}",
            "fam=${scheduleFamily ?: ""}",
            "var=${scheduleVariant ?: ""}",
            "stage=${workflowStageType ?: ""}"
        ).joinToString("|")
}
