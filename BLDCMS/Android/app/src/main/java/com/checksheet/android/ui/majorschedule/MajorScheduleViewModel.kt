package com.checksheet.android.ui.majorschedule

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.checksheet.android.domain.draft.ChecksheetDraftStore
import com.checksheet.android.domain.draft.CurrentEmployeeProvider
import com.checksheet.android.domain.repository.ShedVisitRepository
import com.checksheet.android.domain.workflow.ScheduleFamily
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
private const val FORBIDDEN_MESSAGE = "You are not authorized to fill this checksheet."
private const val NOT_CONFIGURED_FALLBACK_MESSAGE = "Checksheets for this schedule are not configured yet."

/**
 * Orchestrates the MAJOR (IOH/TOH) checksheet work-queue workspace: a single call to GET
 * /shed-visits/{shed_visit_id}/checksheet-work - the SAME endpoint
 * [com.checksheet.android.ui.minorschedule.MinorScheduleViewModel] uses - rendered exactly as the
 * server returns it via the `major_*` fields. Reached only when the selected active shed visit's
 * own `schedule_family` is MAJOR (see
 * com.checksheet.android.ui.schedule.ScheduleSelectionViewModel.onVisitSelected); this ViewModel
 * never routes through MinorScheduleWorkflow and never fabricates TB/SI/TA stages for Major.
 *
 * Like its Minor counterpart, this is a thin, purely-rendering layer: which equipment/templates
 * apply (Pattern A), which need a maintenance-type choice (Pattern C), which section resolves
 * directly (Pattern B), and whether the section has any Major capability at all is decided entirely
 * server-side (backend/app/services/checksheet_work_service.py) - see [MajorScheduleUiState]'s own
 * docstring for the full state contract.
 */
@HiltViewModel
class MajorScheduleViewModel @Inject constructor(
    private val shedVisitRepository: ShedVisitRepository,
    private val draftStore: ChecksheetDraftStore,
    private val currentEmployeeProvider: CurrentEmployeeProvider,
    savedStateHandle: SavedStateHandle
) : ViewModel() {

    private val shedVisitId: Int? = savedStateHandle.get<String>("shedVisitId")?.toIntOrNull()
    private val locomotiveNumber: String? = savedStateHandle.get<String>("locomotiveNumber")
    private val locomotiveType: String? = savedStateHandle.get<String>("locomotiveType")
    // Initial display fallback only, exactly like MinorScheduleViewModel's own
    // initialScheduleVariant - the work-queue endpoint itself derives schedule_variant server-side
    // from the shed visit, and that response value takes over once it arrives.
    private val initialScheduleVariant: String? = savedStateHandle.get<String>("scheduleVariant")

    private val _uiState = MutableStateFlow(
        MajorScheduleUiState(
            locomotiveNumber = locomotiveNumber,
            locomotiveType = locomotiveType,
            scheduleVariant = initialScheduleVariant
        )
    )
    val uiState: StateFlow<MajorScheduleUiState> = _uiState.asStateFlow()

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
                    message = response.message ?: NOT_CONFIGURED_FALLBACK_MESSAGE,
                    locomotiveNumber = response.locoNumber,
                    scheduleVariant = response.scheduleVariant,
                    sectionId = response.sectionId,
                    majorStatus = response.majorStatus,
                    equipmentItems = response.majorEquipmentItems,
                    choiceItems = response.majorChoiceItems,
                    directItem = response.majorDirectItem,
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
     * Which Major work items this technician has an unsent LOCAL draft for on this device (task
     * brief item 11) - scoped to this shed visit AND schedule_family=MAJOR, so a Minor draft for
     * the same template/equipment id (a completely different workflow) can never mark a Major card
     * Pending, and so a Major draft from a different IOH/TOH visit for the same loco never leaks in
     * either (the draft context's own `shedVisitId` filter above already prevents that; see
     * com.checksheet.android.domain.draft.ChecksheetDraftContext.draftKey). Failure to read the
     * local store is silently treated as "no pending drafts": it must never break the screen.
     */
    private suspend fun loadPendingLocalDraftKeys(visit: Int): Set<String> {
        val employee = currentEmployeeProvider.currentEmployeeId() ?: return emptySet()
        return try {
            draftStore.listForEmployee(employee)
                .filter { it.context.shedVisitId == visit && it.context.scheduleFamily == ScheduleFamily.MAJOR }
                .map { majorDraftKey(it.context.templateId, it.context.equipmentId, it.context.maintenanceType) }
                .toSet()
        } catch (e: Exception) {
            emptySet()
        }
    }
}
