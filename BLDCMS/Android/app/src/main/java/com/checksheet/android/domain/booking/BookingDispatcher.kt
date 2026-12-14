package com.checksheet.android.domain.booking

/**
 * The shape of "send staged bookings to the backend", implemented for real as a pure state machine
 * over [StagedBookingSyncState], with the one network-touching seam ([BookingDispatchClient])
 * isolated behind an interface.
 *
 * The production binding is com.checksheet.android.data.booking.RemoteBookingDispatchClient
 * (BL-DCMS POST /bookings). The state machine here is independent of it and fully unit-tested.
 */
interface BookingDispatchClient {
    /**
     * Attempts to create one real booking from [booking].
     *
     * Implementations MUST NOT mutate local state - [dispatchStagedBookings] owns every transition.
     */
    suspend fun dispatch(booking: StagedBooking, checksheetId: Int): BookingDispatchResult
}

sealed class BookingDispatchResult {
    /** The backend acknowledged creating a booking. [remoteBookingId] is recorded for display only. */
    data class Success(val remoteBookingId: Long? = null) : BookingDispatchResult()

    /** The attempt was made and failed. The row stays retryable. */
    data class Failure(val message: String) : BookingDispatchResult()

    /**
     * No attempt was possible at all (no endpoint, missing contract). Distinct from [Failure]
     * because it is a *capability* gap, not a transient error, and the message shown says so.
     */
    data class Unavailable(val message: String) : BookingDispatchResult()
}


/**
 * Outcome of one dispatch pass over a draft's staged bookings.
 *
 * [checksheetSubmitted] is deliberately not modelled here: the checksheet's own transaction
 * completes independently and stays SUBMITTED whatever happens below (Part L).
 */
data class BookingDispatchSummary(
    /** Rows that were already SENT and were therefore skipped, never re-sent. */
    val skippedAlreadySent: Int = 0,
    val attempted: Int = 0,
    val sent: Int = 0,
    val failed: Int = 0,
    /** Rows that could not even be attempted because no submission service exists. */
    val unavailable: Int = 0
) {
    /** Rows still owing the backend a booking after this pass. */
    val pending: Int get() = failed + unavailable

    /**
     * Honest user-facing copy. Never claims a booking reached the Dashboard unless [sent] says so,
     * and never hides a pending count.
     */
    fun message(): String = when {
        attempted == 0 && skippedAlreadySent == 0 -> "Checksheet submitted."
        pending == 0 && sent > 0 -> "Checksheet submitted. $sent booking(s) sent."
        sent == 0 && pending > 0 -> "Checksheet submitted. $pending booking(s) still pending synchronization."
        else -> "Checksheet submitted. $sent booking(s) sent, $pending still pending synchronization."
    }
}

/**
 * Attempts to dispatch every not-yet-sent staged booking for one draft.
 *
 * Ordering and rules (all of Part L, implemented for real):
 *
 *  1. A row already in [StagedBookingSyncState.SENT] is **skipped entirely** - never re-dispatched,
 *     never deleted. With no server-side idempotency key
 *     a resend is safe (client_booking_id), but a SENT row has nothing left to send.
 *  2. Every other row is moved to SENDING and persisted *before* the call, so a process death
 *     mid-flight leaves visible evidence rather than a row that looks untouched.
 *  3. Success -> SENT (immutable from here on). Failure -> FAILED (retryable). Unavailable ->
 *     FAILED carrying its message, so it is retryable.
 *  4. One row's outcome never affects another's: a partial failure leaves the successes SENT and
 *     only the failures pending.
 *  5. Nothing is deleted. Ever. Not on success, not on failure.
 *
 * [persist] is called for every state transition (SENDING, then the terminal state) so the store
 * always reflects reality even if the process dies between rows.
 *
 * Pure apart from [client] and [persist]: fully unit-testable with a fake of each.
 */
suspend fun dispatchStagedBookings(
    bookings: List<StagedBooking>,
    /** The SUBMITTED Test Before / Test After checksheet these bookings were raised from. */
    checksheetId: Int,
    client: BookingDispatchClient,
    nowMillis: Long,
    persist: suspend (StagedBooking) -> Unit
): BookingDispatchSummary {
    var summary = BookingDispatchSummary(
        skippedAlreadySent = bookings.count { it.syncState == StagedBookingSyncState.SENT }
    )

    for (booking in bookings) {
        if (booking.syncState == StagedBookingSyncState.SENT) continue

        val sending = booking.copy(
            syncState = StagedBookingSyncState.SENDING,
            lastSyncMessage = null,
            updatedAtMillis = nowMillis
        )
        persist(sending)
        summary = summary.copy(attempted = summary.attempted + 1)

        val result = try {
            client.dispatch(sending, checksheetId)
        } catch (e: Exception) {
            // An implementation that throws is treated exactly like a reported failure: the row
            // stays local and retryable. It is never assumed to have succeeded.
            BookingDispatchResult.Failure("Unable to send this booking. It is still saved on this device.")
        }

        val settled = when (result) {
            is BookingDispatchResult.Success -> {
                summary = summary.copy(sent = summary.sent + 1)
                sending.copy(
                    syncState = StagedBookingSyncState.SENT,
                    lastSyncMessage = result.remoteBookingId?.let { "Sent (Dashboard booking #$it)." } ?: "Sent.",
                    updatedAtMillis = nowMillis
                )
            }
            is BookingDispatchResult.Failure -> {
                summary = summary.copy(failed = summary.failed + 1)
                sending.copy(
                    syncState = StagedBookingSyncState.FAILED,
                    lastSyncMessage = result.message,
                    updatedAtMillis = nowMillis
                )
            }
            is BookingDispatchResult.Unavailable -> {
                summary = summary.copy(unavailable = summary.unavailable + 1)
                sending.copy(
                    syncState = StagedBookingSyncState.FAILED,
                    lastSyncMessage = result.message,
                    updatedAtMillis = nowMillis
                )
            }
        }
        persist(settled)
    }

    return summary
}
