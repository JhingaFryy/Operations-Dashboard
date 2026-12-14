package com.checksheet.android.ui.checksheet

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.checksheet.android.data.model.ChecksheetDetail
import com.checksheet.android.data.model.ChecksheetFieldValue
import com.checksheet.android.domain.booking.BookingDispatchClient
import com.checksheet.android.domain.booking.BookingDispatchSummary
import com.checksheet.android.domain.booking.StagedBookingStore
import com.checksheet.android.domain.booking.StagedBookingSyncState
import com.checksheet.android.domain.booking.dispatchStagedBookings
import com.checksheet.android.domain.draft.ChecksheetDraftContext
import com.checksheet.android.domain.draft.ChecksheetDraftStore
import com.checksheet.android.domain.draft.CurrentEmployeeProvider
import com.checksheet.android.domain.draft.LocalChecksheetDraft
import com.checksheet.android.domain.repository.ChecksheetRepository
import com.checksheet.android.domain.repository.ChecksheetTemplateRepository
import com.checksheet.android.domain.workflow.ChecksheetStatus
import com.checksheet.android.domain.workflow.MISSING_SECTION_REASON
import com.checksheet.android.domain.workflow.WorkflowStageType
import com.checksheet.android.domain.workflow.buildTbTaComparisonRows
import com.checksheet.android.domain.workflow.isBookingEligible
import com.checksheet.android.util.PdfLauncher
import android.content.ActivityNotFoundException
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import com.checksheet.android.domain.checksheet.ChecksheetSubmitError
import com.checksheet.android.domain.checksheet.restrictedToOwnFields
import com.checksheet.android.domain.checksheet.withOptionsFor
import kotlinx.serialization.json.Json
import retrofit2.HttpException
import java.io.IOException
import javax.inject.Inject

/** Autosave debounce - see [scheduleDraftAutosave]. */
private const val DRAFT_AUTOSAVE_DEBOUNCE_MS = 400L

@HiltViewModel
class ChecksheetViewModel @Inject constructor(
    private val checksheetTemplateRepository: ChecksheetTemplateRepository,
    private val checksheetRepository: ChecksheetRepository,
    private val draftStore: ChecksheetDraftStore,
    private val stagedBookingStore: StagedBookingStore,
    /** Sends staged Test Before / Test After bookings to BL-DCMS after submission (idempotent). */
    private val bookingDispatchClient: BookingDispatchClient,
    private val currentEmployeeProvider: CurrentEmployeeProvider,
    private val pdfLauncher: PdfLauncher,
    savedStateHandle: SavedStateHandle
) : ViewModel() {

    /** Reads BL-DCMS's structured 409 error bodies. Lenient on purpose: an error body is parsed
     * for a message, never validated as a contract. */
    private val conflictJson = Json { ignoreUnknownKeys = true }

    private val templateId: Int? = savedStateHandle.get<String>("templateId")?.toIntOrNull()

    // Not yet threaded through navigation by any module (ChecksheetScreen itself isn't wired into
    // MainActivity's nav graph yet - see Module 12's summary). Sourced the same way as templateId,
    // ready for a future module's navigation wiring; submitChecksheet() fails gracefully if absent.
    private val locomotiveId: Int? = savedStateHandle.get<String>("locomotiveId")?.toIntOrNull()
    private val sectionId: Int? = savedStateHandle.get<String>("sectionId")?.toIntOrNull()
    private val equipmentId: Int? = savedStateHandle.get<String>("equipmentId")?.toIntOrNull()

    // Module 29.8: the nav route always supplies this (see MainActivity's
    // "checksheet/.../{workType}" route - for the work-queue flow it is populated with the
    // schedule variant, e.g. IA/IB/IC), so there is no default/fallback here anymore; a missing
    // value fails submission explicitly via the same "Unable to submit checksheet" guard as a
    // missing locomotive/section/equipment.
    private var workType: String? = savedStateHandle.get<String>("workType")?.takeIf { it.isNotBlank() }

    // Module 32: optional checksheet-level metadata (null for every equipment other than
    // Traction Motor) - sourced the same way workType already is, from the nav route's
    // query-style args (see MainActivity's "checksheet/...?tmNumber=...&maintenanceType=..." route).
    private val tractionMotorNumber: String? = savedStateHandle.get<String>("tmNumber")?.takeIf { it.isNotBlank() }
    private val maintenanceType: String? = savedStateHandle.get<String>("maintenanceType")?.takeIf { it.isNotBlank() }

    // Minor Schedule workflow (Test Before / Schedule Inspection / Test After - task brief). When
    // [existingChecksheetId] is present, this screen reopens that exact backend row (a DRAFT or
    // REJECTED checksheet the technician already started, or a SUBMITTED/UNDER_REVIEW/APPROVED one
    // being viewed read-only) instead of creating a new one - see loadTemplate() below. The visit
    // metadata (shedVisitId/scheduleFamily/scheduleVariant/workflowStageType) is only ever supplied
    // by com.checksheet.android.ui.minorschedule.MinorScheduleViewModel's navigation; every other
    // caller of this screen leaves all of these null, producing a legacy (non-integrated)
    // checksheet exactly as before this workflow existed.
    private val existingChecksheetId: Int? = savedStateHandle.get<String>("checksheetId")?.toIntOrNull()
    private val shedVisitId: Int? = savedStateHandle.get<String>("shedVisitId")?.toIntOrNull()
    private val scheduleFamily: String? = savedStateHandle.get<String>("scheduleFamily")?.takeIf { it.isNotBlank() }
    private val scheduleVariant: String? = savedStateHandle.get<String>("scheduleVariant")?.takeIf { it.isNotBlank() }

    /**
     * The visit locomotive's model, from the work queue that already knew it (no extra request).
     *
     * Used for ONE thing: scoping answer options the server has marked as model-specific, so the
     * technician is not offered an answer the server would refuse. Null whenever the screen was
     * opened from a path that does not know the model - every printed option is then offered and
     * the server decides, which is the same outcome as before this existed.
     */
    private val locomotiveType: String? = savedStateHandle.get<String>("locomotiveType")?.takeIf { it.isNotBlank() }
    private val workflowStageType: String? = savedStateHandle.get<String>("workflowStageType")?.takeIf { it.isNotBlank() }

    private val formStateManager = FormStateManager()

    private val _uiState = MutableStateFlow(
        ChecksheetUiState(
            checksheetId = existingChecksheetId,
            workflowStageType = workflowStageType,
            // Add Booking eligibility is decided once, from the authoritative nav args, and never
            // from template name text - see MinorScheduleWorkflow.isBookingEligible.
            isBookingEligible = isBookingEligible(scheduleFamily, workflowStageType),
            scheduleFamily = scheduleFamily,
            scheduleVariant = scheduleVariant,
            shedVisitId = shedVisitId,
            locomotiveId = locomotiveId,
            sectionId = sectionId,
            equipmentId = equipmentId,
            templateId = templateId
        )
    )
    val uiState: StateFlow<ChecksheetUiState> = _uiState.asStateFlow()

    private var loadJob: Job? = null
    private var submitJob: Job? = null
    private var autosaveJob: Job? = null
    private var combinedPdfJob: Job? = null

    /**
     * Resolved once (after the first successful employee lookup) and reused. Null means local
     * drafts are simply not used for this session - never a fallback to an unscoped draft row.
     */
    private var employeeId: String? = null

    init {
        loadTemplate()
    }

    // --- Local (unsent) draft persistence -------------------------------------------------------
    //
    // Purely a client-side "did the technician finish typing" concern. It never carries a status,
    // is never sent to the backend, and never participates in any workflow decision: a local draft
    // existing cannot make a read-only checksheet editable (every write path below is gated on
    // isReadOnly), cannot affect Test After unlock, Shed Out, or stage reconciliation.

    private suspend fun draftContext(): ChecksheetDraftContext? {
        val tmplId = templateId ?: return null
        val employee = employeeId ?: currentEmployeeProvider.currentEmployeeId()?.also { employeeId = it }
            ?: return null
        return ChecksheetDraftContext(
            employeeId = employee,
            templateId = tmplId,
            locomotiveId = locomotiveId,
            sectionId = sectionId,
            equipmentId = equipmentId,
            workType = workType,
            tractionMotorNumber = tractionMotorNumber,
            maintenanceType = maintenanceType,
            shedVisitId = shedVisitId,
            scheduleFamily = scheduleFamily,
            scheduleVariant = scheduleVariant,
            workflowStageType = workflowStageType
        )
    }

    /**
     * Writes the current form values to the local draft store. A read-only checksheet
     * (SUBMITTED/UNDER_REVIEW/APPROVED) has nothing unfinished to preserve, so no draft row is ever
     * created for one.
     */
    private suspend fun persistDraft() {
        if (_uiState.value.isReadOnly) return
        val context = draftContext() ?: return
        try {
            draftStore.save(
                LocalChecksheetDraft(
                    context = context,
                    values = formStateManager.state.value.values,
                    templateName = _uiState.value.template?.templateName,
                    checksheetId = _uiState.value.checksheetId,
                    updatedAtMillis = System.currentTimeMillis()
                )
            )
            // draftKey is published so the screen can hand the Booking destination the *exact* key
            // this draft was written under, rather than the Booking screen recomposing it from a
            // partially-forwarded set of nav args and risking a one-component mismatch.
            _uiState.value = _uiState.value.copy(hasLocalDraft = true, draftKey = context.draftKey)
        } catch (e: Exception) {
            // A failed local write must never break the form the technician is filling in.
        }
    }

    /** Debounced so a keystroke never triggers a disk write; the write itself is off the main thread. */
    private fun scheduleDraftAutosave() {
        if (_uiState.value.isReadOnly) return
        autosaveJob?.cancel()
        autosaveJob = viewModelScope.launch {
            delay(DRAFT_AUTOSAVE_DEBOUNCE_MS)
            persistDraft()
        }
    }

    /**
     * Ensures the very latest form state is written before the screen goes away (Previous/Back, Add
     * Booking, Home, any other destination). The pending debounce is cancelled and the write is
     * awaited, then [onPersisted] runs - so the navigation happens after the row is on disk, without
     * ever blocking the main thread.
     */
    fun persistDraftThen(onPersisted: () -> Unit) {
        autosaveJob?.cancel()
        viewModelScope.launch {
            persistDraft()
            onPersisted()
        }
    }

    // --- Locally staged bookings ----------------------------------------------------------------
    //
    // Staged bookings belong to the draft, not to the server. They are created on the Booking
    // screen with zero network traffic, live in the same Room database as the draft, and are only
    // ever handed to a dispatcher AFTER the checksheet itself reaches SUBMITTED.

    /**
     * Re-reads this draft's staged bookings from Room and republishes the count.
     *
     * Called on load (resume) and every time the screen comes back to the foreground - notably when
     * the technician returns from the Booking screen, so "Bookings (N)" always reflects actual rows.
     */
    fun refreshStagedBookings() {
        viewModelScope.launch {
            val context = draftContext() ?: return@launch
            val count = try {
                stagedBookingStore.listForDraft(context.employeeId, context.draftKey)
                    .count { it.syncState != StagedBookingSyncState.SENT }
            } catch (e: Exception) {
                return@launch
            }
            _uiState.value = _uiState.value.copy(draftKey = context.draftKey, stagedBookingCount = count)
        }
    }

    /**
     * Explicit, user-initiated, dialog-confirmed deletion of ONLY this checksheet's local draft row
     * **and its unsent staged bookings** (brief Part N) - the two are one unit of unsent work.
     *
     * A staged booking already in [StagedBookingSyncState.SENT] is deliberately NOT deleted: the
     * backend acknowledged it, and silently erasing the only local record of a server-confirmed
     * booking would destroy history. The DAO's `sync_state <> 'SENT'` clause enforces that in SQL.
     *
     * Never deletes a backend DRAFT/REJECTED checksheet, never touches another draft, and leaves the
     * screen usable so a fresh form can be filled in immediately afterwards.
     */
    fun discardLocalDraft() {
        viewModelScope.launch {
            autosaveJob?.cancel()
            val context = draftContext() ?: return@launch
            try {
                draftStore.delete(context.employeeId, context.draftKey)
            } catch (e: Exception) {
                // Nothing user-facing to do; the draft simply remains.
            }
            try {
                stagedBookingStore.deleteUnsentForDraft(context.employeeId, context.draftKey)
            } catch (e: Exception) {
                // Non-fatal: the bookings simply remain, which is the safe direction.
            }
            _uiState.value = _uiState.value.copy(hasLocalDraft = false)
            refreshStagedBookings()
        }
    }

    private suspend fun deleteLocalDraftAfterSuccessfulSubmit() {
        val context = draftContext() ?: return
        try {
            draftStore.delete(context.employeeId, context.draftKey)
        } catch (e: Exception) {
            // Non-fatal: the checksheet is submitted either way.
        }
        _uiState.value = _uiState.value.copy(hasLocalDraft = false)
    }

    /**
     * Step (4)-(7) of the submission orchestration, run **only** after the checksheet has actually
     * reached SUBMITTED. Loads every not-yet-sent staged booking for this exact draft key and hands
     * them to [dispatchStagedBookings], which owns the SENDING/SENT/FAILED state machine and
     * persists every transition. Each booking is sent to BL-DCMS POST /bookings with [checksheetId]
     * (Test Before / Test After only - BL-DCMS re-checks stage, status and ownership), and Operations
     * Dashboard - not this app - routes it to sections.
     *
     * Staged bookings are deliberately NOT deleted on submit - an undelivered booking exists nowhere
     * else. A SENT row is never re-sent; any other row is safe to resend because its localBookingId
     * is the client_booking_id idempotency key.
     */
    private suspend fun dispatchStagedBookingsAfterSubmit(checksheetId: Int): BookingDispatchSummary {
        val context = draftContext() ?: return BookingDispatchSummary()
        val staged = try {
            stagedBookingStore.listForDraft(context.employeeId, context.draftKey)
        } catch (e: Exception) {
            return BookingDispatchSummary()
        }
        if (staged.isEmpty()) return BookingDispatchSummary()

        return dispatchStagedBookings(
            bookings = staged,
            checksheetId = checksheetId,
            client = bookingDispatchClient,
            nowMillis = System.currentTimeMillis(),
            persist = { updated ->
                try {
                    stagedBookingStore.upsert(updated)
                } catch (e: Exception) {
                    // A failed local write cannot un-send anything; the in-memory pass continues.
                }
            }
        )
    }

    /**
     * Manual resend of bookings still pending for an ALREADY-SUBMITTED Test Before / Test After
     * checksheet (e.g. the network dropped during submission). Idempotent server-side, never
     * automatic, and never offered for a draft (whose bookings go out with its submission) or for a
     * checksheet type that cannot raise bookings.
     */
    fun sendPendingBookings() {
        val state = _uiState.value
        val checksheetId = state.checksheetId ?: return
        if (!state.isBookingEligible || !state.isReadOnly || state.isSendingPendingBookings) return
        viewModelScope.launch {
            _uiState.value = _uiState.value.copy(isSendingPendingBookings = true)
            val summary = dispatchStagedBookingsAfterSubmit(checksheetId)
            _uiState.value = _uiState.value.copy(
                isSendingPendingBookings = false,
                bookingDispatchMessage = summary.message(),
                stagedBookingCount = summary.pending
            )
        }
    }

    fun retry() {
        loadTemplate()
    }

    fun nextPage() {
        val state = _uiState.value
        _uiState.value = state.copy(currentPage = (state.currentPage + 1).coerceAtMost(state.totalPages))
    }

    fun previousPage() {
        val state = _uiState.value
        _uiState.value = state.copy(currentPage = (state.currentPage - 1).coerceAtLeast(1))
    }

    fun goToPage(page: Int) {
        val state = _uiState.value
        _uiState.value = state.copy(currentPage = page.coerceIn(1, state.totalPages))
    }

    fun onFieldValueChanged(fieldId: Int, value: String) {
        // Task brief item 8: SUBMITTED/UNDER_REVIEW/APPROVED are immutable. This screen also stops
        // rendering editable inputs once read-only (see ChecksheetScreen), but the guard lives here
        // too so a stray callback can never mutate a read-only checksheet's in-memory form state.
        if (_uiState.value.isReadOnly) return
        // Only a field of the loaded template can ever hold a value (nothing else is rendered, and
        // nothing else may be validated, autosaved or submitted with this checksheet).
        if (_uiState.value.template?.fields?.none { it.id == fieldId } != false) return
        formStateManager.setValue(fieldId, value)
        revalidate()
        scheduleDraftAutosave()
    }

    /** Re-runs validation against the current template and returns whether the form is fully valid. */
    fun validate(): Boolean {
        val fields = _uiState.value.template?.fields ?: return false
        val isValid = formStateManager.validate(fields)
        syncFormState()
        return isValid
    }

    /**
     * Runs full validation and, if anything is invalid, marks every invalid field as "modified" so
     * DynamicFieldRenderer shows its error text even for fields the technician never touched - this is
     * the explicit highlight-on-submit-attempt behavior; live-typing validation deliberately does not
     * do this (see revalidate()), so a pristine required field doesn't show an error before it's due to.
     * Returns true only when the form is fully valid and safe to proceed to the confirmation dialog.
     */
    fun validateForSubmit(): Boolean {
        val fields = _uiState.value.template?.fields ?: return false
        val isValid = formStateManager.validate(fields)
        if (!isValid) {
            formStateManager.touchAll(formStateManager.state.value.errors.keys)
        }
        syncFormState()
        return isValid
    }

    /**
     * Submits the checksheet in a single user-facing action - there is no separate "save as draft"
     * step exposed anywhere in the app. If the header row hasn't been created on the backend yet,
     * it's created here first (the backend's status machine requires every row to start as DRAFT
     * before it can transition to SUBMITTED), then immediately moved to SUBMITTED, back-to-back,
     * so the app never leaves a checksheet sitting in Draft status for the user to return to.
     * Callers must have already confirmed via validateForSubmit() returning true (the confirmation
     * dialog only opens in that case), but this re-checks defensively rather than trusting stale state.
     */
    fun submitChecksheet() {
        if (_uiState.value.isSubmitting || _uiState.value.submitSuccess) return
        if (_uiState.value.isReadOnly) return

        if (formStateManager.state.value.errors.isNotEmpty()) {
            _uiState.value = _uiState.value.copy(submitError = "Please complete all mandatory fields.")
            return
        }

        val effectiveWorkType = workType

        submitJob?.cancel()
        submitJob = viewModelScope.launch {
            _uiState.value = _uiState.value.copy(isSubmitting = true, submitError = null)

            try {
                var id = _uiState.value.checksheetId
                if (id == null) {
                    val loco = locomotiveId
                    val section = sectionId
                    // Module 36: null for an equipment-less section (e.g. M6-HR) - not part of the
                    // required-fields guard below, unlike locomotive/section/template/workType.
                    val equipment = equipmentId
                    val tmplId = templateId

                    // Contract hardening: a missing section must never be turned into a fabricated
                    // section id. POST /checksheet/ is simply not called, and the technician gets
                    // the same explanation the Minor Schedule workspace already gives for a
                    // section-less applicability row (MISSING_SECTION_REASON). Nothing the
                    // technician has typed is touched - formStateManager is left exactly as it is,
                    // so the form is still there behind the error.
                    if (section == null) {
                        _uiState.value = _uiState.value.copy(
                            isSubmitting = false,
                            submitError = MISSING_SECTION_REASON
                        )
                        return@launch
                    }

                    if (tmplId == null || loco == null || effectiveWorkType == null) {
                        _uiState.value = _uiState.value.copy(
                            isSubmitting = false,
                            submitError = "The checksheet is missing its locomotive, template or schedule. Return to the work list and reopen it; your draft is retained."
                        )
                        return@launch
                    }

                    val values = formStateManager.state.value.values.map { (fieldId, value) ->
                        ChecksheetFieldValue(fieldId = fieldId, value = value)
                    }
                    val created = checksheetRepository.saveDraft(
                        checksheetId = null,
                        locomotiveId = loco,
                        sectionId = section,
                        equipmentId = equipment,
                        templateId = tmplId,
                        workType = effectiveWorkType,
                        tractionMotorNumber = tractionMotorNumber,
                        maintenanceType = maintenanceType,
                        shedVisitId = shedVisitId,
                        scheduleFamily = scheduleFamily,
                        scheduleVariant = scheduleVariant,
                        workflowStageType = workflowStageType,
                        values = values
                    )
                    id = created.id
                    _uiState.value = _uiState.value.copy(checksheetId = id)
                } else {
                    // Reopened an existing DRAFT/REJECTED checksheet (task brief items 3/9) - its
                    // row already exists, but any edits made in *this* session since it was loaded
                    // have only ever touched formStateManager's in-memory state, never the backend.
                    // Persist them via the same update path saveDraft() already uses for an
                    // in-progress edit, before flipping status to SUBMITTED below - otherwise a
                    // resubmission would silently revert to whatever values the checksheet had
                    // when it was rejected.
                    val values = formStateManager.state.value.values.map { (fieldId, value) ->
                        ChecksheetFieldValue(fieldId = fieldId, value = value)
                    }
                    // PUT /checksheet/{id} carries only `values` - it never carried section_id,
                    // locomotive_id or template_id, so the placeholder `?: 0` arguments this call
                    // used to pass were discarded by ChecksheetRepositoryImpl before the request was
                    // ever built. They are gone: no fabricated identifier is constructed anywhere on
                    // this path now. The request that goes out is byte-for-byte the one that went
                    // out before.
                    checksheetRepository.updateChecksheetValues(id, values)
                }

                if (effectiveWorkType == null) {
                    _uiState.value = _uiState.value.copy(isSubmitting = false, submitError = "The schedule type is missing. Return to the work list and reopen this checksheet.")
                    return@launch
                }

                val submitted = checksheetRepository.submitChecksheet(id, effectiveWorkType)

                // Step (4)-(5): ONLY now that SUBMITTED has succeeded are staged bookings even
                // looked at. Every failure path below returns before reaching this line, so a
                // failed checksheet submission dispatches exactly zero bookings (brief Part K).
                // The checksheet's own transaction is already complete and stays SUBMITTED
                // regardless of what happens to the bookings (brief Part L).
                val dispatchSummary = dispatchStagedBookingsAfterSubmit(id)

                // Only now - POST/PUT and the status transition to SUBMITTED have ALL succeeded -
                // is the local draft removed. Every failure path below keeps it (and keeps the
                // typed values in formStateManager) so the technician can retry without re-entry.
                // Staged bookings are deliberately NOT removed here: an undelivered booking exists
                // nowhere else, so it stays on the device until it is genuinely sent.
                autosaveJob?.cancel()
                deleteLocalDraftAfterSuccessfulSubmit()
                formStateManager.clear()
                _uiState.value = _uiState.value.copy(
                    isSubmitting = false,
                    submitSuccess = true,
                    submittedProvisionally = submitted.taSubmissionProvisional,
                    formState = formStateManager.state.value,
                    bookingDispatchMessage = dispatchSummary.message(),
                    stagedBookingCount = dispatchSummary.pending
                )
            } catch (e: HttpException) {
                // Shared work: another technician may have submitted this very checksheet while
                // this one was being filled. The server refuses the duplicate; the technician is
                // told exactly that, in the server's own words, instead of "Unable to submit" -
                // and the work list re-reads itself when they go back (LifecycleResumeEffect on
                // the workspace screen), so the item is gone rather than tappable again.
                // 409 keeps its existing meaning (shared work already taken); 400 and 422 are now
                // explained too - wrong locomotive model, a template that is not this equipment's,
                // values for another template's fields, an unconfigured combination, a locked
                // stage. ChecksheetSubmitError only ever shows the server's own structured text or
                // a rewritten known refusal, so nothing internal can reach the screen.
                val refusal = ChecksheetSubmitError.from(e, conflictJson)
                if (refusal?.code == "CHECKSHEET_ALREADY_EXISTS" && refusal.existingChecksheetId != null) {
                    val existing = runCatching {
                        checksheetRepository.getChecksheetDetail(refusal.existingChecksheetId)
                    }.getOrNull()
                    if (existing != null && existing.status in setOf("DRAFT", "REJECTED") &&
                        existing.templateId == templateId && existing.locomotiveId == locomotiveId &&
                        existing.sectionId == sectionId && existing.equipmentId == equipmentId &&
                        existing.maintenanceType == maintenanceType && existing.shedVisitId == shedVisitId &&
                        existing.scheduleFamily == scheduleFamily && existing.scheduleVariant == scheduleVariant &&
                        existing.workflowStageType == workflowStageType) {
                        _uiState.value = _uiState.value.copy(
                            isSubmitting = false, checksheetId = existing.id,
                            checksheetStatus = existing.status, rejectionReason = existing.rejectionReason,
                            submitError = "Your existing checksheet has been reopened. Your corrections are retained; tap Retry to submit them."
                        )
                        return@launch
                    }
                }
                _uiState.value = _uiState.value.copy(
                    isSubmitting = false,
                    submitError = refusal?.message ?: if (e.code() == 403)
                        "You do not have permission to correct this checksheet. Sign in as its original technician or contact your Supervisor."
                        else "Unable to submit checksheet (server response ${e.code()}). Your draft is retained.",
                    workNoLongerAvailable = refusal?.workNoLongerAvailable == true
                )
            } catch (e: IOException) {
                _uiState.value = _uiState.value.copy(isSubmitting = false, submitError = "Cannot reach the server. Check your connection and retry; your draft is retained.")
            } catch (e: Exception) {
                _uiState.value = _uiState.value.copy(isSubmitting = false, submitError = "Unable to submit checksheet.")
            }
        }
    }

    fun onSubmitErrorMessageShown() {
        _uiState.value = _uiState.value.copy(submitError = null)
    }

    private fun revalidate() {
        _uiState.value.template?.fields?.let { fields -> formStateManager.validate(fields) }
        syncFormState()
    }

    private fun syncFormState() {
        _uiState.value = _uiState.value.copy(formState = formStateManager.state.value)
    }

    private fun loadTemplate() {
        val id = templateId
        if (id == null) {
            _uiState.value = _uiState.value.copy(
                loading = false,
                errorMessage = "No checksheet template selected"
            )
            return
        }

        loadJob?.cancel()
        loadJob = viewModelScope.launch {
            _uiState.value = _uiState.value.copy(loading = true, errorMessage = null)

            try {
                // Exactly this template and nothing else: no section_id is sent (the server used to
                // prepend another checksheet of the section as page 1 when it was), and any field of
                // another template that still arrives is dropped before it can reach the form, the
                // pager, validation or a submission - see restrictedToOwnFields.
                val template = checksheetTemplateRepository.getTemplateForSchedule(id, null, scheduleVariant)
                    .restrictedToOwnFields(id)
                    // Model-specific answer options are scoped once, here, so the dropdown, the
                    // validator and the pager all read the same already-scoped list. A field with no
                    // model rule - which is every field outside that one M7-HR subsection - is
                    // returned untouched.
                    ?.withOptionsFor(locomotiveType)
                    ?: throw IllegalStateException("Template response does not match the requested template")

                // Minor Schedule workflow (task brief items 3/8/9): reopening an existing
                // DRAFT/REJECTED checksheet, or viewing a SUBMITTED/UNDER_REVIEW/APPROVED one
                // read-only, seeds the form with its *actual stored values* and status/rejection
                // reason - never a blank template default. A brand-new checksheet (no
                // existingChecksheetId) keeps the original template-defaults behavior.
                var status: String? = null
                var rejectionReason: String? = null
                var serverValues: Map<Int, String> = emptyMap()
                if (existingChecksheetId != null) {
                    val detail = checksheetRepository.getChecksheetDetail(existingChecksheetId)
                    if (workType.isNullOrBlank()) workType = detail.workType?.takeIf { it.isNotBlank() }
                    serverValues = detail.values.associate { it.fieldId to (it.fieldValue ?: "") }
                    formStateManager.initializeWithValues(template.fields, serverValues)
                    status = detail.status
                    rejectionReason = detail.rejectionReason
                } else {
                    formStateManager.initialize(template.fields)
                }

                // ---- Server-vs-local precedence (implemented exactly here, deliberately) ----
                //
                // The server is fetched FIRST and is authoritative for everything about the
                // checksheet's identity and lifecycle: its status (DRAFT/REJECTED/SUBMITTED/...),
                // its rejection_reason, and therefore isReadOnly. None of that is ever taken from,
                // or influenced by, the local draft.
                //
                // FIELD VALUES are the single exception: if a local draft exists for this exact
                // context, it holds edits the technician made that have not reached the server yet
                // (they left the screen, opened Booking, pressed Back, or the process died), so
                // those values win over what the server returned for the fields the draft covers.
                //
                // A read-only checksheet never restores anything: there is nothing unfinished to
                // preserve, so the server's values stand and no draft row is read or written.
                val isReadOnlyNow = existingChecksheetId != null && ChecksheetStatus.isReadOnly(status)
                var hasLocalDraft = false
                if (!isReadOnlyNow) {
                    val context = draftContext()
                    val localDraft = context?.let {
                        try {
                            draftStore.find(it.employeeId, it.draftKey)
                        } catch (e: Exception) {
                            null
                        }
                    }
                    if (localDraft != null && localDraft.values.isNotEmpty()) {
                        hasLocalDraft = true
                        formStateManager.initializeWithValues(
                            template.fields,
                            // Server values act only as the base; every field the local draft has a
                            // value for overrides it.
                            serverValues + localDraft.values
                        )
                    }
                }

                formStateManager.validate(template.fields)

                _uiState.value = _uiState.value.copy(
                    loading = false,
                    template = template,
                    formState = formStateManager.state.value,
                    errorMessage = null,
                    currentPage = 1,
                    checksheetStatus = status,
                    rejectionReason = rejectionReason,
                    hasLocalDraft = hasLocalDraft
                )

                // Resume (brief Part O): the form values above and the staged bookings below are
                // restored together, from the same draft key, so reopening a Pending checksheet
                // brings back the whole session - not just what was typed.
                refreshStagedBookings()

                if (workflowStageType == WorkflowStageType.TEST_AFTER) {
                    loadTbReferenceValues()
                }
            } catch (e: HttpException) {
                _uiState.value = _uiState.value.copy(
                    loading = false,
                    errorMessage = "Unable to load checksheet template"
                )
            } catch (e: IOException) {
                _uiState.value = _uiState.value.copy(
                    loading = false,
                    errorMessage = "Unable to load checksheet template"
                )
            } catch (e: Exception) {
                _uiState.value = _uiState.value.copy(
                    loading = false,
                    errorMessage = "Unable to load checksheet template"
                )
            }
        }
    }

    /**
     * Task brief item 6: when this screen is a Test After checksheet, fetch the corresponding
     * Test Before checksheet's values fresh from the server (GET /checksheet/ scoped to the same
     * locomotive + shed visit + TEST_BEFORE stage, then GET /checksheet/{id}) so
     * ChecksheetScreen can render them as a read-only reference column. Always a live read - never
     * served from a local cache - per the task brief's "source from live backend data" instruction.
     * If no Test Before checksheet exists yet for this visit (e.g. the technician is doing Test
     * After work out of the usual order, which the app does not block), the comparison section is
     * simply omitted with an explanatory message rather than treated as an error.
     */
    private fun loadTbReferenceValues() {
        val loco = locomotiveId
        val visit = shedVisitId
        if (loco == null || visit == null) {
            _uiState.value = _uiState.value.copy(
                comparisonUnavailableReason = "Test Before reference values are unavailable: no shed visit context for this checksheet."
            )
            return
        }

        viewModelScope.launch {
            _uiState.value = _uiState.value.copy(isLoadingComparison = true, comparisonUnavailableReason = null)
            try {
                val tbList = checksheetRepository.getChecksheets(
                    limit = 10,
                    locomotiveId = loco,
                    sectionId = sectionId,
                    equipmentId = equipmentId,
                    shedVisitId = visit,
                    workflowStageType = WorkflowStageType.TEST_BEFORE,
                    sortOrder = "desc"
                )
                val tbHeader = tbList.items.firstOrNull()
                if (tbHeader == null) {
                    _uiState.value = _uiState.value.copy(
                        isLoadingComparison = false,
                        tbReferenceValues = emptyList(),
                        comparisonUnavailableReason = "No Test Before checksheet found yet for this equipment on this visit."
                    )
                    return@launch
                }
                val tbDetail: ChecksheetDetail = checksheetRepository.getChecksheetDetail(tbHeader.id)
                _uiState.value = _uiState.value.copy(
                    isLoadingComparison = false,
                    tbReferenceValues = tbDetail.values,
                    comparisonUnavailableReason = null
                )
            } catch (e: HttpException) {
                _uiState.value = _uiState.value.copy(
                    isLoadingComparison = false,
                    comparisonUnavailableReason = "Unable to load Test Before reference values."
                )
            } catch (e: IOException) {
                _uiState.value = _uiState.value.copy(
                    isLoadingComparison = false,
                    comparisonUnavailableReason = "Unable to load Test Before reference values."
                )
            }
        }
    }

    // --- Minor Schedule combined Test Before + Test After PDF (Priority 7) ---
    //
    // Reuses PdfLauncher/ChecksheetRepository.downloadCombinedTbTaPdf exactly like the existing
    // single-checksheet PDF flow (ChecksheetDetailViewModel.viewPdf/downloadPdf) - only ever offered
    // once state.isCombinedPdfEligible is true (this screen's own TEST_AFTER checksheet exists and
    // is read-only). Never available for TEST_BEFORE/SCHEDULE_INSPECTION or Major checksheets.

    fun viewCombinedPdf() {
        val state = _uiState.value
        val visit = state.shedVisitId
        val loco = locomotiveId
        if (!state.isCombinedPdfEligible || visit == null || loco == null || state.isCombinedPdfBusy) return

        combinedPdfJob?.cancel()
        combinedPdfJob = viewModelScope.launch {
            _uiState.value = _uiState.value.copy(isCombinedPdfBusy = true, combinedPdfError = null)
            try {
                val file = pdfLauncher.resolveLocalCombinedFile(
                    shedVisitId = visit,
                    locomotiveId = loco,
                    submittedAt = null
                )
                pdfLauncher.openPdf(file)
                _uiState.value = _uiState.value.copy(isCombinedPdfBusy = false)
            } catch (e: ActivityNotFoundException) {
                _uiState.value = _uiState.value.copy(isCombinedPdfBusy = false, combinedPdfError = "No PDF viewer installed.")
            } catch (e: HttpException) {
                _uiState.value = _uiState.value.copy(isCombinedPdfBusy = false, combinedPdfError = "Unable to load the combined PDF.")
            } catch (e: IOException) {
                _uiState.value = _uiState.value.copy(isCombinedPdfBusy = false, combinedPdfError = "Network unavailable. Please try again.")
            }
        }
    }

    fun downloadCombinedPdf() {
        val state = _uiState.value
        val visit = state.shedVisitId
        val loco = locomotiveId
        if (!state.isCombinedPdfEligible || visit == null || loco == null || state.isCombinedPdfBusy) return

        combinedPdfJob?.cancel()
        combinedPdfJob = viewModelScope.launch {
            _uiState.value = _uiState.value.copy(isCombinedPdfBusy = true, combinedPdfError = null)
            try {
                pdfLauncher.resolveLocalCombinedFile(shedVisitId = visit, locomotiveId = loco, submittedAt = null)
                _uiState.value = _uiState.value.copy(isCombinedPdfBusy = false, combinedPdfDownloaded = true)
            } catch (e: HttpException) {
                _uiState.value = _uiState.value.copy(isCombinedPdfBusy = false, combinedPdfError = "Unable to download the combined PDF.")
            } catch (e: IOException) {
                _uiState.value = _uiState.value.copy(isCombinedPdfBusy = false, combinedPdfError = "Network unavailable. Please try again.")
            }
        }
    }

    fun onCombinedPdfDownloadedMessageShown() {
        _uiState.value = _uiState.value.copy(combinedPdfDownloaded = false)
    }

    fun onCombinedPdfErrorShown() {
        _uiState.value = _uiState.value.copy(combinedPdfError = null)
    }
}
