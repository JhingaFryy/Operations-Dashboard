package com.checksheet.android.data.booking

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query

@Dao
interface StagedBookingDao {

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsert(entity: StagedBookingEntity)

    /** Employee-scoped, oldest first, so the Booking screen lists them in the order they were added. */
    @Query(
        "SELECT * FROM staged_bookings WHERE draft_key = :draftKey AND employee_id = :employeeId " +
            "ORDER BY created_at_millis ASC"
    )
    suspend fun listForDraft(employeeId: String, draftKey: String): List<StagedBookingEntity>

    @Query("SELECT * FROM staged_bookings WHERE local_booking_id = :localBookingId AND employee_id = :employeeId LIMIT 1")
    suspend fun find(employeeId: String, localBookingId: String): StagedBookingEntity?

    @Query("DELETE FROM staged_bookings WHERE local_booking_id = :localBookingId AND employee_id = :employeeId")
    suspend fun delete(employeeId: String, localBookingId: String)

    /**
     * Discard Draft's deletion (Part N). `sync_state <> 'SENT'` is the load-bearing clause: a row
     * the backend has already acknowledged is server-confirmed history and is never erased here,
     * even when the technician discards the draft that produced it.
     */
    @Query(
        "DELETE FROM staged_bookings WHERE draft_key = :draftKey AND employee_id = :employeeId " +
            "AND sync_state <> 'SENT'"
    )
    suspend fun deleteUnsentForDraft(employeeId: String, draftKey: String)
}
