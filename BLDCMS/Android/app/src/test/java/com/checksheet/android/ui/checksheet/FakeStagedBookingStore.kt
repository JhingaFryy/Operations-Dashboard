package com.checksheet.android.ui.checksheet

import com.checksheet.android.domain.booking.BookingDispatchClient
import com.checksheet.android.domain.booking.BookingDispatchResult
import com.checksheet.android.domain.booking.StagedBooking
import com.checksheet.android.domain.booking.StagedBookingStore
import com.checksheet.android.domain.booking.StagedBookingSyncState

/**
 * In-memory [StagedBookingStore] for pure JVM unit tests, mirroring the DAO's SQL exactly - including
 * its employee scoping (`WHERE ... AND employee_id = ?`) and the `sync_state <> 'SENT'` clause on
 * the discard path - so a scoping or SENT-preservation regression fails here too.
 *
 * This project has no Robolectric/instrumentation source set, so a real Room database cannot be
 * opened from `testDebugUnitTest`; [StagedBookingStore] exists as a domain interface for exactly
 * this reason.
 */
class FakeStagedBookingStore : StagedBookingStore {

    val rows = linkedMapOf<String, StagedBooking>()

    var upsertCount = 0
    var deleteCount = 0
    var failOnUpsert = false

    override suspend fun upsert(booking: StagedBooking) {
        if (failOnUpsert) throw IllegalStateException("simulated local write failure")
        upsertCount++
        rows[booking.localBookingId] = booking
    }

    override suspend fun listForDraft(employeeId: String, draftKey: String): List<StagedBooking> =
        rows.values
            .filter { it.employeeId == employeeId && it.draftKey == draftKey }
            .sortedBy { it.createdAtMillis }

    override suspend fun find(employeeId: String, localBookingId: String): StagedBooking? =
        rows[localBookingId]?.takeIf { it.employeeId == employeeId }

    override suspend fun delete(employeeId: String, localBookingId: String) {
        val existing = rows[localBookingId] ?: return
        if (existing.employeeId != employeeId) return
        deleteCount++
        rows.remove(localBookingId)
    }

    override suspend fun deleteUnsentForDraft(employeeId: String, draftKey: String) {
        val victims = rows.values.filter {
            it.employeeId == employeeId &&
                it.draftKey == draftKey &&
                it.syncState != StagedBookingSyncState.SENT
        }
        victims.forEach {
            deleteCount++
            rows.remove(it.localBookingId)
        }
    }
}

/**
 * A [BookingDispatchClient] the test fully controls, standing in for BL-DCMS POST /bookings
 * (the real client is com.checksheet.android.data.booking.RemoteBookingDispatchClient, tested on its
 * own). [invocations] records every row handed to it, which is also how "zero network calls before
 * submit" is asserted.
 */
class FakeBookingDispatchClient(
    /** Decides each row's outcome by its remarks, so partial failure is easy to arrange. */
    private val outcome: (StagedBooking) -> BookingDispatchResult = { BookingDispatchResult.Success(1L) }
) : BookingDispatchClient {

    val invocations = mutableListOf<StagedBooking>()
    /** The checksheet id each booking was sent with - always the submitted checksheet's own. */
    val checksheetIds = mutableListOf<Int>()

    override suspend fun dispatch(booking: StagedBooking, checksheetId: Int): BookingDispatchResult {
        invocations += booking
        checksheetIds += checksheetId
        return outcome(booking)
    }
}
