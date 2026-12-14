package com.checksheet.android.domain.checksheet

/**
 * What the technician is told after the server ACCEPTED a submission. Distinct from a draft (saved on the
 * device, retried later) and from a refusal (shown as the server's own reason - see ChecksheetSubmitError):
 *
 *  * provisional - a Test After accepted while maintenance is still running. A success, never an error; it
 *    becomes final only after a SHIFT Supervisor revalidates the readings once maintenance is complete.
 *  * final       - everything else the server accepted.
 *
 * The booking-dispatch summary (BookingDispatchSummary.message(), which always opens with "Checksheet submitted.")
 * contributes only its booking part, added after - never replacing - the submission result.
 */
object SubmitOutcome {
    const val FINAL = "Checksheet submitted successfully."
    const val PROVISIONAL =
        "Test After submitted provisionally. It becomes final after a SHIFT Supervisor revalidates the readings " +
            "once maintenance is complete."

    private const val DISPATCH_PREFIX = "Checksheet submitted."

    fun successMessage(provisional: Boolean, bookingDispatchMessage: String?): String {
        val base = if (provisional) PROVISIONAL else FINAL
        val bookings = bookingDispatchMessage.orEmpty().trim().removePrefix(DISPATCH_PREFIX).trim()
        return if (bookings.isEmpty()) base else "$base $bookings"
    }
}
