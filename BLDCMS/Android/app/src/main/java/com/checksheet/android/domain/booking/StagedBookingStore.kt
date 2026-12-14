package com.checksheet.android.domain.booking

/**
 * Local persistence for staged (not-yet-dispatched) bookings.
 *
 * A domain interface for the same reason [com.checksheet.android.domain.draft.ChecksheetDraftStore]
 * is one: this project has no Robolectric/instrumentation source set, so a real Room database
 * cannot be opened from `testDebugUnitTest`. Every behaviour that matters - staging, restore,
 * duplicate rejection, discard, dispatch state transitions - is therefore testable against this
 * contract with an in-memory fake, and the Room implementation
 * (com.checksheet.android.data.booking.RoomStagedBookingStore) satisfies exactly the same contract.
 *
 * Every method is employee-scoped, mirroring the draft store: a draft key alone must never be
 * enough to read or mutate another technician's recorded defects on a shared factory-floor device.
 */
interface StagedBookingStore {

    /** Inserts or replaces the row identified by [StagedBooking.localBookingId]. */
    suspend fun upsert(booking: StagedBooking)

    /** Every staged booking owned by [draftKey], oldest first, for this employee only. */
    suspend fun listForDraft(employeeId: String, draftKey: String): List<StagedBooking>

    suspend fun find(employeeId: String, localBookingId: String): StagedBooking?

    /** Deletes exactly one row, and only if it belongs to [employeeId]. */
    suspend fun delete(employeeId: String, localBookingId: String)

    /**
     * Deletes every NON-[StagedBookingSyncState.SENT] booking owned by [draftKey].
     *
     * Used only by Discard Draft (Part N). A SENT row is deliberately left behind even here: it
     * represents history the backend has already acknowledged, and silently erasing it would
     * destroy the only local record that a real booking was created.
     */
    suspend fun deleteUnsentForDraft(employeeId: String, draftKey: String)
}
