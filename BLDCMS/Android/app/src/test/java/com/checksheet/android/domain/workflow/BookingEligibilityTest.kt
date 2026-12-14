package com.checksheet.android.domain.workflow

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Add Booking eligibility and booking-source derivation - both pure functions over the constants
 * already in MinorScheduleWorkflow.kt. Nothing here reads a template name.
 */
class BookingEligibilityTest {

    @Test
    fun `TEST_BEFORE and TEST_AFTER are the booking-eligible checksheet types`() {
        assertTrue(isBookingEligible(ScheduleFamily.MINOR, WorkflowStageType.TEST_BEFORE))
        assertTrue(isBookingEligible(ScheduleFamily.MINOR, WorkflowStageType.TEST_AFTER))
        assertEquals(
            setOf(WorkflowStageType.TEST_BEFORE, WorkflowStageType.TEST_AFTER),
            BOOKING_ELIGIBLE_CHECKSHEET_TYPES
        )
    }

    @Test
    fun `Minor SCHEDULE_INSPECTION - the IA IB IC inspection checksheets - is NOT booking-eligible`() {
        // SCHEDULE_INSPECTION is the Minor workflow's own Inspection stage. It is NOT
        // TRIP_INSPECTION, and must not inherit TI's intended eligibility just because the two
        // names read alike. Every IA/IB/IC inspection checksheet is therefore ineligible.
        assertFalse(isBookingEligible(ScheduleFamily.MINOR, WorkflowStageType.SCHEDULE_INSPECTION))
        listOf(ScheduleVariant.IA, ScheduleVariant.IB, ScheduleVariant.IC).forEach { variant ->
            // The variant plays no part in eligibility at all; the stage alone decides.
            assertFalse(variant, isBookingEligible(ScheduleFamily.MINOR, WorkflowStageType.SCHEDULE_INSPECTION))
        }
    }

    @Test
    fun `Major IOH and TOH are never booking-eligible`() {
        // A Major checksheet carries no schedule family and no workflow stage at all.
        assertFalse(isBookingEligible(null, null))
        // Even a stage value alone, without MINOR, is not enough.
        assertFalse(isBookingEligible(null, WorkflowStageType.TEST_BEFORE))
        // ...and neither is an out-of-vocabulary family, including the app's own work types.
        assertFalse(isBookingEligible("MAJOR", WorkflowStageType.TEST_BEFORE))
        assertFalse(isBookingEligible("IOH", WorkflowStageType.TEST_BEFORE))
        assertFalse(isBookingEligible("TOH", WorkflowStageType.TEST_AFTER))
        assertFalse(isBookingEligible("IOH", WorkflowStageType.SCHEDULE_INSPECTION))
    }

    /**
     * STOP CONDITION 1, asserted rather than described.
     *
     * The brief asks for Add Booking on TRIP_INSPECTION (TI) and GENERAL_CHECKING (GC) too. Neither
     * exists as an authoritative checksheet/performa type anywhere in the BL-DCMS backend domain
     * model: `VALID_WORKFLOW_STAGE_TYPES` is exactly
     * ("TEST_BEFORE", "SCHEDULE_INSPECTION", "TEST_AFTER")
     * (backend/app/schemas/checksheet_header.py:22, backend/app/models/
     * checksheet_template_applicability.py:32), and a grep for TRIP_INSPECTION/GENERAL_CHECKING over
     * backend/app/ returns nothing.
     *
     * So this test does NOT and CANNOT assert "TI/GC are eligible" - there is no real value to pass
     * in. It asserts the honest consequence instead: the strings are not in the app's vocabulary and
     * are rejected like any other unknown stage, rather than being quietly aliased onto
     * SCHEDULE_INSPECTION. This is a stop condition being pinned down, not a feature passing.
     */
    @Test
    fun `TRIP_INSPECTION and GENERAL_CHECKING do not exist as checksheet types - STOP CONDITION 1`() {
        assertFalse(WorkflowStageType.ALL.contains("TRIP_INSPECTION"))
        assertFalse(WorkflowStageType.ALL.contains("GENERAL_CHECKING"))
        assertFalse(BOOKING_ELIGIBLE_CHECKSHEET_TYPES.contains("TRIP_INSPECTION"))
        assertFalse(BOOKING_ELIGIBLE_CHECKSHEET_TYPES.contains("GENERAL_CHECKING"))

        // Passing them in behaves like any other unrecognised value: not eligible, no source.
        assertFalse(isBookingEligible(ScheduleFamily.MINOR, "TRIP_INSPECTION"))
        assertFalse(isBookingEligible(ScheduleFamily.MINOR, "GENERAL_CHECKING"))
        assertNull(bookingSourceFor("TRIP_INSPECTION"))
        assertNull(bookingSourceFor("GENERAL_CHECKING"))
    }

    @Test
    fun `MINOR with an unknown stage is not eligible`() {
        assertFalse(isBookingEligible(ScheduleFamily.MINOR, null))
        assertFalse(isBookingEligible(ScheduleFamily.MINOR, "SHED_OUT"))
    }

    @Test
    fun `booking source is derived from the stage, one to one`() {
        assertEquals(BookingSource.TEST_BEFORE, bookingSourceFor(WorkflowStageType.TEST_BEFORE))
        // Minor Inspection checksheets never raise bookings: there is no source for them.
        assertNull(bookingSourceFor(WorkflowStageType.SCHEDULE_INSPECTION))
        assertEquals(BookingSource.TEST_AFTER, bookingSourceFor(WorkflowStageType.TEST_AFTER))
    }

    @Test
    fun `booking source is null outside the Minor Schedule workflow`() {
        assertNull(bookingSourceFor(null))
        assertNull(bookingSourceFor("LOG_BOOK"))
        assertNull(bookingSourceFor("MANUAL"))
    }

    /**
     * STOP CONDITION 2: Operations Dashboard has no TI/GC booking source, so none is invented here.
     * Its vocabulary is LOG_BOOK / TEST_BEFORE / SCHEDULE_INSPECTION / TEST_AFTER / MANUAL
     * (/opt/operations-dashboard/backend/app/schemas/booking_pool.py:18); the DB CHECK constraint
     * additionally permits only SPECIAL_CHECKING (app/db/models.py:225-229).
     */
    @Test
    fun `the source vocabulary matches Operations Dashboard's booking_source strings, with no invented values`() {
        assertEquals("TEST_BEFORE", BookingSource.TEST_BEFORE)
        assertEquals("TEST_AFTER", BookingSource.TEST_AFTER)

        val declared = BookingSource::class.java.declaredFields
            .mapNotNull { field -> field.also { it.isAccessible = true }.get(BookingSource) as? String }
            .toSet()
        val operationsDashboardVocabulary =
            setOf("LOG_BOOK", "TEST_BEFORE", "SCHEDULE_INSPECTION", "TEST_AFTER", "SPECIAL_CHECKING", "MANUAL")
        assertTrue(
            "every source this app can emit must exist in Operations Dashboard's own vocabulary",
            operationsDashboardVocabulary.containsAll(declared)
        )
        assertFalse(declared.contains("TRIP_INSPECTION"))
        assertFalse(declared.contains("GENERAL_CHECKING"))
    }
}
