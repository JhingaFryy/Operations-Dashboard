package com.checksheet.android.ui.schedule

import com.checksheet.android.data.model.ActiveShedVisit

/**
 * State for the Active Shed Locomotives list (the single entry point into
 * [com.checksheet.android.ui.minorschedule.MinorScheduleWorkspaceScreen]). A sealed type so
 * "legitimately zero active visits" ([Loaded] with an empty list, rendered as
 * [com.checksheet.android.ui.components.EmptyState]) can never collapse into the same branch as
 * "the request to Operations Dashboard failed" ([Error], rendered as
 * [com.checksheet.android.ui.components.ErrorState] with retry) - see the task brief's explicit
 * requirement that these stay visually/structurally distinct.
 *
 * Deliberately no client-side "Forbidden" / section-gated branch here (a previous version of this
 * screen compared the technician's own section against a SHIFT-only allowlist before even calling
 * the API - that was Android reconstructing server authorization, which the task brief explicitly
 * rules out now that the checksheet work queue is section-aware for every section, not just SHIFT).
 * "Active shed locomotives" is common operational context available to every authenticated
 * technician (see backend/app/api/shed_visit.py's own docstring); which checksheets a technician
 * may open for a selected visit is decided per-visit by GET /shed-visits/{id}/checksheet-work, and
 * a downstream 403/not-configured there is a work-queue state
 * ([com.checksheet.android.ui.minorschedule.MinorScheduleUiState]), never surfaced as a failure to
 * load this list (task brief item 6).
 */
sealed interface ScheduleSelectionUiState {
    data object Loading : ScheduleSelectionUiState
    data class Loaded(val visits: List<ActiveShedVisit>) : ScheduleSelectionUiState
    data class Error(val message: String) : ScheduleSelectionUiState
}

/**
 * Everything [com.checksheet.android.MainActivity]'s nav graph needs to navigate straight into
 * the checksheet work-queue route - all of it sourced from the selected [ActiveShedVisit] (never
 * fabricated), plus [locomotiveId] resolved from BL-DCMS's own locomotive master by loco_number
 * (that route's one argument the active-shed response itself does not carry).
 *
 * [technology] and [scheduleVariant] are nullable and carried only as an initial display fallback
 * (see [com.checksheet.android.ui.minorschedule.MinorScheduleViewModel]) - the work-queue endpoint
 * itself derives both server-side from the shed visit, so a visit missing either (e.g. a MAJOR
 * schedule, which has no IA/IB/IC variant) is still selectable: it simply renders an honest
 * `configured=false` from the server rather than being blocked from opening at all (task brief item
 * 11 - MAJOR/TI/GC must be rendered honestly, never silently hidden from selection).
 */
data class MinorScheduleNavArgs(
    val locomotiveId: Int,
    val technology: String?,
    val shedVisitId: Int,
    val scheduleVariant: String?,
    val locomotiveNumber: String,
    val locomotiveType: String?
)

/**
 * Same shape as [MinorScheduleNavArgs], sourced the same way (the selected [ActiveShedVisit] plus
 * the locally resolved locomotive id) but kept as a SEPARATE type rather than reused, since it
 * feeds a completely different destination
 * ([com.checksheet.android.ui.majorschedule.MajorScheduleWorkspaceScreen]) reached only when
 * [ActiveShedVisit.scheduleFamily] is MAJOR (see
 * [com.checksheet.android.ui.schedule.ScheduleSelectionViewModel.onVisitSelected] - task brief item
 * 2's family dispatch). [scheduleVariant] here is IOH/TOH.
 */
data class MajorScheduleNavArgs(
    val locomotiveId: Int,
    val technology: String?,
    val shedVisitId: Int,
    val scheduleVariant: String?,
    val locomotiveNumber: String,
    val locomotiveType: String?
)
