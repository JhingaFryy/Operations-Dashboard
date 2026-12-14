package com.checksheet.android.ui.schedule

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.checksheet.android.data.model.ActiveShedVisit
import com.checksheet.android.domain.repository.LocomotiveRepository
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

/**
 * Active Shed Locomotives list - the single entry point into the checksheet work queue (task brief
 * "Home -> Fill Checksheet -> Active Shed Locomotives -> select loco -> GET
 * /shed-visits/{id}/checksheet-work"). Sources its list exclusively from GET /shed-visits/active -
 * never the master locomotive list, never a locally fabricated or stale answer.
 *
 * Lists every active shed visit regardless of schedule family/section - "active shed locomotives"
 * is common operational context available to every authenticated technician (see
 * backend/app/api/shed_visit.py's own docstring), not something this screen pre-filters by section
 * or schedule family. A previous version of this screen restricted the list to schedule_family=MINOR
 * and gated the whole screen behind a client-side "technician's section == SHIFT" check; both are
 * removed here because the checksheet work queue endpoint is now section-aware for every section
 * (SHIFT gets Test Before/After, every other section gets its own Minor Inspection rows) and
 * schedule-family-aware (MAJOR/IOH/TOH honestly reports `configured=false`) - re-deriving either
 * restriction client-side here would be exactly the "Android reconstructs server authorization"
 * anti-pattern the task brief rules out.
 */
@HiltViewModel
class ScheduleSelectionViewModel @Inject constructor(
    private val shedVisitRepository: ShedVisitRepository,
    private val locomotiveRepository: LocomotiveRepository
) : ViewModel() {

    private val _uiState = MutableStateFlow<ScheduleSelectionUiState>(ScheduleSelectionUiState.Loading)
    val uiState: StateFlow<ScheduleSelectionUiState> = _uiState.asStateFlow()

    // One-shot navigation event, consumed by the screen then cleared via consumeNavigationEvent()
    // - keeps "resolve the local locomotive id, then navigate" out of the Composable.
    private val _navigationEvent = MutableStateFlow<MinorScheduleNavArgs?>(null)
    val navigationEvent: StateFlow<MinorScheduleNavArgs?> = _navigationEvent.asStateFlow()

    // Task brief item 2's family dispatch: a MAJOR visit navigates here instead of
    // [_navigationEvent] - never through MinorScheduleWorkflow, never with fake TB/SI/TA stages.
    private val _majorNavigationEvent = MutableStateFlow<MajorScheduleNavArgs?>(null)
    val majorNavigationEvent: StateFlow<MajorScheduleNavArgs?> = _majorNavigationEvent.asStateFlow()

    // Per-selection resolution failure (e.g. no local Locomotive row for this loco_number yet) -
    // distinct from the list-level error state, since the list itself loaded successfully.
    private val _selectionError = MutableStateFlow<String?>(null)
    val selectionError: StateFlow<String?> = _selectionError.asStateFlow()

    private var loadJob: Job? = null

    init {
        load()
    }

    fun retry() = load()

    fun load() {
        loadJob?.cancel()
        loadJob = viewModelScope.launch {
            _uiState.value = ScheduleSelectionUiState.Loading
            try {
                val visits = shedVisitRepository.getActiveShedVisits(scheduleFamily = null)
                _uiState.value = ScheduleSelectionUiState.Loaded(visits)
            } catch (e: HttpException) {
                _uiState.value = ScheduleSelectionUiState.Error("Unable to load active shed locomotives.")
            } catch (e: IOException) {
                _uiState.value = ScheduleSelectionUiState.Error("Unable to load active shed locomotives.")
            } catch (e: SerializationException) {
                // A 2xx response whose body doesn't match the DTO contract must become the existing
                // controlled error state, not an uncaught crash. Still specific - not catch(Exception).
                _uiState.value = ScheduleSelectionUiState.Error("Unable to load active shed locomotives.")
            }
        }
    }

    /**
     * Resolves the one piece of navigation data the active-shed response doesn't carry (the local
     * numeric Locomotive.id) via the existing locomotive master lookup, by exact loco_number match,
     * then navigates. No longer gated on [ActiveShedVisit.technology]/`scheduleVariant` being
     * non-null: those are only a display fallback now (see [MinorScheduleNavArgs]) - the work-queue
     * screen itself decides, from the server response, whether this visit's schedule is configured.
     */
    fun onVisitSelected(visit: ActiveShedVisit) {
        viewModelScope.launch {
            _selectionError.value = null
            try {
                val matches = locomotiveRepository.searchLocomotives(visit.locoNumber)
                val locomotive = matches.firstOrNull { it.locoNumber == visit.locoNumber }
                if (locomotive == null) {
                    _selectionError.value = "No local locomotive record found for ${visit.locoNumber}."
                    return@launch
                }
                // Family dispatch (task brief item 2): the visit's OWN schedule_family, from GET
                // /shed-visits/active, decides which workspace this navigates into - never inferred
                // from technology, template ids, or anything resolved later by the work-queue
                // endpoint itself. A null/unrecognised family (including plain MINOR) falls through
                // to the existing Minor destination unchanged.
                if (visit.scheduleFamily == ScheduleFamily.MAJOR) {
                    _majorNavigationEvent.value = MajorScheduleNavArgs(
                        locomotiveId = locomotive.id,
                        technology = visit.technology,
                        shedVisitId = visit.shedVisitId,
                        scheduleVariant = visit.scheduleVariant,
                        locomotiveNumber = visit.locoNumber,
                        locomotiveType = visit.locomotiveType
                    )
                } else {
                    _navigationEvent.value = MinorScheduleNavArgs(
                        locomotiveId = locomotive.id,
                        technology = visit.technology,
                        shedVisitId = visit.shedVisitId,
                        scheduleVariant = visit.scheduleVariant,
                        locomotiveNumber = visit.locoNumber,
                        locomotiveType = visit.locomotiveType
                    )
                }
            } catch (e: HttpException) {
                _selectionError.value = "Unable to resolve locomotive ${visit.locoNumber}."
            } catch (e: IOException) {
                _selectionError.value = "Unable to resolve locomotive ${visit.locoNumber}."
            } catch (e: SerializationException) {
                _selectionError.value = "Unable to resolve locomotive ${visit.locoNumber}."
            }
        }
    }

    fun consumeNavigationEvent() {
        _navigationEvent.value = null
    }

    fun consumeMajorNavigationEvent() {
        _majorNavigationEvent.value = null
    }

    fun consumeSelectionError() {
        _selectionError.value = null
    }
}
