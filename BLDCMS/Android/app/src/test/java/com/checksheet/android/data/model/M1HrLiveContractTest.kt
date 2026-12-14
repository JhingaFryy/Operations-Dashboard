package com.checksheet.android.data.model

import com.checksheet.android.renderer.FieldType
import com.checksheet.android.ui.checksheet.FormStateManager
import com.checksheet.android.ui.checksheet.checksheetPageSections
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * M1-HR Minor Inspection against responses captured read-only from the live backend (visit on IA0,
 * technician section M1-HR): GET /shed-visits/{id}/checksheet-work and
 * GET /templates/{id}?section_id=..&schedule_variant=IA0 for both pantograph performas and HLC-1.
 * Decoded with the app's real Json configuration (di/NetworkModule.provideJson).
 */
class M1HrLiveContractTest {

    private val json = Json {
        ignoreUnknownKeys = true
        coerceInputValues = true
    }

    private fun resource(name: String): String =
        requireNotNull(javaClass.classLoader?.getResource("live/m1hr/$name")) { "missing fixture $name" }.readText()

    private val work by lazy { json.decodeFromString<ChecksheetWorkResponse>(resource("checksheet_work_visit_ia0_m1hr.json")) }
    private val ftrtil by lazy { json.decodeFromString<ChecksheetTemplate>(resource("template_pantograph_ftrtil_ia0.json")) }
    private val schunk by lazy { json.decodeFromString<ChecksheetTemplate>(resource("template_pantograph_schunk_ia0.json")) }
    private val hlc by lazy { json.decodeFromString<ChecksheetTemplate>(resource("template_hlc1_ia0.json")) }

    @Test
    fun `work response keeps the real IA0 variant and server-provided equipment`() {
        assertEquals("MINOR", work.scheduleFamily)
        assertEquals("IA0", work.scheduleVariant)
        assertEquals(18, work.inspectionItems.size)
        assertTrue(work.inspectionItems.all { it.minorInspectionEquipmentId != null && it.minorInspectionEquipmentLabel != null })
    }

    @Test
    fun `each pantograph slot is offered once per make and the make is part of the display name`() {
        val pantographs = work.inspectionItems.filter { it.minorInspectionPerformaVariant != null }
        assertEquals(4, pantographs.size)
        for (item in pantographs) {
            assertTrue(item.isRequired)
            assertEquals("${item.minorInspectionEquipmentLabel} (${item.minorInspectionPerformaVariant})", item.displayName())
        }
        // The two makes of one slot are distinguishable, and use the server's own strings.
        val pt1 = pantographs.filter { it.minorInspectionEquipmentLabel == "HR Pantograph PT-1" }.map { it.displayName() }.toSet()
        assertEquals(2, pt1.size)
        assertTrue(pt1.any { "FTRTIL LX3600" in it })
        assertTrue(pt1.any { "Schunk" in it && "WBL 85 HR" in it })
    }

    @Test
    fun `HLC items are optional`() {
        val hlcItems = work.inspectionItems.filter { it.minorInspectionEquipmentLabel?.startsWith("HLC") == true }
        assertEquals(listOf("HLC-1", "HLC-2"), hlcItems.map { it.displayName() })
        assertTrue(hlcItems.none { it.isRequired })
    }

    @Test
    fun `pantograph metadata decodes and is grouped ahead of the checkpoints`() {
        val f = checksheetPageSections(ftrtil.fields, page = 1)
        assertEquals(listOf("PT Details"), f.metadataGroups.map { it.title })
        assertEquals(listOf("PT S.N.", "PT Mfg."), f.metadataGroups.single().fields.map { it.fieldLabel })

        val s = checksheetPageSections(schunk.fields, page = 1)
        assertEquals(listOf("PT Details", "PCU Details"), s.metadataGroups.map { it.title })
        assertEquals(listOf("PT S.N.", "PT Mfg.", "PCU S.N."), s.metadataGroups.flatMap { g -> g.fields.map { it.fieldLabel } })

        for (sections in listOf(f, s)) {
            val metadata = sections.metadataGroups.flatMap { it.fields }
            assertTrue(metadata.all { it.instanceMetadata && !it.required })
            assertTrue(sections.checkpoints.none { it.instanceMetadata })
            assertEquals(sections.metadataGroups.size + metadata.size, sections.metadataItemCount)
        }
    }

    @Test
    fun `group headings are containers, not editable checkpoint values`() {
        val groups = ftrtil.fields.filter { FieldType.fromBackendValue(it.fieldType) == FieldType.GROUP }
        assertTrue(groups.isNotEmpty())
        for (group in groups) {
            assertFalse(group.required)
            assertTrue(ftrtil.fields.any { it.parentFieldId == group.id })
        }
        // Children render inside their heading, never as separate top-level checking points.
        val topLevel = checksheetPageSections(ftrtil.fields, page = 1).checkpoints
        assertTrue(topLevel.none { it.parentFieldId != null })
    }

    @Test
    fun `blank metadata never blocks a completed checksheet`() {
        for (template in listOf(ftrtil, schunk, hlc)) {
            val manager = FormStateManager()
            manager.initialize(template.fields)
            template.fields
                .filter { !it.instanceMetadata && FieldType.fromBackendValue(it.fieldType) != FieldType.GROUP }
                .forEach { manager.setValue(it.id, "OK") }

            assertTrue(template.templateName, manager.validate(template.fields))
            assertTrue(template.fields.filter { it.instanceMetadata }.all { manager.getValue(it.id).isBlank() })
        }
    }

    @Test
    fun `HLC template has no metadata and the IA0 fetch resolves the IC checkpoint set`() {
        assertTrue(checksheetPageSections(hlc.fields, page = 1).metadataGroups.isEmpty())
        // Same slot on the live server: IA/IB return 21 checkpoints for FTRTIL, IC/IC0/IA0 return 32.
        val checkpoints = ftrtil.fields.count { !it.instanceMetadata && FieldType.fromBackendValue(it.fieldType) != FieldType.GROUP }
        assertEquals(32, checkpoints)
    }
}
