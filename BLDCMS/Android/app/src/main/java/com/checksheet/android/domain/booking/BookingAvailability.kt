package com.checksheet.android.domain.booking

/**
 * Booking ownership, as enforced end to end (Android -> BL-DCMS -> Operations Dashboard).
 *
 *  * TEST_BEFORE / TEST_AFTER bookings are raised HERE, on the Test Before / Test After checksheet the
 *    technician is filling, staged on the device and sent only after that checksheet is SUBMITTED
 *    (BL-DCMS POST /bookings, which re-checks ownership, status and stage server-side).
 *  * SCHEDULE_INSPECTION (every Minor Inspection section/equipment checksheet - M1-HR, M2-HR and any
 *    future one) never raises a booking: no booking affordance is shown, no booking source exists
 *    for it, and BL-DCMS and Operations Dashboard both refuse one.
 *  * LOG_BOOK bookings are created on the Operations Dashboard only - never from this app.
 *
 * The data captured matches the Operations Dashboard Log Book booking form: the booking target is a
 * Loco Master equipment node chosen from the Loco Master hierarchy (never BL-DCMS / Minor Inspection
 * equipment, which is checksheet applicability), plus an Operations Dashboard defect type and the
 * technician's remarks. Section routing is decided by Operations Dashboard, never here.
 *
 * Idempotency: [StagedBooking.localBookingId] is sent as client_booking_id; a retry after a lost
 * acknowledgement returns the booking the first attempt created instead of creating another.
 *
 * TRIP_INSPECTION / GENERAL_CHECKING are not checksheet types in BL-DCMS and are out of scope here.
 */

/** A staged booking without a chosen equipment node or defect type (e.g. staged before v3). */
const val BOOKING_INCOMPLETE_MESSAGE: String =
    "Choose the equipment and defect type for this booking before it can be sent. It is still saved on this device."
