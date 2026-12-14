package com.checksheet.android.domain.booking

/**
 * The LOCAL sync state of a staged booking on THIS device.
 *
 * ### This is NOT Operations Dashboard's `Booking.status`
 *
 * Operations Dashboard's `bookings.status` vocabulary is
 * `OPEN | IN_PROGRESS | ATTENDED | REOPENED`
 * (see /opt/operations-dashboard/backend/app/db/models.py, `chk_booking_status`), and it is a
 * DERIVED aggregate over that booking's `booking_section_assignments` rows - it describes how far
 * a *real, server-side* defect booking has progressed through the shed's sections.
 *
 * Nothing in this enum means any of that. This enum only answers "has the row the technician typed
 * on this phone left this phone yet?":
 *
 *  * [STAGED]  - the technician recorded this defect while filling a checksheet. The checksheet has
 *                not been submitted yet. Nothing has been sent anywhere. Full stop.
 *  * [SENDING] - a dispatch attempt is in flight for this row right now.
 *  * [SENT]    - the backend acknowledged creating a booking for this row. From this moment the
 *                local row is immutable and must never be edited, removed, or re-dispatched.
 *  * [FAILED]  - a dispatch attempt was made and did not succeed. Retryable.
 *
 * A booking that is [SENT] here may be OPEN, IN_PROGRESS, ATTENDED or REOPENED on Operations
 * Dashboard - this app neither knows nor tracks that, and must never display one vocabulary as if
 * it were the other.
 */
enum class StagedBookingSyncState {
    STAGED,
    SENDING,
    SENT,
    FAILED;

    /** Only unsent rows may be edited or removed by the technician. */
    val isEditable: Boolean get() = this == STAGED || this == FAILED

    /** Rows that still owe the backend a dispatch attempt. */
    val isPendingDispatch: Boolean get() = this == STAGED || this == FAILED || this == SENDING
}

/**
 * One defect booking the technician recorded while filling a checksheet, held **locally only**
 * until that checksheet is successfully submitted.
 *
 * Persisted in the same Room database as the local checksheet draft (see
 * com.checksheet.android.data.booking.StagedBookingEntity) and owned by exactly one draft via
 * [draftKey], so the draft and its bookings live and die as a single unit (Part N of the brief).
 *
 * ### Booking target
 *
 * [equipmentNodeId] is the Loco Master `equipment_nodes.id` the technician chose from the Loco Master
 * hierarchy - the same booking target the Operations Dashboard Log Book form captures. It is never
 * filled with BL-DCMS's own [bldcmsEquipmentId] (a different identifier space: checksheet
 * applicability, not an asset identity).
 *
 * ### [localBookingId]
 *
 * A client-generated UUID, stable for the life of the row, sent as `client_booking_id` - the
 * end-to-end idempotency key. A resend of the same row never creates a second booking.
 */
data class StagedBooking(
    /** Stable client-side UUID; the end-to-end idempotency key (client_booking_id). */
    val localBookingId: String,
    /** The owning local checksheet draft's composite key (ChecksheetDraftContext.draftKey). */
    val draftKey: String,
    /** Employee scoping, mirroring the draft store's own rule. Never cross-technician. */
    val employeeId: String,

    // --- Context, all echoed from the checksheet the technician came from ---
    val shedVisitId: Int? = null,
    val locomotiveId: Int? = null,
    val locomotiveNumber: String? = null,
    /**
     * The authoritative checksheet/performa type this booking was raised from - one of
     * [com.checksheet.android.domain.workflow.WorkflowStageType]'s values. Never a template name.
     */
    val checksheetType: String? = null,
    /**
     * Operations Dashboard's `booking_source` for [checksheetType], or null when no real backend
     * value exists for it. Derived, never chosen by the technician; never invented.
     */
    val bookingSource: String? = null,
    val scheduleFamily: String? = null,
    val scheduleVariant: String? = null,

    // --- Equipment ---
    /** Loco Master `equipment_nodes.id` chosen by the technician - the booking target. */
    val equipmentNodeId: Long? = null,
    /** BL-DCMS's own `equipment.id`. A DIFFERENT id space from [equipmentNodeId]. Display/keying only. */
    val bldcmsEquipmentId: Int? = null,
    val equipmentDisplayName: String? = null,

    // --- What the technician typed ---
    /** Display name of the chosen Operations Dashboard defect type. */
    val defectType: String,
    val remarks: String,
    /** Operations Dashboard booking_defect_types.id. Null only on rows staged before selection existed. */
    val defectTypeId: Int? = null,

    // --- Local lifecycle ---
    val syncState: StagedBookingSyncState = StagedBookingSyncState.STAGED,
    /** Last dispatch outcome message, shown verbatim to the technician. Never fabricated. */
    val lastSyncMessage: String? = null,
    val createdAtMillis: Long = 0L,
    val updatedAtMillis: Long = 0L
) {
    /**
     * The equipment half of the duplicate-detection key (Part G). Uses whichever equipment identity
     * this row actually carries, preferring the authoritative Loco Master node id if one is ever
     * obtainable, and falling back to BL-DCMS's own equipment id. `"none"` when the checksheet has
     * no equipment context at all (an equipment-less section, e.g. M6-HR) - in that case all
     * bookings on the draft share one equipment bucket, which is the honest reading of "the same
     * equipment", not a fabricated distinction.
     */
    val equipmentDuplicateKey: String
        get() = when {
            equipmentNodeId != null -> "node:$equipmentNodeId"
            bldcmsEquipmentId != null -> "bldcms:$bldcmsEquipmentId"
            else -> "none"
        }
}
