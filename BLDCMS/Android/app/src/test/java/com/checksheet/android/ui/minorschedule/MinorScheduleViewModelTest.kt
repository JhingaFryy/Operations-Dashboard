package com.checksheet.android.ui.minorschedule

import androidx.lifecycle.SavedStateHandle
import com.checksheet.android.data.model.ActiveShedVisit
import com.checksheet.android.data.model.CheckAvailability
import com.checksheet.android.data.model.ChecksheetWorkResponse
import com.checksheet.android.data.model.InspectionWorkItem
import com.checksheet.android.domain.draft.ChecksheetDraftContext
import com.checksheet.android.domain.draft.LocalChecksheetDraft
import com.checksheet.android.domain.repository.ShedVisitRepository
import com.checksheet.android.domain.workflow.WorkItemState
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
import kotlinx.serialization.SerializationException
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import retrofit2.HttpException
import retrofit2.Response

/**
 * Covers the checksheet work-queue screen (task brief): its ViewModel is a thin, purely-rendering
 * layer over GET /shed-visits/{id}/checksheet-work - it must render the server's response exactly
 * (SHIFT gets only TEST_BEFORE/TEST_AFTER, non-SHIFT gets only Inspection items, Test After
 * availability/locked_reason come verbatim from the response), and it must keep configured=false,
 * "configured but nothing assigned", network failure and 403 as four distinct, non-collapsing
 * states.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class MinorScheduleViewModelTest {

    private val dispatcher = StandardTestDispatcher()

    private lateinit var shedVisitRepository: FakeShedVisitRepository
    private lateinit var draftStore: FakeChecksheetDraftStore

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
        shedVisitRepository = FakeShedVisitRepository()
        draftStore = FakeChecksheetDraftStore()
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private fun savedState() = SavedStateHandle(
        mapOf(
            "locomotiveId" to "1",
            "shedVisitId" to "55",
            "locomotiveNumber" to "12345",
            "locomotiveType" to "WAG9"
        )
    )

    private fun createViewModel() = MinorScheduleViewModel(
        shedVisitRepository,
        draftStore,
        FixedEmployeeProvider("EMP-A"),
        savedState()
    )

    private fun shiftResponse(
        testBefore: CheckAvailability? = CheckAvailability(
            workflowStageType = WorkflowStageType.TEST_BEFORE,
            applicabilityId = 1,
            templateId = 10,
            templateName = "Test Before",
            available = true
        ),
        testAfter: CheckAvailability? = CheckAvailability(
            workflowStageType = WorkflowStageType.TEST_AFTER,
            applicabilityId = 2,
            templateId = 11,
            templateName = "Test After",
            available = false,
            lockedReason = "Available after Test Before and all required Inspection checksheets are submitted."
        ),
        configured: Boolean = true,
        message: String? = null
    ) = ChecksheetWorkResponse(
        shedVisitId = 55,
        locoNumber = "12345",
        scheduleFamily = "MINOR",
        scheduleVariant = "IA",
        technology = "AC",
        sectionId = 3,
        sectionName = "SHIFT",
        isShiftSection = true,
        configured = configured,
        message = message,
        testBefore = testBefore,
        testAfter = testAfter,
        inspectionItems = emptyList()
    )

    @Test
    fun `SHIFT technician renders only server TB and TA, never inspection items`() = runTest {
        shedVisitRepository.response = shiftResponse()
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertNull(state.errorMessage)
        assertTrue(state.isShiftSection)
        assertTrue(state.testBeforeItems.isNotEmpty())
        assertTrue(state.testAfterItems.isNotEmpty())
        assertTrue(state.inspectionItems.isEmpty())
    }

    @Test
    fun `minor inspection directory equipment renders as code - name from the server`() = runTest {
        shedVisitRepository.response = ChecksheetWorkResponse(
            shedVisitId = 9,
            locoNumber = "39015",
            scheduleFamily = "MINOR",
            scheduleVariant = "IA0",
            technology = "3_PHASE",
            sectionId = 8,
            sectionName = "M2-HR",
            isShiftSection = false,
            configured = true,
            inspectionItems = listOf(
                InspectionWorkItem(
                    applicabilityId = 101, templateId = 501, templateName = "M2-HR Minor Inspection - A - VCD",
                    sectionId = 8, equipmentId = null, isRequired = true,
                    minorInspectionEquipmentId = 1, minorInspectionEquipmentCode = "A",
                    minorInspectionEquipmentName = "VCD", applicableCheckpointCount = 2
                ),
                InspectionWorkItem(
                    applicabilityId = 102, templateId = 502, templateName = "Legacy name",
                    sectionId = 8, equipmentId = null, isRequired = true
                ),
                InspectionWorkItem(
                    applicabilityId = 103, templateId = 615, templateName = "M1-HR Minor Inspection - HR Pantograph PT-1",
                    sectionId = 9, equipmentId = null, isRequired = true,
                    minorInspectionEquipmentId = 115, minorInspectionEquipmentCode = "HRPT_PT_1",
                    minorInspectionEquipmentName = "HR Pantograph PT-1", minorInspectionEquipmentLabel = "HR Pantograph PT-1",
                    minorInspectionPerformaVariant = "FTRTIL LX3600 make HRPT"
                ),
                InspectionWorkItem(
                    applicabilityId = 104, templateId = 602, templateName = "M1-HR Minor Inspection - HB CUBICLE-1",
                    sectionId = 9, equipmentId = null, isRequired = true,
                    minorInspectionEquipmentId = 102, minorInspectionEquipmentCode = "HB_CUBICLE_1",
                    minorInspectionEquipmentName = "HB CUBICLE-1", minorInspectionEquipmentLabel = "HB CUBICLE-1"
                )
            )
        )
        val viewModel = createViewModel()
        advanceUntilIdle()

        val items = viewModel.uiState.value.inspectionItems
        assertEquals("A - VCD", items[0].templateName)
        assertNull(items[0].equipmentId)
        assertEquals("Legacy name", items[1].templateName)
        assertEquals("HR Pantograph PT-1 (FTRTIL LX3600 make HRPT)", items[2].templateName)
        assertEquals("HB CUBICLE-1", items[3].templateName)
    }

    @Test
    fun `non-SHIFT technician renders only server inspection items, never TB or TA`() = runTest {
        shedVisitRepository.response = ChecksheetWorkResponse(
            shedVisitId = 55,
            locoNumber = "12345",
            scheduleFamily = "MINOR",
            scheduleVariant = "IA",
            technology = "AC",
            sectionId = 4,
            sectionName = "M4-HR",
            isShiftSection = false,
            configured = true,
            testBefore = null,
            testAfter = null,
            inspectionItems = listOf(
                InspectionWorkItem(
                    applicabilityId = 20,
                    templateId = 30,
                    templateName = "Bogie Inspection",
                    sectionId = 4,
                    equipmentId = 200,
                    isRequired = true
                )
            )
        )
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertFalse(state.isShiftSection)
        assertTrue(state.testBeforeItems.isEmpty())
        assertTrue(state.testAfterItems.isEmpty())
        val item = state.inspectionItems.single()
        assertEquals(30, item.templateId)
        assertEquals("Bogie Inspection", item.templateName)
        assertEquals(200, item.equipmentId)
        assertEquals(WorkItemState.AVAILABLE, item.state)
    }

    @Test
    fun `test after locked follows server available=false and locked_reason verbatim`() = runTest {
        shedVisitRepository.response = shiftResponse()
        val viewModel = createViewModel()
        advanceUntilIdle()

        val item = viewModel.uiState.value.testAfterItems.single()
        assertEquals(WorkItemState.LOCKED, item.state)
        assertEquals(
            "Available after Test Before and all required Inspection checksheets are submitted.",
            item.lockedReason
        )
    }

    @Test
    fun `test after available follows server available=true, never recomputed locally`() = runTest {
        shedVisitRepository.response = shiftResponse(
            testAfter = CheckAvailability(
                workflowStageType = WorkflowStageType.TEST_AFTER,
                applicabilityId = 2,
                templateId = 11,
                templateName = "Test After",
                available = true
            )
        )
        val viewModel = createViewModel()
        advanceUntilIdle()

        val item = viewModel.uiState.value.testAfterItems.single()
        assertEquals(WorkItemState.AVAILABLE, item.state)
        assertNull(item.lockedReason)
    }

    @Test
    fun `configured false renders the server message, distinct from network failure`() = runTest {
        shedVisitRepository.response = shiftResponse(
            testBefore = null,
            testAfter = null,
            configured = false,
            message = "Checksheets for this schedule are not configured yet."
        )
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertFalse(state.configured)
        assertEquals("Checksheets for this schedule are not configured yet.", state.notConfiguredMessage)
        assertNull(state.errorMessage)
        assertNull(state.forbiddenMessage)
    }

    @Test
    fun `configured true with no work items is a distinct state from configured false`() = runTest {
        shedVisitRepository.response = shiftResponse(testBefore = null, testAfter = null, configured = true)
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertTrue(state.configured)
        assertTrue(state.hasNoAssignedWork)
        assertNull(state.errorMessage)
        assertNull(state.forbiddenMessage)
    }

    @Test
    fun `network failure surfaces as errorMessage, not forbidden or not-configured`() = runTest {
        shedVisitRepository.failWithIOException = true
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertEquals("Unable to load checksheet work.", state.errorMessage)
        assertNull(state.forbiddenMessage)
        assertTrue(state.configured)
    }

    @Test
    fun `403 surfaces as forbiddenMessage, distinct from a generic network failure`() = runTest {
        shedVisitRepository.failWithHttpCode = 403
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertNull(state.errorMessage)
        assertEquals("You are not authorized to fill checksheets for this work.", state.forbiddenMessage)
    }

    @Test
    fun `502 surfaces as errorMessage, not forbidden`() = runTest {
        shedVisitRepository.failWithHttpCode = 502
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertEquals("Unable to load checksheet work.", state.errorMessage)
        assertNull(state.forbiddenMessage)
    }

    @Test
    fun `serialization failure during load surfaces the controlled error state`() = runTest {
        shedVisitRepository.error = SerializationException("unexpected field")
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertTrue(!state.isLoading)
        assertNotNull(state.errorMessage)
    }

    @Test
    fun `retry after a failure reloads successfully`() = runTest {
        shedVisitRepository.failWithIOException = true
        val viewModel = createViewModel()
        advanceUntilIdle()
        assertNotNull(viewModel.uiState.value.errorMessage)

        shedVisitRepository.failWithIOException = false
        shedVisitRepository.response = shiftResponse()
        viewModel.retry()
        advanceUntilIdle()

        assertNull(viewModel.uiState.value.errorMessage)
        assertTrue(viewModel.uiState.value.testBeforeItems.isNotEmpty())
    }

    @Test
    fun `a matching local draft shows Pending while server status stays authoritative`() = runTest {
        shedVisitRepository.response = shiftResponse(
            testBefore = CheckAvailability(
                workflowStageType = WorkflowStageType.TEST_BEFORE,
                applicabilityId = 1,
                templateId = 10,
                templateName = "Test Before",
                existingStatus = "SUBMITTED",
                existingChecksheetId = 900,
                available = true
            )
        )
        draftStore.rows["draftkey"] = LocalChecksheetDraft(
            context = ChecksheetDraftContext(
                employeeId = "EMP-A",
                templateId = 10,
                locomotiveId = 1,
                sectionId = 3,
                equipmentId = null,
                workType = "IA",
                shedVisitId = 55,
                scheduleFamily = "MINOR",
                scheduleVariant = "IA",
                workflowStageType = WorkflowStageType.TEST_BEFORE
            ),
            values = mapOf(1 to "some value"),
            templateName = "Test Before",
            checksheetId = null,
            updatedAtMillis = 0L
        )

        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        // Local draft is purely presentational: it shows Pending/Resume...
        assertTrue(state.hasLocalDraft(WorkflowStageType.TEST_BEFORE, 10))
        // ...but the server's own status (SUBMITTED) still drives the actual work item state -
        // never overridden by the presence of a local draft (task brief item 8).
        assertEquals(WorkItemState.SUBMITTED, state.testBeforeItems.single().state)
    }

    private class FakeShedVisitRepository : ShedVisitRepository {
        var response: ChecksheetWorkResponse? = null
        var failWithIOException = false
        var failWithHttpCode: Int? = null
        var error: Throwable? = null

        override suspend fun getActiveShedVisits(scheduleFamily: String?): List<ActiveShedVisit> =
            throw UnsupportedOperationException("not used by this test")

        override suspend fun getChecksheetWork(shedVisitId: Int): ChecksheetWorkResponse {
            error?.let { throw it }
            if (failWithIOException) throw java.io.IOException("network unreachable")
            failWithHttpCode?.let {
                throw HttpException(Response.error<Any>(it, "".toResponseBody(null)))
            }
            return response ?: throw IllegalStateException("no response configured")
        }
    }

    // ================================================= a stage carries one item per performa ==

    private fun performa(templateId: Int, name: String, stage: String, available: Boolean = true) =
        CheckAvailability(
            workflowStageType = stage,
            applicabilityId = templateId,
            templateId = templateId,
            templateName = name,
            existingChecksheetId = null,
            existingStatus = null,
            available = available,
            lockedReason = null
        )

    @Test
    fun `both Test Before performas are rendered, not just the first`() = runTest {
        val electrical = performa(179, "3 Phase Loco Test Before / Test After", "TEST_BEFORE")
        val bogie = performa(474, "3 Phase Loco Bogie & Under Frame Test Before / Test After", "TEST_BEFORE")
        shedVisitRepository.response = shiftResponse().copy(
            testBeforeItems = listOf(electrical, bogie),
            testAfterItems = listOf(
                performa(179, "3 Phase Loco Test Before / Test After", "TEST_AFTER", available = false),
                performa(474, "Bogie & Under Frame", "TEST_AFTER", available = false)
            ),
            // The transitional alias carries only the first performa; reading it instead of the
            // list is exactly the defect this asserts against.
            testBefore = electrical,
            testAfter = null
        )
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertEquals(2, state.testBeforeItems.size)
        assertEquals(listOf(179, 474), state.testBeforeItems.map { it.templateId })
        assertEquals(2, state.testAfterItems.size)
        assertEquals(2, state.itemsFor(WorkflowStageType.TEST_BEFORE).size)
        assertEquals(2, state.itemsFor(WorkflowStageType.TEST_AFTER).size)
        assertFalse(state.hasNoAssignedWork)
    }

    @Test
    fun `each performa keeps its own status and lock state`() = runTest {
        shedVisitRepository.response = shiftResponse().copy(
            testBeforeItems = listOf(
                performa(179, "Electrical", "TEST_BEFORE").copy(
                    existingChecksheetId = 11, existingStatus = "SUBMITTED", available = false,
                    lockedReason = "This checksheet has already been submitted."
                ),
                performa(474, "Bogie", "TEST_BEFORE")
            ),
            testBefore = null
        )
        val viewModel = createViewModel()
        advanceUntilIdle()

        val items = viewModel.uiState.value.testBeforeItems
        assertEquals(WorkItemState.LOCKED, items.first { it.templateId == 179 }.state)
        assertEquals(11, items.first { it.templateId == 179 }.existingChecksheetId)
        assertEquals(WorkItemState.AVAILABLE, items.first { it.templateId == 474 }.state)
    }

    @Test
    fun `an older server sending only the singular fields still renders its one performa`() = runTest {
        shedVisitRepository.response = shiftResponse(
            testBefore = performa(179, "Electrical", "TEST_BEFORE")
        )
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertEquals(1, state.testBeforeItems.size)
        assertEquals(179, state.testBeforeItems.single().templateId)
    }

}
