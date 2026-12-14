package com.checksheet.android.domain.checksheet

import com.checksheet.android.data.model.ChecksheetHeaderResponse
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SubmitOutcomeTest {
    private val json = Json { ignoreUnknownKeys = true }

    @Test
    fun `a provisional Test After submission is a success with its own message`() {
        val msg = SubmitOutcome.successMessage(provisional = true, bookingDispatchMessage = "Checksheet submitted.")
        assertEquals(SubmitOutcome.PROVISIONAL, msg)
        assertFalse(msg.contains("Unable"))
    }

    @Test
    fun `a final submission keeps the plain success message`() {
        assertEquals(SubmitOutcome.FINAL, SubmitOutcome.successMessage(false, null))
        assertEquals(SubmitOutcome.FINAL, SubmitOutcome.successMessage(false, "Checksheet submitted."))
    }

    @Test
    fun `booking results are added after the submission result, never replacing it`() {
        assertEquals("${SubmitOutcome.PROVISIONAL} 2 booking(s) sent.",
            SubmitOutcome.successMessage(true, "Checksheet submitted. 2 booking(s) sent."))
        assertEquals("${SubmitOutcome.FINAL} 1 booking(s) still pending synchronization.",
            SubmitOutcome.successMessage(false, "Checksheet submitted. 1 booking(s) still pending synchronization."))
    }

    @Test
    fun `the server's status response is read, old and new shapes alike`() {
        val provisional = json.decodeFromString(ChecksheetHeaderResponse.serializer(),
            """{"id": 13057, "status": "SUBMITTED", "ta_submission_provisional": true, "values": []}""")
        assertEquals(13057, provisional.id)
        assertEquals("SUBMITTED", provisional.status)
        assertTrue(provisional.taSubmissionProvisional)
        val older = json.decodeFromString(ChecksheetHeaderResponse.serializer(), """{"id": 5}""")
        assertFalse(older.taSubmissionProvisional)
    }
}
