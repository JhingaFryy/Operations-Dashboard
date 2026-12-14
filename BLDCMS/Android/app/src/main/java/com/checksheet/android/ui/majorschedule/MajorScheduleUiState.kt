package com.checksheet.android.ui.majorschedule

import com.checksheet.android.data.model.MajorDirectChecksheetItem
import com.checksheet.android.data.model.MajorEquipmentChoiceItem
import com.checksheet.android.data.model.MajorEquipmentTemplateItem
import com.checksheet.android.domain.workflow.MajorStatus

/**
 * State for the MAJOR (IOH/TOH) checksheet work-queue workspace, sourced entirely from GET
 * /shed-visits/{id}/checksheet-work (see [MajorScheduleViewModel]) - the same endpoint Minor uses,
 * discriminated by `schedule_family=MAJOR` and rendered by a completely separate screen/ViewModel
 * (never routed through MinorScheduleWorkflow, never given fake TB/SI/TA stages).
 *
 * [majorStatus] (mirroring the backend's own field verbatim - see [MajorStatus]) is the sole
 * authoritative discriminator for which branch below applies; this state never infers Major mode or
 * capability from schedule text, template id presence, equipment nullability, or template names.
 * Every branch is a distinct, non-collapsible outcome, mirroring MinorScheduleUiState's own
 * contract:
 *  - [errorMessage] - network/HTTP failure reaching the endpoint at all.
 *  - [forbiddenMessage] - the backend 403'd.
 *  - `!configured` - either no checksheet domain model for this (schedule_family, schedule_variant)
 *    pair at all, OR (per the backend's own docstring) this section has NO_CAPABILITY - zero mapped
 *    equipment and zero equipment-less templates. [message] is the server's own text.
 *  - [isNotConfiguredForTechnology] - the section has a Major capability model but nothing resolves
 *    for this locomotive's technology today.
 *  - [isAmbiguous] - Pattern B found more than one matching template: a data problem, never
 *    silently resolved.
 *  - otherwise ([majorStatus] == "OK"), one or more of [equipmentItems] (Pattern A) /
 *    [choiceItems] (Pattern C) / [directItem] (Pattern B) is populated - all renderable at once,
 *    since nothing in the contract says a section is limited to exactly one pattern.
 */
data class MajorScheduleUiState(
    val isLoading: Boolean = true,
    /** Network/HTTP failure reaching the work-queue endpoint. */
    val errorMessage: String? = null,
    /** Set only on an HTTP 403. */
    val forbiddenMessage: String? = null,
    /** Mirrors `ChecksheetWorkResponse.configured`. */
    val configured: Boolean = true,
    /** The server's own `message` - rendered verbatim wherever a branch below calls for it, with a
     * fallback only if the server ever omits it. */
    val message: String? = null,
    val locomotiveNumber: String? = null,
    val locomotiveType: String? = null,
    /** IOH or TOH - the backend's own `schedule_variant`, rendered verbatim (task brief item 8:
     * never "MAJOR IOH", never a manual picker). */
    val scheduleVariant: String? = null,
    /** The calling technician's own section for this visit - every Major work item below is
     * implicitly scoped to it (the item DTOs themselves carry no section_id; the response has
     * exactly one). Required to open the reused dynamic ChecksheetScreen's `{sectionId}` route
     * segment. */
    val sectionId: Int? = null,
    val majorStatus: String? = null,
    /** Pattern A. */
    val equipmentItems: List<MajorEquipmentTemplateItem> = emptyList(),
    /** Pattern C. */
    val choiceItems: List<MajorEquipmentChoiceItem> = emptyList(),
    /** Pattern B. */
    val directItem: MajorDirectChecksheetItem? = null,
    /**
     * "tpl=<templateId>|eq=<equipmentId>|mt=<maintenanceType>" for every Major work item this
     * technician has an unsent LOCAL draft for on this device (task brief item 11). Purely
     * presentational - a "Pending" marker only, never a backend status stand-in (item 10:
     * `existing_checksheet_id` comes from the server and is never inferred from local drafts).
     */
    val pendingLocalDraftKeys: Set<String> = emptySet()
) {
    fun hasLocalDraft(templateId: Int, equipmentId: Int?, maintenanceType: String?): Boolean =
        majorDraftKey(templateId, equipmentId, maintenanceType) in pendingLocalDraftKeys

    /** True once the backend has actually reached a decision (a successful, non-403 response). */
    private val hasLoaded: Boolean
        get() = !isLoading && errorMessage == null && forbiddenMessage == null

    val isNotConfiguredForTechnology: Boolean
        get() = hasLoaded && configured && majorStatus == MajorStatus.NOT_CONFIGURED

    val isAmbiguous: Boolean
        get() = hasLoaded && configured && majorStatus == MajorStatus.AMBIGUOUS_CONFIGURATION

    /** Any of the three patterns actually resolved to something openable. */
    val hasWork: Boolean
        get() = equipmentItems.isNotEmpty() || choiceItems.isNotEmpty() || directItem != null

    /**
     * Defensive-only branch: `configured=true`, `majorStatus` reads "OK" (or some future value
     * this client doesn't recognise yet), but every item field is empty. Per the task brief this
     * must never read as a blank equipment list = success - it renders as an honest, distinct
     * message rather than an empty workspace.
     */
    val isUnexpectedlyEmpty: Boolean
        get() = hasLoaded && configured && !isNotConfiguredForTechnology && !isAmbiguous && !hasWork
}

/**
 * Stable identity of one Major work item on this device for local-draft "Pending" detection - see
 * [MajorScheduleUiState.hasLocalDraft]. Deliberately not reusing Minor's "<stage>:<templateId>"
 * format: Major has no workflow stage, and a template can legitimately repeat across different
 * equipment/maintenance-type combinations (Pattern C), which the stage-only key could not
 * distinguish.
 */
fun majorDraftKey(templateId: Int, equipmentId: Int?, maintenanceType: String?): String =
    "tpl=$templateId|eq=${equipmentId ?: ""}|mt=${maintenanceType ?: ""}"
