package com.checksheet.android.data.booking

import androidx.room.ColumnInfo
import androidx.room.Entity
import androidx.room.Index
import androidx.room.PrimaryKey
import com.checksheet.android.domain.booking.StagedBooking
import com.checksheet.android.domain.booking.StagedBookingSyncState

/**
 * Room row for one locally-staged, not-yet-dispatched defect booking.
 *
 * Lives in the SAME database as `checksheet_drafts`
 * (com.checksheet.android.data.draft.ChecksheetDraftDatabase) on purpose: a draft and its staged
 * bookings are one unit of unsent technician work and must be created, restored and discarded
 * together. [draftKey] references
 * com.checksheet.android.domain.draft.ChecksheetDraftContext.draftKey - deliberately a plain
 * indexed column rather than a declared Room ForeignKey, because a booking must survive a
 * transient absence of its draft row (e.g. a read-only checksheet never writes one) rather than
 * being cascade-deleted by SQLite behind the app's back. Deletion is always explicit; see
 * StagedBookingDao.deleteUnsentForDraft.
 *
 * [syncState] is stored as the enum's name. It is a LOCAL concept and is NOT Operations Dashboard's
 * `bookings.status` - see [StagedBookingSyncState]'s docstring.
 *
 * No password and no JWT is ever stored here.
 */
@Entity(
    tableName = "staged_bookings",
    indices = [Index("draft_key"), Index("employee_id")]
)
data class StagedBookingEntity(
    /** Client-generated UUID; also the end-to-end idempotency key (client_booking_id). */
    @PrimaryKey @ColumnInfo(name = "local_booking_id") val localBookingId: String,
    @ColumnInfo(name = "draft_key") val draftKey: String,
    @ColumnInfo(name = "employee_id") val employeeId: String,
    @ColumnInfo(name = "shed_visit_id") val shedVisitId: Int?,
    @ColumnInfo(name = "locomotive_id") val locomotiveId: Int?,
    @ColumnInfo(name = "locomotive_number") val locomotiveNumber: String?,
    @ColumnInfo(name = "checksheet_type") val checksheetType: String?,
    @ColumnInfo(name = "booking_source") val bookingSource: String?,
    @ColumnInfo(name = "schedule_family") val scheduleFamily: String?,
    @ColumnInfo(name = "schedule_variant") val scheduleVariant: String?,
    /** Loco Master equipment_nodes.id chosen by the technician - the booking target. */
    @ColumnInfo(name = "equipment_node_id") val equipmentNodeId: Long?,
    /** BL-DCMS's own equipment.id - a different id space; never written to equipment_node_id. */
    @ColumnInfo(name = "bldcms_equipment_id") val bldcmsEquipmentId: Int?,
    @ColumnInfo(name = "equipment_display_name") val equipmentDisplayName: String?,
    /** Display name of the chosen defect type (and the free-text value of rows staged before v3). */
    @ColumnInfo(name = "defect_type") val defectType: String,
    /** Operations Dashboard booking_defect_types.id (DB v3). Null on rows staged before selection existed. */
    @ColumnInfo(name = "defect_type_id") val defectTypeId: Int? = null,
    @ColumnInfo(name = "remarks") val remarks: String,
    @ColumnInfo(name = "sync_state") val syncState: String,
    @ColumnInfo(name = "last_sync_message") val lastSyncMessage: String?,
    @ColumnInfo(name = "created_at_millis") val createdAtMillis: Long,
    @ColumnInfo(name = "updated_at_millis") val updatedAtMillis: Long
)

internal fun StagedBooking.toEntity(): StagedBookingEntity = StagedBookingEntity(
    localBookingId = localBookingId,
    draftKey = draftKey,
    employeeId = employeeId,
    shedVisitId = shedVisitId,
    locomotiveId = locomotiveId,
    locomotiveNumber = locomotiveNumber,
    checksheetType = checksheetType,
    bookingSource = bookingSource,
    scheduleFamily = scheduleFamily,
    scheduleVariant = scheduleVariant,
    equipmentNodeId = equipmentNodeId,
    bldcmsEquipmentId = bldcmsEquipmentId,
    equipmentDisplayName = equipmentDisplayName,
    defectType = defectType,
    defectTypeId = defectTypeId,
    remarks = remarks,
    syncState = syncState.name,
    lastSyncMessage = lastSyncMessage,
    createdAtMillis = createdAtMillis,
    updatedAtMillis = updatedAtMillis
)

internal fun StagedBookingEntity.toDomain(): StagedBooking = StagedBooking(
    localBookingId = localBookingId,
    draftKey = draftKey,
    employeeId = employeeId,
    shedVisitId = shedVisitId,
    locomotiveId = locomotiveId,
    locomotiveNumber = locomotiveNumber,
    checksheetType = checksheetType,
    bookingSource = bookingSource,
    scheduleFamily = scheduleFamily,
    scheduleVariant = scheduleVariant,
    equipmentNodeId = equipmentNodeId,
    bldcmsEquipmentId = bldcmsEquipmentId,
    equipmentDisplayName = equipmentDisplayName,
    defectType = defectType,
    defectTypeId = defectTypeId,
    remarks = remarks,
    // An unrecognised persisted value can only mean a corrupted/downgraded row. It is read back as
    // STAGED (unsent) rather than throwing: treating an unknown state as "not yet sent" is the
    // safe direction for the technician's work, and it keeps the screen openable.
    syncState = runCatching { StagedBookingSyncState.valueOf(syncState) }
        .getOrDefault(StagedBookingSyncState.STAGED),
    lastSyncMessage = lastSyncMessage,
    createdAtMillis = createdAtMillis,
    updatedAtMillis = updatedAtMillis
)
