package com.checksheet.android.ui.minorschedule

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.checksheet.android.data.model.CheckAvailability
import com.checksheet.android.data.model.InspectionWorkItem
import com.checksheet.android.data.model.displayName
import com.checksheet.android.domain.repository.ShedVisitRepository
import com.checksheet.android.domain.draft.ChecksheetDraftStore
import com.checksheet.android.domain.draft.CurrentEmployeeProvider
import com.checksheet.android.domain.workflow.MinorScheduleWorkItem
import com.checksheet.android.domain.workflow.WorkItemState
import com.checksheet.android.domain.workflow.WorkflowStageType
import com.checksheet.android.domain.workflow.deriveWorkItemState
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.SerializationException
import retrofit2.HttpException
import java.io.IOException
import javax.inject.Inject

private const val HTTP_FORBIDDEN = 403

private const val NETWORK_ERROR_MESSAGE = "Unable to load checksheet work."
private const val FORBIDDEN_MESSAGE = "You are not authorized to fill checksheets for this work."
private const val NOT_CONFIGURED_FALLBACK_MESSAGE = "Checksheets for this schedule are not configured yet."

/**
 * Orchestrates the checksheet work-queue screen for one locomotive's active shed visit: a single
 * call to GET /shed-visits/{shed_visit_id}/checksheet-work (see [ShedVisitRepository]), rendered
 * exactly as the server returns it.
 *
 * This is the server-authoritative replacement for the old local-applicability-resolution +
 * [com.checksheet.android.domain.workflow.buildWorkItems] flow: Android no longer resolves
 * applicability, scopes by section, or computes Test After availability itself. Every one of those
 * decisions - which templates apply, which section owns them, whether Test After is unlocked - is
 * made server-side (see backend/app/services/checksheet_work_service.py) and this ViewModel only
 * maps the response's own fields onto the existing [MinorScheduleWorkItem] rendering model so the
 * existing UI components (StageCard/ChecksheetCard/LockedNotice) need no changes.
 */
@HiltViewModel
class MinorScheduleViewModel @Inject constructor(
    private val shedVisitRepository: ShedVisitRepository,
    private val draftStore: ChecksheetDraftStore,
    private val currentEmployeeProvider: CurrentEmployeeProvider,
    savedStateHandle: SavedStateHandle
) : ViewModel() {

    private val locomotiveId: Int? = savedStateHandle.get<String>("locomotiveId")?.toIntOrNull()
    private val shedVisitId: Int? = savedStateHandle.get<String>("shedVisitId")?.toIntOrNull()
    private val locomotiveNumber: String? = savedStateHandle.get<String>("locomotiveNumber")
    private val locomotiveType: String? = savedStateHandle.get<String>("locomotiveType")
    // technology is no longer needed to call the work-queue endpoint (the server derives it from
    // the shed visit itself) - it is read only as an initial display fallback before the first
    // response arrives; the server's own scheduleVariant then takes over.
    private val initialScheduleVariant: String? = savedStateHandle.get<String>("scheduleVariant")

    private val _uiState = MutableStateFlow(
        MinorScheduleUiState(
            locomotiveNumber = locomotiveNumber,
            locomotiveType = locomotiveType,
            scheduleVariant = initialScheduleVariant
        )
    )
    val uiState: StateFlow<MinorScheduleUiState> = _uiState.asStateFlow()

    private var loadJob: Job? = null

    init {
        loadWorkQueue()
    }

    fun retry() = loadWorkQueue()

    /**
     * Re-reads the server's work list. Called every time the screen is resumed, because another
     * technician may have submitted one of these requirements in the meantime (it must disappear)
     * or a Supervisor may have rejected one (it must come back). Never filters anything locally -
     * it simply asks the authority again.
     */
    fun refresh() = loadWorkQueue()

    private fun loadWorkQueue() {
        val visit = shedVisitId
        if (visit == null) {
            _uiState.value = _uiState.value.copy(
                isLoading = false,
                errorMessage = "Missing shed visit context for the checksheet work queue."
            )
            return
        }

        loadJob?.cancel()
        loadJob = viewModelScope.launch {
            _uiState.value = _uiState.value.copy(
                isLoading = true,
                errorMessage = null,
                forbiddenMessage = null
            )
            try {
                val response = shedVisitRepository.getChecksheetWork(visit)
                _uiState.value = _uiState.value.copy(
                    isLoading = false,
                    errorMessage = null,
                    forbiddenMessage = null,
                    configured = response.configured,
                    notConfiguredMessage = response.message ?: NOT_CONFIGURED_FALLBACK_MESSAGE,
                    locomotiveNumber = response.locoNumber,
                    scheduleVariant = response.scheduleVariant,
                    isShiftSection = response.isShiftSection,
                    // One entry per performa. The lists are authoritative; the singular
                    // test_before/test_after fields are the backend's transitional aliases for
                    // older builds and are used only if a server predating them is answering.
                    testBeforeItems = stageItems(
                        response.testBeforeItems, response.testBefore, response.sectionId),
                    testAfterItems = stageItems(
                        response.testAfterItems, response.testAfter, response.sectionId),
                    inspectionItems = response.inspectionItems.map(::toWorkItem),
                    pendingLocalDraftKeys = loadPendingLocalDraftKeys(visit)
                )
            } catch (e: HttpException) {
                _uiState.value = if (e.code() == HTTP_FORBIDDEN) {
                    _uiState.value.copy(isLoading = false, forbiddenMessage = FORBIDDEN_MESSAGE)
                } else {
                    _uiState.value.copy(isLoading = false, errorMessage = NETWORK_ERROR_MESSAGE)
                }
            } catch (e: IOException) {
                _uiState.value = _uiState.value.copy(isLoading = false, errorMessage = NETWORK_ERROR_MESSAGE)
            } catch (e: SerializationException) {
                // A 2xx response whose body doesn't match the DTO contract - the third failure mode
                // alongside HttpException (non-2xx) and IOException (transport). Deliberately not a
                // blanket catch(Exception): genuine programming errors still surface.
                _uiState.value = _uiState.value.copy(isLoading = false, errorMessage = NETWORK_ERROR_MESSAGE)
            }
        }
    }

    /**
     * Maps one TEST_BEFORE/TEST_AFTER slot onto the existing rendering model. `available == false`
     * always produces [WorkItemState.LOCKED] with the server's own [CheckAvailability.lockedReason]
     * rendered verbatim (task brief item 4/7) - this is never recomputed from a locally-seen status.
     * A null `templateId` (this stage genuinely isn't configured for the technology/schedule) still
     * produces a visible, non-openable card rather than being silently hidden, mirroring the old
     * MISSING_SECTION_REASON pattern - templateId falls back to a sentinel that can never resolve to
     * a real navigable template, since [WorkItemState.LOCKED] never has an onClick.
     */
    /**
     * One work item per performa of a stage.
     *
     * A stage carries more than one performa now (a 3_PHASE visit's Test Before is
     * Electrical/Pneumatic AND Bogie & Underframe), so the list is what this build renders. The
     * singular [alias] is the backend's transitional field, used ONLY when the list is absent -
     * i.e. when a server older than the multi-performa contract is answering - so this build keeps
     * working against either. Falling back to the alias when the list is present would hide the
     * second performa, which is exactly the defect this contract change exists to prevent.
     */
    private fun stageItems(
        items: List<CheckAvailability>,
        alias: CheckAvailability?,
        sectionId: Int?
    ): List<MinorScheduleWorkItem> {
        val source = if (items.isNotEmpty()) items else listOfNotNull(alias)
        return source.map { toWorkItem(it, sectionId = sectionId) }
    }

    private fun toWorkItem(check: CheckAvailability, sectionId: Int?): MinorScheduleWorkItem {
        val locked = !check.available || check.templateId == null
        return MinorScheduleWorkItem(
            applicabilityId = check.applicabilityId ?: -1,
            templateId = check.templateId ?: -1,
            templateName = check.templateName ?: "Checksheet",
            sectionId = sectionId,
            equipmentId = null,
            isRequired = true,
            workflowStageType = check.workflowStageType,
            state = if (locked) WorkItemState.LOCKED else deriveWorkItemState(check.existingStatus),
            existingChecksheetId = check.existingChecksheetId,
            rejectionReason = null,
            lockedReason = if (locked) (check.lockedReason ?: NOT_CONFIGURED_FALLBACK_MESSAGE) else null
        )
    }

    /**
     * Maps one Minor Inspection row onto the existing rendering model. Equipment name decision
     * (task brief's "KNOWN CONTRACT GAP"): [InspectionWorkItem] carries no `equipment_name`, only
     * `template_name` - rendered here via `templateName` alone rather than inventing a field on
     * this DTO. See the task report for the full rationale.
     */
    private fun toWorkItem(item: InspectionWorkItem): MinorScheduleWorkItem =
        MinorScheduleWorkItem(
            applicabilityId = item.applicabilityId,
            templateId = item.templateId,
            templateName = item.displayName(),
            sectionId = item.sectionId,
            equipmentId = item.equipmentId,
            isRequired = item.isRequired,
            workflowStageType = WorkflowStageType.SCHEDULE_INSPECTION,
            state = deriveWorkItemState(item.existingStatus),
            existingChecksheetId = item.existingChecksheetId,
            rejectionReason = null,
            lockedReason = null,
            minorInspectionEquipmentId = item.minorInspectionEquipmentId,
            slotLabel = item.minorInspectionEquipmentLabel ?: item.minorInspectionEquipmentName,
            performaVariant = item.minorInspectionPerformaVariant
        )

    // ------------------------------------------------------------ pantograph type selection --

    /** Tapping a slot with nothing started asks for the type first. A slot already committed to a
     * type (server checksheet or local draft) opens that type directly instead - never here. */
    fun openTypeSelector(slotId: Int) {
        val slot = _uiState.value.performaSlot(slotId) ?: return
        if (slot.selectedItem != null) return
        _uiState.value = _uiState.value.copy(typeSelectorSlotId = slotId)
    }

    fun dismissTypeSelector() {
        _uiState.value = _uiState.value.copy(typeSelectorSlotId = null)
    }

    /** Only an unsent LOCAL draft can be discarded to choose another type; once a checksheet exists
     * on the server the type is fixed and this is a no-op. */
    fun requestDiscardAndChangeType(slotId: Int) {
        val slot = _uiState.value.performaSlot(slotId) ?: return
        if (!slot.canChangeType) return
        _uiState.value = _uiState.value.copy(discardConfirmSlotId = slotId)
    }

    fun cancelDiscardAndChangeType() {
        _uiState.value = _uiState.value.copy(discardConfirmSlotId = null)
    }

    /**
     * Deletes this technician's unsent local answers for THIS slot on THIS visit - every performa of
     * the slot, nothing of any other slot, visit or stage - then opens the type selector for it.
     */
    fun confirmDiscardAndChangeType() {
        val visit = shedVisitId ?: return
        val slotId = _uiState.value.discardConfirmSlotId ?: return
        val slot = _uiState.value.performaSlot(slotId)
        if (slot == null || !slot.canChangeType) {
            _uiState.value = _uiState.value.copy(discardConfirmSlotId = null)
            return
        }
        viewModelScope.launch {
            val employee = currentEmployeeProvider.currentEmployeeId()
            if (employee != null) {
                try {
                    draftStore.listForEmployee(employee)
                        .filter {
                            it.context.shedVisitId == visit &&
                                it.context.workflowStageType == WorkflowStageType.SCHEDULE_INSPECTION &&
                                it.context.templateId in slot.templateIds
                        }
                        .forEach { draftStore.delete(employee, it.draftKey) }
                } catch (e: Exception) {
                    // Leave the draft in place and the slot unchanged rather than half-discarding.
                    _uiState.value = _uiState.value.copy(discardConfirmSlotId = null)
                    return@launch
                }
            }
            _uiState.value = _uiState.value.copy(
                pendingLocalDraftKeys = loadPendingLocalDraftKeys(visit),
                discardConfirmSlotId = null,
                typeSelectorSlotId = slotId
            )
        }
    }

    /**
     * Which work items this technician has unsent LOCAL work for on this device, as
     * "<workflowStageType>:<templateId>". Only ever the CURRENTLY authenticated employee's drafts -
     * on a shared device, a previous technician's unsent work is never listed here. Failure to read
     * the local store is silently treated as "no pending drafts": it must never break the screen.
     * Local drafts are purely presentational here - they never override the server's own
     * status/authorization (task brief item 8).
     */
    private suspend fun loadPendingLocalDraftKeys(visit: Int): Set<String> {
        val employee = currentEmployeeProvider.currentEmployeeId() ?: return emptySet()
        return try {
            draftStore.listForEmployee(employee)
                .filter { it.context.shedVisitId == visit && it.context.workflowStageType != null }
                .map { "${it.context.workflowStageType}:${it.context.templateId}" }
                .toSet()
        } catch (e: Exception) {
            emptySet()
        }
    }
}
