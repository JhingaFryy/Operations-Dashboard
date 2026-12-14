package com.checksheet.android.domain.draft

import com.checksheet.android.domain.workflow.ScheduleFamily
import com.checksheet.android.domain.workflow.WorkflowStageType
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** The composite draft identity: stable for the same checksheet slot, distinct for different ones. */
class ChecksheetDraftContextTest {

    private fun major(employeeId: String = "EMP-A", equipmentId: Int? = 100) = ChecksheetDraftContext(
        employeeId = employeeId,
        templateId = 10,
        locomotiveId = 3,
        sectionId = 7,
        equipmentId = equipmentId,
        workType = "IOH"
    )

    private fun minor(stage: String, visit: Int = 88) = ChecksheetDraftContext(
        employeeId = "EMP-A",
        templateId = 10,
        locomotiveId = 3,
        sectionId = 7,
        equipmentId = 100,
        workType = "IA",
        shedVisitId = visit,
        scheduleFamily = ScheduleFamily.MINOR,
        scheduleVariant = "IA",
        workflowStageType = stage
    )

    @Test
    fun `the same context always produces the same key`() {
        assertEquals(major().draftKey, major().draftKey)
    }

    @Test
    fun `the key is never template id alone`() {
        assertTrue(major().draftKey.contains("loco=3"))
        assertTrue(major().draftKey.contains("sec=7"))
        assertTrue(major().draftKey.contains("eq=100"))
    }

    @Test
    fun `different technicians never share a key`() {
        assertNotEquals(major(employeeId = "EMP-A").draftKey, major(employeeId = "EMP-B").draftKey)
    }

    @Test
    fun `each Minor workflow stage is a separate draft`() {
        val keys = WorkflowStageType.ALL.map { minor(it).draftKey }.toSet()
        assertEquals(3, keys.size)
    }

    @Test
    fun `the same stage on a different shed visit is a separate draft`() {
        assertNotEquals(
            minor(WorkflowStageType.TEST_BEFORE, visit = 88).draftKey,
            minor(WorkflowStageType.TEST_BEFORE, visit = 89).draftKey
        )
    }

    @Test
    fun `Major and Minor for the same template never collide`() {
        assertNotEquals(major().draftKey, minor(WorkflowStageType.SCHEDULE_INSPECTION).draftKey)
    }

    private fun majorVisit(visit: Int, maintenanceType: String? = null, templateId: Int = 10) = ChecksheetDraftContext(
        employeeId = "EMP-A",
        templateId = templateId,
        locomotiveId = 3,
        sectionId = 7,
        equipmentId = 100,
        workType = "IOH",
        maintenanceType = maintenanceType,
        shedVisitId = visit,
        scheduleFamily = ScheduleFamily.MAJOR,
        scheduleVariant = "IOH"
    )

    @Test
    fun `two different Major IOH-TOH visits for the same loco-template-equipment never collide`() {
        // Task brief item 11: the same equipment/template on a different active shed visit (e.g. an
        // earlier IOH and a later TOH for the same locomotive) must produce distinct draft keys.
        assertNotEquals(majorVisit(visit = 100).draftKey, majorVisit(visit = 200).draftKey)
    }

    @Test
    fun `Overhauling and GC on the same equipment (Pattern C) never collide, even sharing a template id`() {
        // Task brief item 11: maintenanceType alone (not just templateId) must distinguish these,
        // since the schema defensively allows maintenanceType to be null/ambiguous.
        assertNotEquals(
            majorVisit(visit = 100, maintenanceType = "OVERHAUL", templateId = 25).draftKey,
            majorVisit(visit = 100, maintenanceType = "GC", templateId = 26).draftKey
        )
    }

    @Test
    fun `a null equipment id is represented explicitly rather than dropped`() {
        // M6-HR style equipment-less section: the key must still be well formed and distinct.
        assertNotEquals(major(equipmentId = null).draftKey, major(equipmentId = 100).draftKey)
        assertTrue(major(equipmentId = null).draftKey.contains("eq="))
    }
}
