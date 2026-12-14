package com.checksheet.android.ui.minorschedule

import androidx.lifecycle.SavedStateHandle
import com.checksheet.android.data.model.ActiveShedVisit
import com.checksheet.android.data.model.ChecksheetWorkResponse
import com.checksheet.android.data.model.InspectionWorkItem
import com.checksheet.android.domain.draft.ChecksheetDraftContext
import com.checksheet.android.domain.draft.LocalChecksheetDraft
import com.checksheet.android.domain.repository.ShedVisitRepository
import com.checksheet.android.domain.workflow.InspectionEntry
import com.checksheet.android.domain.workflow.SlotSelection
import com.checksheet.android.domain.workflow.WorkflowStageType
import com.checksheet.android.ui.checksheet.FakeChecksheetDraftStore
import com.checksheet.android.ui.checksheet.FixedEmployeeProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/**
 * The work-list flow for a physical Pantograph slot: slot -> "Select Pantograph Type" -> performa,
 * resuming a drafted type directly, and changing type only through the explicit, confirmed
 * "Discard draft and change type" action - which deletes that slot's unsent local answers and
 * nothing else.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class PantographTypeSelectionViewModelTest {

    private val dispatcher = StandardTestDispatcher()
    private lateinit var repository: FakeRepository
    private lateinit var drafts: FakeChecksheetDraftStore

    private val visit = 55
    private val pt1 = 126
    private val pt2 = 127
    private val types = listOf(
        "Schunk - WBL 85 HR Make HRPT", "FTRTIL LX3600 make HRPT", "FTRTIL LX3800 make HRPT",
        "MERSEN MPS HR20 make HRPT", "MINEL HRP01 - V5 make HRPT",
        "IR03, AM92 & of Similar Design make Pantograph", "IR01, AM12 & of Similar Design make Pantograph",
    )

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
        repository = FakeRepository()
        drafts = FakeChecksheetDraftStore()
    }

    @After
    fun tearDown() = Dispatchers.resetMain()

    private fun template(slot: Int, index: Int) = slot * 100 + index

    private fun item(slot: Int, index: Int, existingId: Int? = null, status: String? = null) = InspectionWorkItem(
        applicabilityId = template(slot, index) * 10, templateId = template(slot, index),
        templateName = "M1-HR Minor Inspection - Pantograph PT-${slot - 125} (${types[index]})", sectionId = 9,
        isRequired = true, existingChecksheetId = existingId, existingStatus = status,
        minorInspectionEquipmentId = slot, minorInspectionEquipmentCode = "HRPT_PT_${slot - 125}",
        minorInspectionEquipmentName = "Pantograph PT-${slot - 125}",
        minorInspectionEquipmentLabel = "Pantograph PT-${slot - 125}", minorInspectionPerformaVariant = types[index],
    )

    private fun response(items: List<InspectionWorkItem>) = ChecksheetWorkResponse(
        shedVisitId = visit, locoNumber = "22560", scheduleFamily = "MINOR", scheduleVariant = "IB",
        technology = "CONVENTIONAL", sectionId = 9, sectionName = "M1-HR", isShiftSection = false,
        configured = true, inspectionItems = items,
    )

    private fun everyType() = (0 until 7).map { item(pt1, it) } + (0 until 7).map { item(pt2, it) }

    private suspend fun draft(templateId: Int, visitId: Int = visit, employee: String = "EMP-A") = drafts.save(
        LocalChecksheetDraft(
            context = ChecksheetDraftContext(
                employeeId = employee, templateId = templateId, locomotiveId = 1, sectionId = 9, equipmentId = null,
                workType = "IB", shedVisitId = visitId, scheduleFamily = "MINOR", scheduleVariant = "IB",
                workflowStageType = WorkflowStageType.SCHEDULE_INSPECTION,
            ),
            values = mapOf(1 to "Done"),
        )
    )

    private fun viewModel() = MinorScheduleViewModel(
        repository, drafts, FixedEmployeeProvider("EMP-A"),
        SavedStateHandle(mapOf("locomotiveId" to "1", "shedVisitId" to "$visit", "locomotiveNumber" to "22560",
                               "locomotiveType" to "WAP4")),
    )

    private fun MinorScheduleUiState.slot(id: Int) = performaSlot(id)!!

    @Test
    fun `27 - the work list shows Pantograph PT-1 and PT-2 as two rows, not fourteen`() = runTest {
        repository.response = response(everyType())
        val vm = viewModel(); advanceUntilIdle()

        val entries = vm.uiState.value.inspectionEntries
        assertEquals(2, entries.size)
        assertEquals(listOf("Pantograph PT-1", "Pantograph PT-2"),
            entries.map { (it as InspectionEntry.PerformaSlot).label })
    }

    @Test
    fun `28 - tapping an untouched slot opens the selector with seven types`() = runTest {
        repository.response = response(everyType())
        val vm = viewModel(); advanceUntilIdle()

        vm.openTypeSelector(pt1)

        val state = vm.uiState.value
        assertEquals(pt1, state.typeSelectorSlotId)
        assertEquals(types, state.slot(pt1).options.map { it.performaVariant })
    }

    @Test
    fun `29 - a drafted type resumes directly and never reopens the selector`() = runTest {
        draft(template(pt1, 2))                                          // LX3800 on PT-1
        repository.response = response(everyType())
        val vm = viewModel(); advanceUntilIdle()

        vm.openTypeSelector(pt1)

        val slot = vm.uiState.value.slot(pt1)
        assertNull(vm.uiState.value.typeSelectorSlotId)
        assertEquals("FTRTIL LX3800 make HRPT", slot.selectedItem?.performaVariant)
        assertTrue(slot.selection is SlotSelection.LocalDraft)
    }

    @Test
    fun `30 - discard and change type deletes the old local draft and reopens the selector`() = runTest {
        draft(template(pt1, 2))                                          // PT-1 LX3800 - to be discarded
        draft(template(pt2, 5))                                          // PT-2 IR03 - must survive
        draft(template(pt1, 2), visitId = 999)                           // same type, another visit - must survive
        repository.response = response(everyType())
        val vm = viewModel(); advanceUntilIdle()

        vm.requestDiscardAndChangeType(pt1)
        assertEquals(pt1, vm.uiState.value.discardConfirmSlotId)          // explicit confirmation first
        vm.confirmDiscardAndChangeType(); advanceUntilIdle()

        val remaining = drafts.rows.values.map { it.context.shedVisitId to it.context.templateId }.toSet()
        assertEquals(setOf(visit to template(pt2, 5), 999 to template(pt1, 2)), remaining)
        val state = vm.uiState.value
        assertNull(state.discardConfirmSlotId)
        assertEquals(pt1, state.typeSelectorSlotId)                       // choose again
        assertEquals(SlotSelection.None, state.slot(pt1).selection)
        assertEquals("IR03, AM92 & of Similar Design make Pantograph", state.slot(pt2).selectedItem?.performaVariant)
    }

    @Test
    fun `30 - cancelling the confirmation keeps the draft`() = runTest {
        draft(template(pt1, 0))
        repository.response = response(everyType())
        val vm = viewModel(); advanceUntilIdle()

        vm.requestDiscardAndChangeType(pt1)
        vm.cancelDiscardAndChangeType(); advanceUntilIdle()

        assertEquals(1, drafts.rows.size)
        assertNull(vm.uiState.value.discardConfirmSlotId)
        assertTrue(vm.uiState.value.slot(pt1).selection is SlotSelection.LocalDraft)
    }

    @Test
    fun `31 - a server checksheet fixes the type - no selector, no discard`() = runTest {
        draft(template(pt1, 1))
        repository.response = response(listOf(item(pt1, 1, existingId = 700, status = "DRAFT")) +
            (0 until 7).map { item(pt2, it) })
        val vm = viewModel(); advanceUntilIdle()

        vm.openTypeSelector(pt1)
        vm.requestDiscardAndChangeType(pt1)
        vm.confirmDiscardAndChangeType(); advanceUntilIdle()

        val state = vm.uiState.value
        assertTrue(state.slot(pt1).selection is SlotSelection.ServerFixed)
        assertNull(state.typeSelectorSlotId)
        assertNull(state.discardConfirmSlotId)
        assertEquals(1, drafts.rows.size)                                 // nothing deleted
    }

    @Test
    fun `32 - PT-1 and PT-2 drafts are independent`() = runTest {
        draft(template(pt1, 0))
        repository.response = response(everyType())
        val vm = viewModel(); advanceUntilIdle()

        vm.openTypeSelector(pt2)

        val state = vm.uiState.value
        assertEquals(pt2, state.typeSelectorSlotId)                       // PT-2 still asks for its type
        assertEquals(SlotSelection.None, state.slot(pt2).selection)
        assertEquals("Schunk - WBL 85 HR Make HRPT", state.slot(pt1).selectedItem?.performaVariant)
    }

    private class FakeRepository : ShedVisitRepository {
        var response: ChecksheetWorkResponse? = null
        override suspend fun getActiveShedVisits(scheduleFamily: String?): List<ActiveShedVisit> =
            throw UnsupportedOperationException("not used by this test")
        override suspend fun getChecksheetWork(shedVisitId: Int): ChecksheetWorkResponse =
            response ?: throw IllegalStateException("no response configured")
    }
}
