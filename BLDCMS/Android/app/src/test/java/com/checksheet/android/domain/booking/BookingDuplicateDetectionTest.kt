package com.checksheet.android.domain.booking

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * The duplicate-detection rule (brief Part G): a pure, deterministic comparison of
 * (equipment identity, normalized remarks) within one local draft. No fuzzy or semantic matching.
 */
class BookingDuplicateDetectionTest {

    private fun booking(
        id: String,
        equipmentId: Int?,
        remarks: String,
        defectType: String = "Air leak"
    ) = StagedBooking(
        localBookingId = id,
        draftKey = "emp=EMP-A|tpl=10",
        employeeId = "EMP-A",
        bldcmsEquipmentId = equipmentId,
        defectType = defectType,
        remarks = remarks
    )

    // --- Normalization ------------------------------------------------------------------------

    @Test
    fun `normalization trims, collapses internal whitespace and ignores case`() {
        assertEquals("air leak at bp coupling", normalizeBookingRemarks("  Air   Leak\tat  BP\ncoupling  "))
        assertEquals("air leak", normalizeBookingRemarks("AIR LEAK"))
        assertEquals("air leak", normalizeBookingRemarks("air leak"))
        assertEquals("", normalizeBookingRemarks("   \t\n "))
    }

    @Test
    fun `normalization is conservative - punctuation and wording are NOT normalized away`() {
        // Deliberately different: anything more aggressive would start merging distinct defects.
        assertNotNull(normalizeBookingRemarks("air leak."))
        assert(normalizeBookingRemarks("air leak.") != normalizeBookingRemarks("air leak"))
        assert(normalizeBookingRemarks("leaking air") != normalizeBookingRemarks("air leaking"))
    }

    // --- The three cases from the brief ---------------------------------------------------------

    @Test
    fun `same equipment plus same normalized remarks is a duplicate`() {
        val existing = listOf(booking("a", 100, "Air leak at BP coupling"))
        val candidate = booking("b", 100, "  air   LEAK  at bp   coupling ")
        assertEquals("a", findDuplicateStagedBooking(existing, candidate)?.localBookingId)
    }

    @Test
    fun `same equipment plus different remarks is allowed - two distinct defects`() {
        val existing = listOf(booking("a", 100, "Air leak at BP coupling"))
        assertNull(findDuplicateStagedBooking(existing, booking("b", 100, "Loose mounting bolt")))
    }

    @Test
    fun `different equipment plus the same remarks is allowed`() {
        val existing = listOf(booking("a", 100, "Air leak"))
        assertNull(findDuplicateStagedBooking(existing, booking("b", 101, "Air leak")))
    }

    @Test
    fun `many bookings on one piece of equipment are legitimate - no uniqueness on equipment alone`() {
        var staged = listOf<StagedBooking>()
        listOf("Air leak", "Loose bolt", "Cracked hose", "Worn brush").forEachIndexed { i, remark ->
            val candidate = booking("id-$i", 100, remark)
            assertNull(remark, findDuplicateStagedBooking(staged, candidate))
            staged = staged + candidate
        }
        assertEquals(4, staged.size)
    }

    @Test
    fun `a booking is never a duplicate of itself - editing without changing remarks is allowed`() {
        val original = booking("a", 100, "Air leak")
        val edited = original.copy(defectType = "Pneumatic")
        assertNull(findDuplicateStagedBooking(listOf(original), edited))
    }

    @Test
    fun `editing a booking onto another booking's remarks IS a duplicate`() {
        val existing = listOf(booking("a", 100, "Air leak"), booking("b", 100, "Loose bolt"))
        val edited = booking("b", 100, "AIR  LEAK")
        assertEquals("a", findDuplicateStagedBooking(existing, edited)?.localBookingId)
    }

    @Test
    fun `the defect type is deliberately NOT part of the duplicate key`() {
        // The brief specifies remarks + equipment. Two rows differing only by defect type on the
        // same equipment with the same remarks are the same defect written twice.
        val existing = listOf(booking("a", 100, "Air leak", defectType = "Pneumatic"))
        val candidate = booking("b", 100, "Air leak", defectType = "Mechanical")
        assertNotNull(findDuplicateStagedBooking(existing, candidate))
    }

    @Test
    fun `equipment-less checksheets share one equipment bucket rather than inventing a distinction`() {
        val existing = listOf(booking("a", null, "Air leak"))
        assertEquals("none", existing.single().equipmentDuplicateKey)
        assertNotNull(findDuplicateStagedBooking(existing, booking("b", null, "air leak")))
        // ...but a row that DOES carry an equipment id is a different bucket.
        assertNull(findDuplicateStagedBooking(existing, booking("c", 100, "air leak")))
    }

    @Test
    fun `an authoritative Loco Master node id would take precedence in the key if one ever existed`() {
        val withNode = booking("a", 100, "Air leak").copy(equipmentNodeId = 5555L)
        assertEquals("node:5555", withNode.equipmentDuplicateKey)
        assertEquals("bldcms:100", booking("b", 100, "Air leak").equipmentDuplicateKey)
        // The two id spaces are unrelated, so they must never collide into one bucket.
        assertNull(findDuplicateStagedBooking(listOf(withNode), booking("b", 100, "Air leak")))
    }
}
