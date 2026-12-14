package com.checksheet.android.ui.booking

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.checksheet.android.data.model.BookingEquipmentNode
import com.checksheet.android.domain.booking.BOOKING_DUPLICATE_MESSAGE
import com.checksheet.android.domain.booking.BookingReferenceRepository
import com.checksheet.android.domain.booking.StagedBooking
import com.checksheet.android.domain.booking.StagedBookingStore
import com.checksheet.android.domain.booking.StagedBookingSyncState
import com.checksheet.android.domain.booking.findDuplicateStagedBooking
import com.checksheet.android.domain.draft.CurrentEmployeeProvider
import com.checksheet.android.domain.workflow.bookingSourceFor
import com.checksheet.android.domain.workflow.isBookingEligible
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.SerializationException
import retrofit2.HttpException
import java.io.IOException
import java.util.UUID
import javax.inject.Inject

/**
 * Booking, reached only from a Test Before / Test After checksheet (see
 * com.checksheet.android.domain.workflow.isBookingEligible). Every context value arrives as a
 * navigation argument from the checksheet screen the technician came from.
 *
 * Saving a booking writes exactly one Room row. The only network calls here are READS of reference
 * data for the form - Operations Dashboard's defect types and the Loco Master equipment hierarchy -
 * which are the same data the Dashboard's Log Book booking form uses. Section routing is never
 * resolved here; Operations Dashboard decides it when the booking is created after submission.
 */
@HiltViewModel
class BookingViewModel @Inject constructor(
    private val stagedBookingStore: StagedBookingStore,
    private val currentEmployeeProvider: CurrentEmployeeProvider,
    private val referenceRepository: BookingReferenceRepository,
    savedStateHandle: SavedStateHandle
) : ViewModel() {

    private val checksheetType: String? =
        savedStateHandle.get<String>("workflowStageType")?.takeIf { it.isNotBlank() }
    private val scheduleFamily: String? =
        savedStateHandle.get<String>("scheduleFamily")?.takeIf { it.isNotBlank() }

    /**
     * The owning draft's composite key, passed verbatim by ChecksheetScreen. Null - and so no
     * staging at all - for any checksheet that cannot raise bookings (defence in depth: the Booking
     * destination is never linked from a Minor Inspection checksheet in the first place).
     */
    private val draftKey: String? = savedStateHandle.get<String>("draftKey")
        ?.takeIf { it.isNotBlank() && isBookingEligible(scheduleFamily, checksheetType) }

    private val _uiState = MutableStateFlow(
        BookingUiState(
            locomotiveId = savedStateHandle.get<String>("locomotiveId")?.toIntOrNull(),
            locomotiveNumber = savedStateHandle.get<String>("locomotiveNumber")?.takeIf { it.isNotBlank() },
            shedVisitId = savedStateHandle.get<String>("shedVisitId")?.toIntOrNull(),
            scheduleFamily = scheduleFamily,
            scheduleVariant = savedStateHandle.get<String>("scheduleVariant")?.takeIf { it.isNotBlank() },
            checksheetType = checksheetType,
            // Derived from the checksheet type, never picked by the technician.
            bookingSource = bookingSourceFor(checksheetType),
            templateId = savedStateHandle.get<String>("templateId")?.toIntOrNull(),
            sectionId = savedStateHandle.get<String>("sectionId")?.toIntOrNull(),
            bldcmsEquipmentId = savedStateHandle.get<String>("equipmentId")?.toIntOrNull(),
            draftKey = draftKey
        )
    )
    val uiState: StateFlow<BookingUiState> = _uiState.asStateFlow()

    /** Resolved once. Null means staging is unavailable for this session - never an unscoped fallback. */
    private var employeeId: String? = null
    /** Guards the cascade against out-of-order child responses (see [onEquipmentSelected]). */
    private var equipmentRequestId = 0
    private var equipmentSearchJob: Job? = null
    private var searchGeneration = 0

    private fun resetEquipmentSearch() {
        equipmentSearchJob?.cancel()
        searchGeneration++
        update { it.copy(equipmentQuery = "", equipmentResults = emptyList(),
            equipmentSearching = false, equipmentSearchError = null) }
    }

    fun onEquipmentQueryChanged(query: String) {
        resetEquipmentSearch()
        val generation = searchGeneration
        update { it.copy(equipmentQuery = query, selectedEquipmentNodeId = null,
            selectedEquipmentLabel = null) }
        if (query.trim().length < 2) return
        val locomotiveId = _uiState.value.locomotiveId ?: run {
            update { it.copy(equipmentSearchError = EQUIPMENT_WITHOUT_LOCOMOTIVE) }
            return
        }
        update { it.copy(equipmentSearching = true) }
        equipmentSearchJob = viewModelScope.launch {
            try {
                delay(300)
                val results = referenceRepository.searchEquipment(locomotiveId, query.trim())
                if (generation == searchGeneration) update {
                    it.copy(equipmentResults = results, equipmentSearching = false)
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (generation == searchGeneration) update {
                    it.copy(equipmentSearching = false, equipmentSearchError = describe(e, "Equipment search"))
                }
            }
        }
    }

    fun onEquipmentSearchSelected(node: BookingEquipmentNode) {
        if (_uiState.value.equipmentResults.none { it == node }) return
        resetEquipmentSearch()
        selectEquipment(node, node.path.map { it.name }.ifEmpty { listOf(node.name) })
    }

    init {
        loadStagedBookings()
    }

    private suspend fun employee(): String? =
        employeeId ?: currentEmployeeProvider.currentEmployeeId()?.also { employeeId = it }

    /**
     * ATOMIC state update. The defect-type and equipment loads run concurrently, so a plain
     * `_uiState.value = block(_uiState.value)` is a read-modify-write race: whichever coroutine reads
     * first can overwrite the other's result, silently leaving one list empty with no error shown.
     * [MutableStateFlow.update] retries on conflict, so both results always survive.
     */
    private fun update(block: (BookingUiState) -> BookingUiState) {
        _uiState.update(block)
    }

    /** Restores every booking already staged against this draft. */
    fun loadStagedBookings() {
        viewModelScope.launch {
            val key = draftKey
            val emp = employee()
            if (key == null || emp == null) {
                update { it.copy(isLoading = false, stagedBookings = emptyList()) }
                return@launch
            }
            val rows = try {
                stagedBookingStore.listForDraft(emp, key)
            } catch (e: Exception) {
                emptyList()
            }
            update { it.copy(isLoading = false, stagedBookings = rows) }
        }
    }

    // --- Editor ---------------------------------------------------------------------------------

    fun openNewBookingEditor() {
        if (draftKey == null) return
        resetEquipmentSearch()
        update {
            it.copy(
                isEditorOpen = true,
                editingLocalBookingId = null,
                description = "",
                selectedDefectTypeId = null,
                selectedDefectTypeName = null,
                selectedEquipmentNodeId = null,
                selectedEquipmentLabel = null,
                equipmentLevels = emptyList(),
                message = null
            )
        }
        loadReferenceData()
    }

    /** Only unsent bookings are editable; a SENT row is server-confirmed and immutable here. */
    fun editBooking(localBookingId: String) {
        val existing = _uiState.value.stagedBookings.firstOrNull { it.localBookingId == localBookingId }
            ?: return
        if (!existing.syncState.isEditable) return
        resetEquipmentSearch()
        update {
            it.copy(
                isEditorOpen = true,
                editingLocalBookingId = existing.localBookingId,
                description = existing.remarks,
                selectedDefectTypeId = existing.defectTypeId,
                selectedDefectTypeName = existing.defectTypeId?.let { existing.defectType },
                // A row staged before this screen used Loco Master nodes (or one whose node was
                // never chosen) reopens with NO equipment selected: nothing is guessed from its old
                // free text, and Save stays disabled until the technician picks the equipment again.
                selectedEquipmentNodeId = existing.equipmentNodeId,
                selectedEquipmentLabel = existing.equipmentNodeId?.let { existing.equipmentDisplayName },
                equipmentLevels = emptyList(),
                message = null
            )
        }
        loadReferenceData()
    }

    fun closeEditor() {
        resetEquipmentSearch()
        update { it.copy(isEditorOpen = false, editingLocalBookingId = null) }
    }

    fun onDescriptionChanged(value: String) = update { it.copy(description = value, message = null) }

    fun onDefectTypeSelected(id: Int) {
        val type = _uiState.value.defectTypes.firstOrNull { it.id == id } ?: return
        update { it.copy(selectedDefectTypeId = type.id, selectedDefectTypeName = type.name, message = null) }
    }

    /**
     * Loads the two reference lists the booking form needs. They are INDEPENDENT: each has its own
     * request, its own loading flag and its own error, so a failure of one neither cancels the other's
     * request nor discards data it already loaded, and the technician is told which one failed.
     */
    private fun loadReferenceData() {
        val state = _uiState.value
        if (state.defectTypes.isEmpty() && !state.defectTypesLoading) {
            update { it.copy(defectTypesLoading = true, defectTypesError = null) }
            viewModelScope.launch {
                try {
                    val types = referenceRepository.defectTypes()
                    update { it.copy(defectTypes = types, defectTypesLoading = false) }
                } catch (e: Exception) {
                    update { it.copy(defectTypesLoading = false, defectTypesError = describe(e, "Defect types")) }
                }
            }
        }
        // The first cascade level: the roots of THIS LOCOMOTIVE's equipment family. The technician
        // is never asked which technology - and is never offered the other one.
        loadRootEquipment()
    }

    // --- Equipment: cascading dropdowns of unbounded depth -------------------------------------

    /**
     * Loads the top level. The request names the locomotive, never a family: BL-DCMS resolves that
     * locomotive's technology itself. Without a locomotive there is nothing safe to show, so the
     * form says so rather than falling back to an unfiltered list.
     */
    private fun loadRootEquipment() {
        val locomotiveId = _uiState.value.locomotiveId
        if (locomotiveId == null) {
            update { it.copy(equipmentError = EQUIPMENT_WITHOUT_LOCOMOTIVE) }
            return
        }
        if (_uiState.value.equipmentLevels.isNotEmpty() || _uiState.value.equipmentLoading) return
        update { it.copy(equipmentLoading = true, equipmentError = null) }
        viewModelScope.launch {
            try {
                val roots = referenceRepository.equipmentChildren(locomotiveId, null)
                update { it.copy(equipmentLevels = listOf(EquipmentLevel(options = roots)), equipmentLoading = false) }
            } catch (e: Exception) {
                update { it.copy(equipmentLoading = false, equipmentError = describe(e, "Equipment")) }
            }
        }
    }

    /**
     * Chooses [node] at [levelIndex].
     *
     * Every level BELOW it is discarded first - its selection, its options and its pending load -
     * so a descendant chosen under a different parent can never survive as a stale id. The node just
     * chosen becomes the booking target immediately, whether or not it has children; if it does have
     * children, one more dropdown is fetched and appended. No maximum depth exists here.
     */
    fun onEquipmentSelected(levelIndex: Int, node: BookingEquipmentNode) {
        val levels = _uiState.value.equipmentLevels
        if (levelIndex !in levels.indices) return
        if (levels[levelIndex].options.none { it.id == node.id }) return

        val truncated = levels.take(levelIndex + 1).toMutableList()
        truncated[levelIndex] = truncated[levelIndex].copy(selected = node)
        // Invalidates any child load still in flight for the level that was just replaced.
        val requestId = ++equipmentRequestId
        update {
            it.copy(
                equipmentLevels = truncated,
                equipmentLoading = node.hasChildren,
                equipmentError = null
            )
        }
        selectEquipment(node, truncated.mapNotNull { it.selected }.map { it.name })

        if (!node.hasChildren) return
        val locomotiveId = _uiState.value.locomotiveId ?: return
        viewModelScope.launch {
            try {
                val children = referenceRepository.equipmentChildren(locomotiveId, node.id)
                if (requestId != equipmentRequestId) return@launch
                update { state ->
                    // Re-checks the parent is still the chosen one: a fast second tap must not
                    // append the first tap's children under a different parent.
                    if (state.equipmentLevels.getOrNull(levelIndex)?.selected?.id != node.id) {
                        state
                    } else if (children.isEmpty()) {
                        // has_children said otherwise; showing an empty dropdown would be a dead
                        // end, and this node is already a valid booking target on its own.
                        state.copy(equipmentLoading = false)
                    } else {
                        state.copy(
                            equipmentLevels = state.equipmentLevels.take(levelIndex + 1) + EquipmentLevel(children),
                            equipmentLoading = false
                        )
                    }
                }
            } catch (e: Exception) {
                if (requestId != equipmentRequestId) return@launch
                update { it.copy(equipmentLoading = false, equipmentError = describe(e, "Equipment")) }
            }
        }
    }

    private fun selectEquipment(node: BookingEquipmentNode, path: List<String>) {
        update {
            it.copy(
                selectedEquipmentNodeId = node.id,
                // The ancestry distinguishes same-named nodes under different parents.
                selectedEquipmentLabel = path.joinToString(" › "),
                message = null
            )
        }
    }

    /**
     * Stages the editor's contents as a local booking row, or updates the row being edited.
     * Rejects a duplicate (same Loco Master node + same normalized remarks within this draft).
     */
    fun saveStagedBooking() {
        val state = _uiState.value
        if (!state.canSaveEditor) return
        val key = state.draftKey ?: return

        viewModelScope.launch {
            update { it.copy(isSaving = true, message = null) }
            val emp = employee()
            if (emp == null) {
                update {
                    it.copy(isSaving = false, message = "Unable to save this booking on this device: no signed-in technician.")
                }
                return@launch
            }

            val now = System.currentTimeMillis()
            val editing = state.editingLocalBookingId
                ?.let { id -> state.stagedBookings.firstOrNull { it.localBookingId == id } }

            val candidate = StagedBooking(
                // Stable client-side UUID, generated once and kept across edits: the
                // client_booking_id idempotency key used when the booking is sent.
                localBookingId = editing?.localBookingId ?: UUID.randomUUID().toString(),
                draftKey = key,
                employeeId = emp,
                shedVisitId = state.shedVisitId,
                locomotiveId = state.locomotiveId,
                locomotiveNumber = state.locomotiveNumber,
                checksheetType = state.checksheetType,
                bookingSource = state.bookingSource,
                scheduleFamily = state.scheduleFamily,
                scheduleVariant = state.scheduleVariant,
                equipmentNodeId = state.selectedEquipmentNodeId,
                bldcmsEquipmentId = state.bldcmsEquipmentId,
                equipmentDisplayName = state.selectedEquipmentLabel,
                defectType = state.selectedDefectTypeName.orEmpty(),
                defectTypeId = state.selectedDefectTypeId,
                remarks = state.description.trim(),
                syncState = StagedBookingSyncState.STAGED,
                lastSyncMessage = null,
                createdAtMillis = editing?.createdAtMillis ?: now,
                updatedAtMillis = now
            )

            val duplicate = findDuplicateStagedBooking(state.stagedBookings, candidate)
            if (duplicate != null) {
                // No second row is created. The technician is pointed at the existing one instead.
                update {
                    it.copy(
                        isSaving = false,
                        isEditorOpen = true,
                        editingLocalBookingId = duplicate.localBookingId,
                        description = duplicate.remarks,
                        selectedDefectTypeId = duplicate.defectTypeId,
                        selectedDefectTypeName = duplicate.defectTypeId?.let { duplicate.defectType },
                        selectedEquipmentNodeId = duplicate.equipmentNodeId,
                        selectedEquipmentLabel = duplicate.equipmentDisplayName,
                        message = BOOKING_DUPLICATE_MESSAGE
                    )
                }
                return@launch
            }

            try {
                stagedBookingStore.upsert(candidate)
            } catch (e: Exception) {
                update { it.copy(isSaving = false, message = "Unable to save this booking on this device.") }
                return@launch
            }

            update { it.copy(isSaving = false, isEditorOpen = false, editingLocalBookingId = null, description = "") }
            loadStagedBookings()
        }
    }

    /** Removes one unsent staged booking. A SENT row is never removable from this screen. */
    fun removeBooking(localBookingId: String) {
        val existing = _uiState.value.stagedBookings.firstOrNull { it.localBookingId == localBookingId }
            ?: return
        if (existing.syncState == StagedBookingSyncState.SENT) return
        viewModelScope.launch {
            val emp = employee() ?: return@launch
            try {
                stagedBookingStore.delete(emp, localBookingId)
            } catch (e: Exception) {
                update { it.copy(message = "Unable to remove this booking.") }
                return@launch
            }
            loadStagedBookings()
        }
    }

    fun onMessageShown() = update { it.copy(message = null) }

    companion object {
        const val EQUIPMENT_WITHOUT_LOCOMOTIVE =
            "Equipment cannot be listed: this checksheet has no locomotive, so its technology is unknown. " +
                "Please report this to your supervisor."

        /**
         * A precise, technician-readable reason for a reference-data failure, naming WHICH list failed.
         *
         * A [SerializationException] here does not mean bad data: it means the response was not the
         * JSON this endpoint returns at all - in practice the request never reached BL-DCMS and
         * something in front of it (a reverse-proxy route that does not forward this path) answered
         * with the web app's HTML instead. That is an operational fault, and saying so beats
         * "check the connection", which sends the technician hunting a network problem that is not there.
         */
        fun describe(error: Throwable, what: String): String = when (error) {
            is SerializationException ->
                "$what could not be loaded: the server returned an unexpected response for this request. " +
                    "Please report this to your supervisor - it needs a server/routing fix, not a retry."
            is HttpException ->
                "$what could not be loaded (server error ${error.code()}). Please try again, and report it if it continues."
            is IOException ->
                "$what could not be loaded. Check the connection and try again."
            else ->
                "$what could not be loaded. Please try again."
        }
    }
}
