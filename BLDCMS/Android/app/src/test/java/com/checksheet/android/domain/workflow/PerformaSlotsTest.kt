package com.checksheet.android.domain.workflow

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The common Pantograph source gives each physical slot seven alternative performas. The work list
 * must show ONE row per slot (the requirement), ask for the type before anything is started, resume
 * a type that has unsent local answers, and treat a type with a server checksheet as fixed - with
 * PT-1 and PT-2 never influencing each other.
 */
class PerformaSlotsTest {

    private val types = listOf(
        "Schunk - WBL 85 HR Make HRPT", "FTRTIL LX3600 make HRPT", "FTRTIL LX3800 make HRPT",
        "MERSEN MPS HR20 make HRPT", "MINEL HRP01 - V5 make HRPT",
        "IR03, AM92 & of Similar Design make Pantograph", "IR01, AM12 & of Similar Design make Pantograph",
    )
    private val pt1 = 87
    private val pt2 = 88

    private fun single(templateId: Int, name: String) = MinorScheduleWorkItem(
        applicabilityId = templateId * 10, templateId = templateId, templateName = name, sectionId = 9,
        equipmentId = null, isRequired = true, workflowStageType = WorkflowStageType.SCHEDULE_INSPECTION,
        state = WorkItemState.AVAILABLE, minorInspectionEquipmentId = templateId, slotLabel = name,
    )

    private fun alternative(slot: Int, index: Int, existing: Int? = null, state: WorkItemState = WorkItemState.AVAILABLE) =
        MinorScheduleWorkItem(
            applicabilityId = slot * 100 + index, templateId = slot * 100 + index,
            templateName = "Pantograph PT-${slot - 86} (${types[index]})", sectionId = 9, equipmentId = null,
            isRequired = true, workflowStageType = WorkflowStageType.SCHEDULE_INSPECTION, state = state,
            existingChecksheetId = existing, minorInspectionEquipmentId = slot,
            slotLabel = "Pantograph PT-${slot - 86}", performaVariant = types[index],
        )

    private fun serverList() = listOf(single(1, "FB PANEL/ CUBICLE")) +
        (0 until 7).map { alternative(pt1, it) } + (0 until 7).map { alternative(pt2, it) } +
        listOf(single(2, "Auxiliary Converter"))

    private fun slots(entries: List<InspectionEntry>) = entries.filterIsInstance<InspectionEntry.PerformaSlot>()

    @Test
    fun `27 - seven alternatives of a slot become one work-list row per physical slot`() {
        val entries = groupInspectionItems(serverList()) { false }

        assertEquals(4, entries.size)                                     // 2 singles + PT-1 + PT-2
        assertEquals(listOf("FB PANEL/ CUBICLE", "Pantograph PT-1", "Pantograph PT-2", "Auxiliary Converter"),
            entries.map { if (it is InspectionEntry.PerformaSlot) it.label else (it as InspectionEntry.Single).item.templateName })
        assertEquals(listOf(pt1, pt2), slots(entries).map { it.slotId })
        assertTrue(slots(entries).all { it.options.size == 7 })
    }

    @Test
    fun `28 - an untouched slot asks for the type first and offers all seven types`() {
        val slot = slots(groupInspectionItems(serverList()) { false }).first()

        assertEquals(SlotSelection.None, slot.selection)
        assertNull(slot.selectedItem)
        assertEquals(types, slot.options.map { it.performaVariant })
        assertEquals("Select Pantograph Type", typeSelectorTitle(slot.label))
        assertFalse(slot.canChangeType)
    }

    @Test
    fun `29 - a local draft resumes its own type directly`() {
        val drafted = alternative(pt1, 3).templateId                    // Mersen
        val slot = slots(groupInspectionItems(serverList()) { it == drafted }).first { it.slotId == pt1 }

        assertTrue(slot.selection is SlotSelection.LocalDraft)
        assertEquals("MERSEN MPS HR20 make HRPT", slot.selectedItem?.performaVariant)
        assertTrue(slot.canChangeType)                                   // only by explicit discard
    }

    @Test
    fun `31 - a server checksheet fixes the type and offers no change`() {
        // Once a checksheet exists the server offers only that performa for the slot.
        val list = listOf(alternative(pt1, 1, existing = 501, state = WorkItemState.DRAFT)) +
            (0 until 7).map { alternative(pt2, it) }
        val slot = slots(groupInspectionItems(list) { true }).first { it.slotId == pt1 }

        assertTrue(slot.selection is SlotSelection.ServerFixed)
        assertEquals("FTRTIL LX3600 make HRPT", slot.selectedItem?.performaVariant)
        assertFalse(slot.canChangeType)
        assertEquals(WorkItemState.DRAFT, slot.state)
    }

    @Test
    fun `31 - a server checksheet wins over a stale local draft of another type`() {
        val list = listOf(alternative(pt1, 5, existing = 900, state = WorkItemState.REJECTED))
        val slot = slots(groupInspectionItems(list) { true }).single()

        assertTrue(slot.selection is SlotSelection.ServerFixed)
        assertFalse(slot.canChangeType)
    }

    @Test
    fun `32 - a choice on PT-1 never selects or changes PT-2`() {
        val pt1Draft = alternative(pt1, 0).templateId
        val entries = slots(groupInspectionItems(serverList()) { it == pt1Draft })

        val (first, second) = entries
        assertEquals("Schunk - WBL 85 HR Make HRPT", first.selectedItem?.performaVariant)
        assertEquals(SlotSelection.None, second.selection)
        assertTrue(second.options.none { it.templateId == pt1Draft })
        assertTrue(first.templateIds.intersect(second.templateIds).isEmpty())
    }

    @Test
    fun `32 - PT-1 and PT-2 may carry different types at the same time`() {
        val a = alternative(pt1, 1).templateId
        val b = alternative(pt2, 6).templateId
        val (first, second) = slots(groupInspectionItems(serverList()) { it == a || it == b })

        assertEquals("FTRTIL LX3600 make HRPT", first.selectedItem?.performaVariant)
        assertEquals("IR01, AM12 & of Similar Design make Pantograph", second.selectedItem?.performaVariant)
    }

    @Test
    fun `items without alternative performas are left exactly as the server sent them`() {
        val plain = listOf(single(1, "A"), single(2, "B"))
        val entries = groupInspectionItems(plain) { true }

        assertEquals(plain, entries.map { (it as InspectionEntry.Single).item })
    }
}
