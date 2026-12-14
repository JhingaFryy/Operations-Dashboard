package com.checksheet.android.domain.booking

import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The staged-booking dispatch state machine (brief Parts I and L).
 *
 * The network call is stood in for by a fake client this test fully controls (the real one,
 * RemoteBookingDispatchClient, has its own test): the STAGED -> SENDING -> SENT/FAILED logic, the
 * never-resend-a-SENT-row rule and the partial-failure accounting.
 */
private const val CHECKSHEET_ID = 4401

class BookingDispatcherTest {

    private fun booking(
        id: String,
        remarks: String = "Air leak",
        state: StagedBookingSyncState = StagedBookingSyncState.STAGED
    ) = StagedBooking(
        localBookingId = id,
        draftKey = "emp=EMP-A|tpl=10",
        employeeId = "EMP-A",
        bldcmsEquipmentId = 100,
        defectType = "Pneumatic",
        remarks = remarks,
        syncState = state
    )

    private class RecordingClient(
        val outcome: (StagedBooking) -> BookingDispatchResult
    ) : BookingDispatchClient {
        val invocations = mutableListOf<StagedBooking>()
        val checksheetIds = mutableListOf<Int>()
        override suspend fun dispatch(booking: StagedBooking, checksheetId: Int): BookingDispatchResult {
            invocations += booking
            checksheetIds += checksheetId
            return outcome(booking)
        }
    }

    private fun run(
        bookings: List<StagedBooking>,
        client: BookingDispatchClient
    ): Pair<BookingDispatchSummary, MutableMap<String, StagedBooking>> {
        val persisted = linkedMapOf<String, StagedBooking>()
        var summary = BookingDispatchSummary()
        runTest {
            summary = dispatchStagedBookings(bookings, CHECKSHEET_ID, client, nowMillis = 1_000L) {
                persisted[it.localBookingId] = it
            }
        }
        return summary to persisted
    }

    // --- Full success ---------------------------------------------------------------------------

    @Test
    fun `every booking dispatched successfully becomes SENT`() {
        val client = RecordingClient { BookingDispatchResult.Success(42L) }
        val (summary, persisted) = run(listOf(booking("a"), booking("b")), client)

        assertEquals(2, summary.attempted)
        assertEquals(2, summary.sent)
        assertEquals(0, summary.pending)
        assertEquals(StagedBookingSyncState.SENT, persisted["a"]!!.syncState)
        assertEquals(StagedBookingSyncState.SENT, persisted["b"]!!.syncState)
        assertTrue(summary.message().contains("2 booking(s) sent"))
    }

    // --- Partial failure (brief Part L) ----------------------------------------------------------

    @Test
    fun `partial failure sends some and leaves the rest retryable, never deleting anything`() {
        val client = RecordingClient { b ->
            if (b.localBookingId == "b") BookingDispatchResult.Failure("Server rejected this booking.")
            else BookingDispatchResult.Success(7L)
        }
        val (summary, persisted) = run(listOf(booking("a"), booking("b"), booking("c")), client)

        assertEquals(3, summary.attempted)
        assertEquals(2, summary.sent)
        assertEquals(1, summary.failed)
        assertEquals(1, summary.pending)
        assertEquals(StagedBookingSyncState.SENT, persisted["a"]!!.syncState)
        assertEquals(StagedBookingSyncState.FAILED, persisted["b"]!!.syncState)
        assertEquals(StagedBookingSyncState.SENT, persisted["c"]!!.syncState)
        // Nothing is dropped: every row is still accounted for locally.
        assertEquals(setOf("a", "b", "c"), persisted.keys)
        assertTrue(summary.message().contains("1 still pending synchronization"))
    }

    @Test
    fun `a failure message reaches the row so the technician sees why`() {
        val client = RecordingClient { BookingDispatchResult.Failure("Server rejected this booking.") }
        val (_, persisted) = run(listOf(booking("a")), client)
        assertEquals("Server rejected this booking.", persisted["a"]!!.lastSyncMessage)
    }

    // --- Never blindly resend (the idempotency stop condition's practical consequence) ----------

    @Test
    fun `a SENT booking is never re-dispatched and never mutated`() {
        val client = RecordingClient { BookingDispatchResult.Success(1L) }
        val sent = booking("already", state = StagedBookingSyncState.SENT)
        val (summary, persisted) = run(listOf(sent, booking("fresh")), client)

        assertEquals(listOf("fresh"), client.invocations.map { it.localBookingId })
        assertEquals(1, summary.skippedAlreadySent)
        assertEquals(1, summary.attempted)
        // The SENT row was not persisted again at all - it was left completely alone.
        assertEquals(setOf("fresh"), persisted.keys)
    }

    @Test
    fun `a FAILED booking is retryable on a later pass`() {
        val client = RecordingClient { BookingDispatchResult.Success(1L) }
        val (summary, persisted) = run(listOf(booking("a", state = StagedBookingSyncState.FAILED)), client)
        assertEquals(1, summary.attempted)
        assertEquals(StagedBookingSyncState.SENT, persisted["a"]!!.syncState)
    }

    @Test
    fun `every booking is sent with the submitted checksheet's id`() {
        val client = RecordingClient { BookingDispatchResult.Success(1L) }
        run(listOf(booking("a"), booking("b")), client)
        assertEquals(listOf(CHECKSHEET_ID, CHECKSHEET_ID), client.checksheetIds)
    }

    // --- Robustness --------------------------------------------------------------------------------

    @Test
    fun `a client that throws is treated as a failure, never as a success`() {
        val client = object : BookingDispatchClient {
            override suspend fun dispatch(booking: StagedBooking, checksheetId: Int): BookingDispatchResult =
                throw RuntimeException("socket closed")
        }
        val (summary, persisted) = run(listOf(booking("a")), client)
        assertEquals(0, summary.sent)
        assertEquals(1, summary.failed)
        assertEquals(StagedBookingSyncState.FAILED, persisted["a"]!!.syncState)
    }

    @Test
    fun `each row is persisted as SENDING before its call, so a crash mid-flight is visible`() {
        val seen = mutableListOf<StagedBookingSyncState>()
        val client = object : BookingDispatchClient {
            override suspend fun dispatch(booking: StagedBooking, checksheetId: Int): BookingDispatchResult {
                seen += booking.syncState
                return BookingDispatchResult.Success(1L)
            }
        }
        run(listOf(booking("a")), client)
        assertEquals(listOf(StagedBookingSyncState.SENDING), seen)
    }

    @Test
    fun `an empty set of bookings reports a plain submitted message`() {
        val (summary, _) = run(emptyList(), RecordingClient { BookingDispatchResult.Success(1L) })
        assertEquals(0, summary.attempted)
        assertEquals("Checksheet submitted.", summary.message())
    }

    @Test
    fun `the client-side idempotency key is stable and is what gets sent`() {
        val client = RecordingClient { BookingDispatchResult.Failure("offline") }
        val original = booking("uuid-1")
        run(listOf(original), client)
        run(listOf(original.copy(syncState = StagedBookingSyncState.FAILED)), client)
        assertEquals(listOf("uuid-1", "uuid-1"), client.invocations.map { it.localBookingId })
    }
}
