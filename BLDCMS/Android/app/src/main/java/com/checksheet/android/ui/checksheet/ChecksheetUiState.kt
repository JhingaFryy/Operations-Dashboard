package com.checksheet.android.ui.checksheet

import com.checksheet.android.data.model.ChecksheetFieldValueDetail
import com.checksheet.android.data.model.ChecksheetTemplate
import com.checksheet.android.domain.workflow.ChecksheetStatus

data class ChecksheetUiState(
    val loading: Boolean = true,
    val template: ChecksheetTemplate? = null,
    val formState: FormState = FormState(),
    val errorMessage: String? = null,
    val checksheetId: Int? = null,
    val isSubmitting: Boolean = false,
    val submitSuccess: Boolean = false,
    /** The successful submission was accepted provisionally (Test After before maintenance was complete). */
    val submittedProvisionally: Boolean = false,
    val submitError: String? = null,
    /**
     * The server refused the submission because this requirement was already submitted for this
     * shed visit by someone else (checksheet work is shared within a visit). The form stays on
     * screen with [submitError] explaining it; the work list refreshes itself when the technician
     * goes back, so the item will be gone rather than tappable again.
     */
    val workNoLongerAvailable: Boolean = false,
    // Module 29.5: multi-page templates - 1-indexed, matching TemplateField.pageNumber.
    val currentPage: Int = 1,
    // Minor Schedule workflow (Test Before / Schedule Inspection / Test After) - populated only
    // when this screen was opened against an *existing* checksheet (reopening a DRAFT/REJECTED
    // row, or viewing a SUBMITTED/UNDER_REVIEW/APPROVED one read-only). Null for a brand-new
    // checksheet that hasn't been created on the backend yet, exactly like [checksheetId].
    val checksheetStatus: String? = null,
    val rejectionReason: String? = null,
    // The workflow stage this screen was opened for, if any - drives whether the Test Before
    // comparison section is shown at all (only ever for TEST_AFTER). Null for every checksheet
    // outside the Minor Schedule workflow.
    val workflowStageType: String? = null,
    val isLoadingComparison: Boolean = false,
    // The Test Before checksheet's own field values, fetched fresh from the server (never from a
    // stale local cache) whenever this screen is showing a TEST_AFTER checksheet - see
    // ChecksheetViewModel.loadTbReferenceValuesIfApplicable(). The screen joins these against the
    // *live* Test After form state (formState.values, via
    // com.checksheet.android.domain.workflow.buildTbTaComparisonRows) at render time, rather than
    // this ViewModel pre-joining a snapshot - so the Test Before column always reflects the latest
    // server read while the Test After column always reflects whatever the technician is currently
    // typing. Empty for every checksheet outside the Minor Schedule Test After context.
    val tbReferenceValues: List<ChecksheetFieldValueDetail> = emptyList(),
    val comparisonUnavailableReason: String? = null,

    // --- Local (unsent) draft: a purely client-side "did the technician finish typing" flag. ---
    // Deliberately NOT named after ChecksheetStatus.DRAFT: this has nothing to do with the backend
    // lifecycle. It only says "this device is holding values that have not been submitted".
    val hasLocalDraft: Boolean = false,

    // --- Bookings (TEST_BEFORE / TEST_AFTER checksheets only) ---
    // Decided in ChecksheetViewModel from the authoritative checksheet-type nav args via
    // com.checksheet.android.domain.workflow.isBookingEligible - never from template name text.
    // False for Minor SCHEDULE_INSPECTION (the IA/IB/IC inspection checksheets) and for every Major
    // IOH/TOH checksheet, which carries no schedule family or stage at all.
    val isBookingEligible: Boolean = false,

    /**
     * The number of bookings currently staged locally against THIS checksheet's draft and not yet
     * sent. Read straight from Room (StagedBookingStore.listForDraft) - never a cached guess and
     * never incremented optimistically. Drives the "Bookings (N)" summary and the stronger
     * Discard Draft warning.
     */
    val stagedBookingCount: Int = 0,

    /**
     * Set after a successful checksheet submission, once the staged-booking dispatch pass has run.
     * Honest copy from BookingDispatchSummary.message() - e.g. "Checksheet submitted. 2 booking(s)
     * still pending synchronization." Never claims a booking reached the Dashboard.
     */
    val bookingDispatchMessage: String? = null,

    /** True while a manual resend of pending bookings (already-submitted checksheet) is running. */
    val isSendingPendingBookings: Boolean = false,

    /** The owning local draft's composite key, once resolvable. Handed to the Booking destination. */
    val draftKey: String? = null,

    // Context echoed from the nav args so the screen can hand it to the Booking destination without
    // re-deriving anything. Read-only mirrors; nothing here is a decision.
    val scheduleFamily: String? = null,
    val scheduleVariant: String? = null,
    val shedVisitId: Int? = null,
    val locomotiveId: Int? = null,
    val sectionId: Int? = null,
    val equipmentId: Int? = null,
    val templateId: Int? = null,

    // --- Minor Schedule combined Test Before + Test After PDF (Priority 7) ---
    // Only ever meaningful once a Test After checksheet exists and is read-only (i.e. the pair is
    // complete enough for the backend's combined-PDF endpoint to make sense) - see
    // ChecksheetViewModel.viewCombinedPdf/downloadCombinedPdf and [isCombinedPdfEligible] below.
    val isCombinedPdfBusy: Boolean = false,
    val combinedPdfError: String? = null,
    val combinedPdfDownloaded: Boolean = false
) {
    val totalPages: Int
        get() = template?.fields?.maxOfOrNull { it.pageNumber } ?: 1

    /**
     * A checksheet that has never been saved yet (no [checksheetId]) is always editable - it does
     * not have a backend status yet, so it behaves like an implicit DRAFT. Once a status is known,
     * the backend's own editability rule applies: DRAFT/REJECTED editable, everything else
     * read-only (task brief item 8).
     */
    val isReadOnly: Boolean
        get() = checksheetId != null && ChecksheetStatus.isReadOnly(checksheetStatus)

    /**
     * "TA exists" (task brief Priority 7): the combined TB+TA PDF only makes sense once this
     * screen's own Test After checksheet has actually reached the backend and is no longer being
     * edited. The single-checksheet PDF (ChecksheetDetailViewModel/HistoryViewModel) remains the
     * only PDF action everywhere else, unchanged.
     */
    val isCombinedPdfEligible: Boolean
        get() = workflowStageType == com.checksheet.android.domain.workflow.WorkflowStageType.TEST_AFTER &&
            shedVisitId != null &&
            isReadOnly
}
