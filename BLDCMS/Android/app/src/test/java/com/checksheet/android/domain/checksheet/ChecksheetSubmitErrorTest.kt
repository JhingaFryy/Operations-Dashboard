package com.checksheet.android.domain.checksheet

import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import retrofit2.HttpException
import retrofit2.Response

/**
 * What a technician is told when BL-DCMS refuses a submission.
 *
 * Two rules are pinned here: a refusal the backend states in its own structured form is passed
 * through so the reason is actionable (wrong locomotive model, a stage still locked, work already
 * taken); anything else - an unrecognised body, an HTML page, a database message - is replaced by
 * a neutral sentence, so no internal detail can ever be rendered on the screen.
 */
class ChecksheetSubmitErrorTest {

    private val json = Json { ignoreUnknownKeys = true }

    private fun error(status: Int, body: String) = HttpException(
        Response.error<Any>(status, body.toResponseBody("application/json".toMediaType()))
    )

    private fun parse(status: Int, body: String) = ChecksheetSubmitError.from(error(status, body), json)

    @Test
    fun `409 already submitted is passed through and marks the work as gone`() {
        val result = parse(409, """{"detail":{"code":"CHECKSHEET_ALREADY_SUBMITTED",""" +
            """"message":"This checksheet has already been submitted for this shed visit.",""" +
            """"existing_checksheet_id":41,"existing_status":"SUBMITTED"}}""")!!

        assertEquals("CHECKSHEET_ALREADY_SUBMITTED", result.code)
        assertEquals("This checksheet has already been submitted for this shed visit.", result.message)
        assertEquals(41, result.existingChecksheetId)
        assertEquals("SUBMITTED", result.existingStatus)
        assertTrue(result.workNoLongerAvailable)
    }

    @Test
    fun `409 existing draft is passed through but is not gone work`() {
        val result = parse(409, """{"detail":{"code":"CHECKSHEET_ALREADY_EXISTS",""" +
            """"message":"A checksheet for this work already exists for this shed visit.",""" +
            """"existing_checksheet_id":7,"existing_status":"DRAFT"}}""")!!

        assertEquals(7, result.existingChecksheetId)
        assertFalse(result.workNoLongerAvailable)
    }

    @Test
    fun `409 test after locked explains the gate`() {
        val result = parse(409, """{"detail":{"code":"TEST_AFTER_LOCKED",""" +
            """"message":"Test After stays locked until the Minor Inspection is complete."}}""")!!

        assertEquals("Test After stays locked until the Minor Inspection is complete.", result.message)
        assertFalse(result.workNoLongerAvailable)
    }

    @Test
    fun `400 wrong locomotive model is explained, not shown as a generic failure`() {
        val result = parse(400, """{"detail":"Selected equipment does not match the locomotive's model."}""")!!

        assertTrue(result.message.contains("different locomotive model"))
        assertNull(result.code)
    }

    @Test
    fun `400 template not belonging to the equipment is explained`() {
        val result = parse(400, """{"detail":"Selected template does not belong to the selected equipment."}""")!!

        assertTrue(result.message.contains("does not belong to the selected equipment"))
    }

    @Test
    fun `400 field ownership refusal keeps the server's own wording`() {
        val result = parse(400, """{"detail":{"code":"FIELD_NOT_IN_TEMPLATE",""" +
            """"message":"Values were supplied for fields that do not belong to this checksheet's template.",""" +
            """"field_ids":[91,92]}}""")!!

        assertEquals("FIELD_NOT_IN_TEMPLATE", result.code)
        assertTrue(result.message.contains("do not belong to this checksheet's template"))
    }

    @Test
    fun `400 unconfigured template is explained`() {
        val result = parse(400, """{"detail":{"code":"TEMPLATE_NOT_APPLICABLE",""" +
            """"message":"This checksheet is not configured for this locomotive's technology and this schedule."}}""")!!

        assertEquals("TEMPLATE_NOT_APPLICABLE", result.code)
    }

    @Test
    fun `400 missing required values is shown verbatim because it names the fields`() {
        val result = parse(400, """{"detail":"Missing required field values: Oil level, Brake pressure"}""")!!

        assertEquals("Missing required field values: Oil level, Brake pressure", result.message)
    }

    @Test
    fun `400 unresolved major work is explained`() {
        val result = parse(400, """{"detail":"This equipment/template/maintenance_type combination is""" +
            """ not Major work resolved for section M4-HR. Major checksheets may only be created for""" +
            """ work the shed's Major configuration actually defines."}""")!!

        assertTrue(result.message.contains("not part of this shed's Major schedule configuration"))
    }

    @Test
    fun `400 invalid workflow stage transition is explained`() {
        val result = parse(400, """{"detail":"Invalid status transition from SUBMITTED to SUBMITTED"}""")!!

        assertTrue(result.message.contains("no longer in a state that can be submitted"))
    }

    @Test
    fun `422 is reported as a stale request, never as server detail`() {
        val result = parse(422, """{"detail":[{"loc":["body","values",0,"field_id"],""" +
            """"msg":"Input should be a valid integer","type":"int_type"}]}""")!!

        assertEquals(ChecksheetSubmitError.STALE_REQUEST, result.message)
        assertNull(result.code)
    }

    @Test
    fun `an unrecognised 400 string is replaced by the generic message`() {
        val result = parse(400, """{"detail":"psycopg2.errors.UniqueViolation: duplicate key value""" +
            """ violates unique constraint \"uq_checksheet\" in /opt/app/services/checksheet.py"}""")!!

        assertEquals(ChecksheetSubmitError.GENERIC, result.message)
        assertFalse(result.message.contains("psycopg2"))
    }

    @Test
    fun `an unknown structured code does not leak its message`() {
        val result = parse(400, """{"detail":{"code":"INTERNAL_DEBUG","message":"SELECT * FROM users"}}""")!!

        assertEquals(ChecksheetSubmitError.GENERIC, result.message)
    }

    @Test
    fun `an html error page is replaced by the generic message`() {
        val result = parse(400, "<html><body>502 Bad Gateway nginx/1.24.0</body></html>")!!

        assertEquals(ChecksheetSubmitError.GENERIC, result.message)
    }

    @Test
    fun `an empty body is replaced by the generic message`() {
        val result = parse(409, "")!!

        assertEquals(ChecksheetSubmitError.GENERIC, result.message)
        assertFalse(result.workNoLongerAvailable)
    }

    @Test
    fun `statuses this does not speak for are left to the caller`() {
        assertNull(parse(500, """{"detail":"Internal Server Error"}"""))
        assertNull(parse(403, """{"detail":"Access denied"}"""))
    }

    // ============================== checking points outside the visit's schedule (production) ==

    @Test
    fun `the legacy out-of-schedule refusal is explained, not shown as a generic failure`() {
        // What older servers sent, and what technicians saw as "Unable to submit the checksheet".
        val result = parse(400, """{"detail":"Values supplied for checkpoints that do not apply to schedule IB: field ids [19643]."}""")

        assertNotNull(result)
        assertNotEquals(ChecksheetSubmitError.GENERIC, result!!.message)
        assertTrue(result.message.contains("not part of this loco's schedule"))
        assertFalse(result.workNoLongerAvailable)
        // The raw field ids are never put on the screen.
        assertFalse(result.message.contains("19643"))
    }

    @Test
    fun `a structured out-of-schedule refusal shows the server's own message`() {
        val result = parse(400, """{"detail":{"code":"CHECKPOINT_NOT_IN_SCHEDULE","message":"This checksheet has entries for checking points that are not part of schedule IB. Reopen the checksheet from the work list and submit again."}}""")

        assertNotNull(result)
        assertEquals("CHECKPOINT_NOT_IN_SCHEDULE", result!!.code)
        assertTrue(result.message.contains("not part of schedule IB"))
    }

}
