package com.checksheet.android.ui.minorschedule

import com.checksheet.android.domain.workflow.InspectionEntry
import com.checksheet.android.domain.workflow.MinorScheduleWorkItem
import com.checksheet.android.domain.workflow.WorkflowStageType
import com.checksheet.android.domain.workflow.groupInspectionItems

/**
 * State for the checksheet work-queue screen, sourced entirely from GET
 * /shed-visits/{id}/checksheet-work (see [MinorScheduleViewModel]). Every branch below is a
 * distinct, non-collapsible outcome per the task brief:
 *  - [errorMessage] - network/HTTP failure reaching the endpoint at all.
 *  - [forbiddenMessage] - the backend 403'd (technician has no section assigned).
 *  - `!configured` - the backend reached a decision but this schedule has no checksheet domain
 *    model yet (MAJOR/IOH/TOH today); [notConfiguredMessage] is the server's own `message`.
 *  - [hasNoAssignedWork] - configured=true, request succeeded, but nothing was returned for this
 *    technician's own section on this visit.
 *  - otherwise, one or more of [testBeforeItems]/[testAfterItems]/[inspectionItems] is populated.
 */
data class MinorScheduleUiState(
    val isLoading: Boolean = true,
    /** Network/HTTP failure reaching the work-queue endpoint. Distinct from [forbiddenMessage] and
     * from [notConfiguredMessage] - see the task brief's "never collapse these" requirement. */
    val errorMessage: String? = null,
    /** Set only on an HTTP 403 (TechnicianNotSectionedError server-side). */
    val forbiddenMessage: String? = null,
    /** Mirrors `ChecksheetWorkResponse.configured`. False whenever the visit's schedule has no
     * checksheet domain model yet (e.g. MAJOR/IOH/TOH) - see [notConfiguredMessage]. */
    val configured: Boolean = true,
    /** The server's own `message` when [configured] is false - rendered verbatim, with a fallback
     * only if the server ever omits it. */
    val notConfiguredMessage: String? = null,
    val locomotiveNumber: String? = null,
    val locomotiveType: String? = null,
    val scheduleVariant: String? = null,
    /** `ChecksheetWorkResponse.is_shift_section` - which half of the response is meaningful for
     * this technician. Purely informational for the screen; the null-ness of the item fields below
     * already encodes the same thing. */
    val isShiftSection: Boolean = false,
    /** SHIFT-only, ONE ENTRY PER PERFORMA. Empty for a non-SHIFT technician. A 3_PHASE visit has
     * two: Electrical/Pneumatic and Bogie & Underframe, each its own checksheet, each opened and
     * submitted separately. Also empty when TEST_BEFORE simply isn't configured for this
     * technology/schedule (see `CheckAvailability.template_id == null` handling in
     * [MinorScheduleViewModel]). */
    val testBeforeItems: List<MinorScheduleWorkItem> = emptyList(),
    /** SHIFT-only, one entry per performa. `state`/`lockedReason` come verbatim from
     * `CheckAvailability.available`/`locked_reason` - never recomputed client-side. */
    val testAfterItems: List<MinorScheduleWorkItem> = emptyList(),
    /** non-SHIFT-only. Always empty for a SHIFT technician - the server never returns another
     * section's Inspection rows to begin with. */
    val inspectionItems: List<MinorScheduleWorkItem> = emptyList(),
    /**
     * "<workflowStageType>:<templateId>" for every work item this technician has an unsent LOCAL
     * draft for on this device. Purely presentational - it only drives a "Pending" marker and a
     * "Resume" label on the card. It never changes a work item's [com.checksheet.android.domain.workflow.WorkItemState],
     * never unlocks anything, and never affects the Test After gate: all of that comes from the
     * server response, untouched.
     */
    val pendingLocalDraftKeys: Set<String> = emptySet(),
    /** Equipment id of the physical slot whose "Select Pantograph Type" dialog is open, if any. */
    val typeSelectorSlotId: Int? = null,
    /** Equipment id of the slot whose "Discard draft and change type" confirmation is open, if any. */
    val discardConfirmSlotId: Int? = null
) {
    /**
     * Inspection items as the technician sees them: alternative performas of one physical slot
     * (e.g. the seven pantograph types of Pantograph PT-1) collapse into ONE entry. See
     * [groupInspectionItems].
     */
    val inspectionEntries: List<InspectionEntry>
        get() = groupInspectionItems(inspectionItems) { hasLocalDraft(WorkflowStageType.SCHEDULE_INSPECTION, it) }

    fun performaSlot(slotId: Int?): InspectionEntry.PerformaSlot? =
        inspectionEntries.filterIsInstance<InspectionEntry.PerformaSlot>().firstOrNull { it.slotId == slotId }

    fun hasLocalDraft(stage: String, templateId: Int): Boolean =
        "$stage:$templateId" in pendingLocalDraftKeys

    /** Task brief item 5's distinct "configured, request succeeded, nothing to do" state - never
     * collapsed into [errorMessage]/[forbiddenMessage]/`!configured`. */
    val hasNoAssignedWork: Boolean
        get() = !isLoading && errorMessage == null && forbiddenMessage == null && configured &&
            testBeforeItems.isEmpty() && testAfterItems.isEmpty() && inspectionItems.isEmpty()

    fun itemsFor(stage: String): List<MinorScheduleWorkItem> = when (stage) {
        WorkflowStageType.TEST_BEFORE -> testBeforeItems
        WorkflowStageType.SCHEDULE_INSPECTION -> inspectionItems
        WorkflowStageType.TEST_AFTER -> testAfterItems
        else -> emptyList()
    }
}
