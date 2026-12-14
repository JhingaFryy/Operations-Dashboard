package com.checksheet.android.ui.booking

import com.checksheet.android.data.model.BookingDefectType
import com.checksheet.android.data.model.BookingEquipmentNode
import com.checksheet.android.domain.booking.StagedBooking
import com.checksheet.android.domain.booking.StagedBookingSyncState

/**
 * State for the Booking screen reached from a Test Before / Test After checksheet only (see
 * com.checksheet.android.domain.workflow.isBookingEligible - never a Minor Inspection checksheet).
 *
 * The screen is a LIST screen with an inline editor: a technician can stage several bookings across
 * a long session, leave, come back, and still see every one of them. Bookings are sent only after
 * the checksheet is submitted.
 *
 * The editor captures the same data as the Operations Dashboard Log Book booking form:
 *  * booking target - a Loco Master equipment node, chosen through cascading dropdowns
 *  * defect type    - from Operations Dashboard's authoritative list
 *  * remarks
 * [bookingSource] is derived from the checksheet type - displayed, never chosen.
 */
/**
 * One dropdown in the equipment cascade: what may be chosen at this level, and what is chosen.
 *
 * The number of levels is NOT fixed anywhere: a level is added whenever the node chosen above it
 * reports children, so the form follows the hierarchy however deep it happens to be, and stops
 * where the data stops.
 */
data class EquipmentLevel(
    val options: List<BookingEquipmentNode>,
    val selected: BookingEquipmentNode? = null
)

data class BookingUiState(
    // --- Read-only checksheet context, echoed from the nav args ---
    val locomotiveNumber: String? = null,
    val locomotiveId: Int? = null,
    val shedVisitId: Int? = null,
    val scheduleFamily: String? = null,
    val scheduleVariant: String? = null,
    /** The authoritative checksheet/performa type (workflow_stage_type). */
    val checksheetType: String? = null,
    val bookingSource: String? = null,
    val templateId: Int? = null,
    val sectionId: Int? = null,
    /** BL-DCMS's own equipment id. NOT a Loco Master equipment node - never the booking target. */
    val bldcmsEquipmentId: Int? = null,
    /** The owning local checksheet draft's key. Null means staging is impossible for this session. */
    val draftKey: String? = null,

    // --- The staged bookings themselves ---
    val isLoading: Boolean = true,
    val stagedBookings: List<StagedBooking> = emptyList(),

    // --- The inline add/edit editor ---
    val isEditorOpen: Boolean = false,
    /** Non-null while editing an existing staged booking; null while adding a new one. */
    val editingLocalBookingId: String? = null,
    val description: String = "",
    val isSaving: Boolean = false,

    // Defect type (Operations Dashboard vocabulary)
    val defectTypes: List<BookingDefectType> = emptyList(),
    val defectTypesLoading: Boolean = false,
    val selectedDefectTypeId: Int? = null,
    val selectedDefectTypeName: String? = null,

    // Equipment (Loco Master hierarchy) - one dropdown per level, in [equipmentLevels] order.
    val equipmentLevels: List<EquipmentLevel> = emptyList(),
    val equipmentQuery: String = "",
    val equipmentResults: List<BookingEquipmentNode> = emptyList(),
    val equipmentSearching: Boolean = false,
    val equipmentSearchError: String? = null,
    val equipmentLoading: Boolean = false,
    val selectedEquipmentNodeId: Long? = null,
    val selectedEquipmentLabel: String? = null,

    /** Defect-type load failure, shown in the editor. Never replaced by a guessed list. */
    val defectTypesError: String? = null,
    /** Equipment load failure, independent of [defectTypesError]: one never hides or clears the other. */
    val equipmentError: String? = null,

    /** Transient user-facing message (duplicate rejection, save failure). Never fabricated. */
    val message: String? = null
) {
    /** Bookings the technician may still edit or remove. A SENT booking is immutable client-side. */
    val unsentBookings: List<StagedBooking>
        get() = stagedBookings.filter { it.syncState != StagedBookingSyncState.SENT }

    /** The count shown as "Bookings (N)" - real Room rows, never a guess. */
    val stagedCount: Int get() = unsentBookings.size

    /** The nodes chosen so far, outermost first - the display-only breadcrumb's source. */
    val selectedEquipmentPath: List<BookingEquipmentNode>
        get() = equipmentLevels.mapNotNull { it.selected }

    /**
     * The booking target: the DEEPEST node currently chosen. Any node may be booked - a root, an
     * intermediate assembly or a leaf - so the technician is never forced to drill to the bottom.
     */
    val equipmentTarget: BookingEquipmentNode?
        get() = selectedEquipmentPath.lastOrNull()

    /** Equipment, defect type and non-blank remarks - all three, or nothing is saved. */
    val canSaveEditor: Boolean
        get() = draftKey != null && description.isNotBlank() && selectedDefectTypeId != null &&
            selectedEquipmentNodeId != null && !isSaving

    /** Staging requires a draft to own the booking; without one the Add action is not offered. */
    val canStage: Boolean get() = draftKey != null
}
