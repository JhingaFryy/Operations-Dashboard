package com.checksheet.android.domain.booking

/**
 * Deterministic, LOCAL-ONLY duplicate detection for staged bookings (Part G of the brief).
 *
 * Scope, precisely:
 *
 *  * It compares only bookings staged **within the same local checksheet draft**. It says nothing
 *    about bookings on the server, on another draft, or from another technician.
 *  * It is a pure text/identifier comparison. There is deliberately **no** fuzzy matching, no
 *    stemming, no similarity scoring, no semantic comparison of any kind.
 *  * It solves technician double-entry ("did I already write this one down?"). It is **not** an
 *    idempotency mechanism and must never be presented as one - a network retry after a
 *    successful-but-unacknowledged create is a completely separate problem, still unsolved; see
 *    client_booking_id idempotency (a different concern: retransmission of one row).
 *
 * Multiple bookings against the same equipment are legitimate and explicitly allowed (Part F): the
 * key is (equipment, normalized remarks), never equipment alone.
 */

/**
 * Conservative remarks normalization used for duplicate comparison only.
 *
 * Trims, collapses every run of internal whitespace (spaces, tabs, newlines) to a single space, and
 * lowercases. Nothing else - no punctuation stripping, no spelling normalization - because anything
 * more aggressive would start silently merging genuinely different defects.
 *
 * The technician's original text is always stored and displayed verbatim; this normalized form is
 * never persisted or shown.
 */
fun normalizeBookingRemarks(remarks: String): String =
    remarks.trim().replace(Regex("\\s+"), " ").lowercase()

/**
 * The full duplicate key for one staged booking: its equipment identity plus its normalized remarks.
 */
fun bookingDuplicateKey(booking: StagedBooking): Pair<String, String> =
    booking.equipmentDuplicateKey to normalizeBookingRemarks(booking.remarks)

/**
 * Returns the already-staged booking that [candidate] duplicates, or null if it is genuinely new.
 *
 * [existing] must already be scoped to the candidate's own draft. A row whose `localBookingId`
 * equals the candidate's is skipped, so editing a booking without changing its remarks does not
 * report the row as a duplicate of itself.
 *
 * Truth table this encodes (all three from the brief):
 *  * same equipment + same normalized remarks   -> duplicate (rejected)
 *  * same equipment + different remarks          -> allowed (two distinct defects)
 *  * different equipment + same remarks          -> allowed
 */
fun findDuplicateStagedBooking(
    existing: List<StagedBooking>,
    candidate: StagedBooking
): StagedBooking? {
    val key = bookingDuplicateKey(candidate)
    return existing.firstOrNull { it.localBookingId != candidate.localBookingId && bookingDuplicateKey(it) == key }
}

/** User-facing copy shown when [findDuplicateStagedBooking] rejects a staging attempt. */
const val BOOKING_DUPLICATE_MESSAGE: String =
    "A booking with the same remarks already exists for this equipment. Edit the existing booking instead."
