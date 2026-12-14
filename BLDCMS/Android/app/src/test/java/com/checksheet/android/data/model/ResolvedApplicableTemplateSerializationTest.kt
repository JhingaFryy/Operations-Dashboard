package com.checksheet.android.data.model

import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * The backend's resolver declares `section_id: Optional[int] = None`
 * (backend/app/schemas/checksheet_template_applicability.py). This DTO previously declared it as a
 * non-nullable Int, so a single null section_id anywhere in the array aborted decoding of the
 * whole GET /checksheet-applicability/resolve response with a SerializationException.
 *
 * The [Json] instance below is configured identically to the app's real one
 * (di/NetworkModule.provideJson: ignoreUnknownKeys = true, coerceInputValues = true), so these
 * assertions reflect the configuration Retrofit actually decodes with.
 */
class ResolvedApplicableTemplateSerializationTest {

    private val json = Json {
        ignoreUnknownKeys = true
        coerceInputValues = true
    }

    @Test
    fun `explicit null section_id decodes without throwing`() {
        val raw = """
            {"applicability_id": 1, "template_id": 10, "template_code": "TB-01",
             "template_name": "Test Before", "version": 2, "equipment_id": 100,
             "section_id": null, "technology": "IGBT", "is_required": true}
        """.trimIndent()

        val decoded = json.decodeFromString<ResolvedApplicableTemplate>(raw)

        assertNull(decoded.sectionId)
        assertEquals(1, decoded.applicabilityId)
        assertEquals(10, decoded.templateId)
    }

    @Test
    fun `omitted section_id decodes to null`() {
        val raw = """{"applicability_id": 2, "template_id": 11, "is_required": false}"""

        assertNull(json.decodeFromString<ResolvedApplicableTemplate>(raw).sectionId)
    }

    @Test
    fun `non-null section_id still decodes to its value`() {
        val raw = """{"applicability_id": 3, "template_id": 12, "section_id": 4, "is_required": true}"""

        assertEquals(4, json.decodeFromString<ResolvedApplicableTemplate>(raw).sectionId)
    }

    @Test
    fun `a list containing one null section_id row decodes every row`() {
        // The regression this whole change exists for: one bad row used to lose the entire list.
        val raw = """
            [{"applicability_id": 1, "template_id": 10, "section_id": 4, "is_required": true},
             {"applicability_id": 2, "template_id": 11, "section_id": null, "is_required": true},
             {"applicability_id": 3, "template_id": 12, "section_id": 5, "is_required": false}]
        """.trimIndent()

        val decoded = json.decodeFromString<List<ResolvedApplicableTemplate>>(raw)

        assertEquals(3, decoded.size)
        assertEquals(4, decoded[0].sectionId)
        assertNull(decoded[1].sectionId)
        assertEquals(5, decoded[2].sectionId)
    }
}
