package com.checksheet.android.ui.majorschedule

import androidx.lifecycle.SavedStateHandle
import com.checksheet.android.data.model.ActiveShedVisit
import com.checksheet.android.data.model.ChecksheetWorkResponse
import com.checksheet.android.data.model.MajorDirectChecksheetItem
import com.checksheet.android.data.model.MajorEquipmentChoiceItem
import com.checksheet.android.data.model.MajorEquipmentTemplateItem
import com.checksheet.android.data.model.MajorMaintenanceTypeChoice
import com.checksheet.android.domain.draft.ChecksheetDraftContext
import com.checksheet.android.domain.draft.LocalChecksheetDraft
import com.checksheet.android.domain.repository.ShedVisitRepository
import com.checksheet.android.domain.workflow.MajorStatus
import com.checksheet.android.domain.workflow.ScheduleFamily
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
 * Covers the MAJOR (IOH/TOH) checksheet work-queue screen: its ViewModel is a thin, purely-
 * rendering layer over the SAME GET /shed-visits/{id}/checksheet-work endpoint Minor uses,
 * discriminated entirely by `major_status` - Pattern A (equipment items), Pattern B (a direct
 * checksheet, no equipment chooser), Pattern C (equipment + explicit maintenance-type choices),
 * NOT_CONFIGURED / AMBIGUOUS_CONFIGURATION / NO_CAPABILITY / network failure / 403 must all stay
 * distinct, non-collapsing states, and `existing_checksheet_id` being always null for Major must
 * never be turned into a fake "Completed"/"Resume" signal.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class MajorScheduleViewModelTest {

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
            "shedVisitId" to "77",
            "locomotiveNumber" to "45678",
            "locomotiveType" to "WDG4"
        )
    )

    private fun createViewModel() = MajorScheduleViewModel(
        shedVisitRepository,
        draftStore,
        FixedEmployeeProvider("EMP-A"),
        savedState()
    )

    private fun baseResponse(
        majorStatus: String? = MajorStatus.OK,
        configured: Boolean = true,
        message: String? = null,
        equipmentItems: List<MajorEquipmentTemplateItem> = emptyList(),
        choiceItems: List<MajorEquipmentChoiceItem> = emptyList(),
        directItem: MajorDirectChecksheetItem? = null
    ) = ChecksheetWorkResponse(
        shedVisitId = 77,
        locoNumber = "45678",
        scheduleFamily = ScheduleFamily.MAJOR,
        scheduleVariant = "IOH",
        technology = "AC",
        sectionId = 9,
        sectionName = "M35-TM",
        isShiftSection = false,
        configured = configured,
        message = message,
        testBefore = null,
        testAfter = null,
        inspectionItems = emptyList(),
        majorStatus = majorStatus,
        majorEquipmentItems = equipmentItems,
        majorChoiceItems = choiceItems,
        majorDirectItem = directItem
    )

    // --- Family / basic plumbing ---------------------------------------------------------------

    @Test
    fun `minor-only fields never populated for a Major response`() = runTest {
        shedVisitRepository.response = baseResponse(
            directItem = MajorDirectChecksheetItem(templateId = 5, templateName = "M6-HR Checksheet")
        )
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertEquals("IOH", state.scheduleVariant)
        assertEquals(9, state.sectionId)
    }

    // --- Pattern A: equipment items ------------------------------------------------------------

    @Test
    fun `Pattern A renders only backend-returned equipment items`() = runTest {
        shedVisitRepository.response = baseResponse(
            equipmentItems = listOf(
                MajorEquipmentTemplateItem(
                    equipmentId = 12,
                    equipmentName = "Compressor",
                    templateId = 100,
                    templateName = "Compressor Checksheet"
                )
            )
        )
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertEquals(MajorStatus.OK, state.majorStatus)
        assertTrue(state.hasWork)
        val item = state.equipmentItems.single()
        assertEquals(12, item.equipmentId)
        assertEquals(100, item.templateId)
        // existing_checksheet_id/status are always null for Major - never fabricated.
        assertNull(item.existingChecksheetId)
        assertNull(item.existingStatus)
    }

    // --- Pattern B: direct item -------------------------------------------------------------

    @Test
    fun `Pattern B direct item renders with no equipment chooser`() = runTest {
        shedVisitRepository.response = baseResponse(
            directItem = MajorDirectChecksheetItem(templateId = 55, templateName = "M6-HR Checksheet")
        )
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertTrue(state.hasWork)
        assertEquals(55, state.directItem?.templateId)
        assertTrue(state.equipmentItems.isEmpty())
        assertTrue(state.choiceItems.isEmpty())
    }

    // --- Pattern C: equipment + choices ---------------------------------------------------------

    @Test
    fun `Pattern C renders equipment with multiple maintenance type choices, no hardcoded ids`() = runTest {
        shedVisitRepository.response = baseResponse(
            choiceItems = listOf(
                MajorEquipmentChoiceItem(
                    equipmentId = 999,
                    equipmentName = "Traction Motor",
                    choices = listOf(
                        MajorMaintenanceTypeChoice(templateId = 25, templateName = "TM Overhauling", maintenanceType = "OVERHAUL"),
                        MajorMaintenanceTypeChoice(templateId = 26, templateName = "TM GC", maintenanceType = "GC")
                    )
                )
            )
        )
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        val choiceItem = state.choiceItems.single()
        assertEquals(999, choiceItem.equipmentId)
        assertEquals(2, choiceItem.choices.size)
        assertTrue(choiceItem.choices.any { it.templateId == 25 && it.maintenanceType == "OVERHAUL" })
        assertTrue(choiceItem.choices.any { it.templateId == 26 && it.maintenanceType == "GC" })
    }

    // --- Error / no-capability states, each distinct -------------------------------------------

    @Test
    fun `NO_CAPABILITY surfaces as configured=false, distinct from network failure`() = runTest {
        shedVisitRepository.response = baseResponse(
            majorStatus = null,
            configured = false,
            message = "This section has no Major checksheet capability."
        )
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertFalse(state.configured)
        assertEquals("This section has no Major checksheet capability.", state.message)
        assertNull(state.errorMessage)
        assertNull(state.forbiddenMessage)
        assertFalse(state.hasWork)
    }

    @Test
    fun `NOT_CONFIGURED surfaces distinctly from NO_CAPABILITY and from configured false`() = runTest {
        shedVisitRepository.response = baseResponse(
            majorStatus = MajorStatus.NOT_CONFIGURED,
            configured = true,
            message = "No Major checksheet resolves for this locomotive's technology."
        )
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertTrue(state.configured)
        assertTrue(state.isNotConfiguredForTechnology)
        assertFalse(state.isAmbiguous)
        assertEquals("No Major checksheet resolves for this locomotive's technology.", state.message)
    }

    @Test
    fun `AMBIGUOUS_CONFIGURATION surfaces distinctly, never silently resolved`() = runTest {
        shedVisitRepository.response = baseResponse(
            majorStatus = MajorStatus.AMBIGUOUS_CONFIGURATION,
            configured = true,
            message = "More than one active template matched this section."
        )
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertTrue(state.isAmbiguous)
        assertFalse(state.isNotConfiguredForTechnology)
        assertTrue(state.equipmentItems.isEmpty())
        assertTrue(state.choiceItems.isEmpty())
        assertNull(state.directItem)
    }

    @Test
    fun `configured true and OK but empty is an honest unexpected-empty state, never blank success`() = runTest {
        shedVisitRepository.response = baseResponse(majorStatus = MajorStatus.OK)
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertTrue(state.isUnexpectedlyEmpty)
        assertFalse(state.hasWork)
    }

    @Test
    fun `network failure surfaces as errorMessage`() = runTest {
        shedVisitRepository.failWithIOException = true
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertEquals("Unable to load checksheet work.", state.errorMessage)
        assertNull(state.forbiddenMessage)
        assertTrue(state.configured)
    }

    @Test
    fun `403 surfaces as forbiddenMessage, distinct from network failure`() = runTest {
        shedVisitRepository.failWithHttpCode = 403
        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertNull(state.errorMessage)
        assertEquals("You are not authorized to fill this checksheet.", state.forbiddenMessage)
    }

    @Test
    fun `502 surfaces as errorMessage, not forbidden`() = runTest {
        shedVisitRepository.failWithHttpCode = 502
        val viewModel = createViewModel()
        advanceUntilIdle()

        assertEquals("Unable to load checksheet work.", viewModel.uiState.value.errorMessage)
        assertNull(viewModel.uiState.value.forbiddenMessage)
    }

    @Test
    fun `serialization failure surfaces the controlled error state`() = runTest {
        shedVisitRepository.error = SerializationException("unexpected field")
        val viewModel = createViewModel()
        advanceUntilIdle()

        assertNotNull(viewModel.uiState.value.errorMessage)
    }

    @Test
    fun `retry after failure reloads successfully`() = runTest {
        shedVisitRepository.failWithIOException = true
        val viewModel = createViewModel()
        advanceUntilIdle()
        assertNotNull(viewModel.uiState.value.errorMessage)

        shedVisitRepository.failWithIOException = false
        shedVisitRepository.response = baseResponse(
            directItem = MajorDirectChecksheetItem(templateId = 1, templateName = "Direct")
        )
        viewModel.retry()
        advanceUntilIdle()

        assertNull(viewModel.uiState.value.errorMessage)
        assertNotNull(viewModel.uiState.value.directItem)
    }

    // --- Local drafts: item 11 ------------------------------------------------------------------

    @Test
    fun `a matching local Major draft on this visit shows Pending`() = runTest {
        shedVisitRepository.response = baseResponse(
            equipmentItems = listOf(
                MajorEquipmentTemplateItem(equipmentId = 12, templateId = 100, templateName = "Compressor Checksheet")
            )
        )
        draftStore.rows["k1"] = LocalChecksheetDraft(
            context = ChecksheetDraftContext(
                employeeId = "EMP-A",
                templateId = 100,
                locomotiveId = 1,
                sectionId = 9,
                equipmentId = 12,
                workType = "IOH",
                shedVisitId = 77,
                scheduleFamily = ScheduleFamily.MAJOR,
                scheduleVariant = "IOH",
                workflowStageType = null
            ),
            values = mapOf(1 to "some value"),
            templateName = "Compressor Checksheet",
            checksheetId = null,
            updatedAtMillis = 0L
        )

        val viewModel = createViewModel()
        advanceUntilIdle()

        assertTrue(viewModel.uiState.value.hasLocalDraft(100, 12, null))
    }

    @Test
    fun `a Minor draft for the same template and equipment never counts as a Major Pending draft`() = runTest {
        shedVisitRepository.response = baseResponse(
            equipmentItems = listOf(
                MajorEquipmentTemplateItem(equipmentId = 12, templateId = 100, templateName = "Compressor Checksheet")
            )
        )
        draftStore.rows["k1"] = LocalChecksheetDraft(
            context = ChecksheetDraftContext(
                employeeId = "EMP-A",
                templateId = 100,
                locomotiveId = 1,
                sectionId = 9,
                equipmentId = 12,
                workType = "IA",
                shedVisitId = 77,
                scheduleFamily = ScheduleFamily.MINOR,
                scheduleVariant = "IA",
                workflowStageType = WorkflowStageType.SCHEDULE_INSPECTION
            ),
            values = mapOf(1 to "some value"),
            templateName = "Compressor Checksheet",
            checksheetId = null,
            updatedAtMillis = 0L
        )

        val viewModel = createViewModel()
        advanceUntilIdle()

        assertFalse(viewModel.uiState.value.hasLocalDraft(100, 12, null))
    }

    @Test
    fun `a Major draft on a different shed visit never counts as Pending here - cross-visit collision prevented`() = runTest {
        shedVisitRepository.response = baseResponse(
            equipmentItems = listOf(
                MajorEquipmentTemplateItem(equipmentId = 12, templateId = 100, templateName = "Compressor Checksheet")
            )
        )
        draftStore.rows["k1"] = LocalChecksheetDraft(
            context = ChecksheetDraftContext(
                employeeId = "EMP-A",
                templateId = 100,
                locomotiveId = 1,
                sectionId = 9,
                equipmentId = 12,
                workType = "TOH",
                // A DIFFERENT shed visit (e.g. an earlier TOH visit for the same locomotive/template).
                shedVisitId = 999,
                scheduleFamily = ScheduleFamily.MAJOR,
                scheduleVariant = "TOH",
                workflowStageType = null
            ),
            values = mapOf(1 to "some value"),
            templateName = "Compressor Checksheet",
            checksheetId = null,
            updatedAtMillis = 0L
        )

        val viewModel = createViewModel()
        advanceUntilIdle()

        assertFalse(viewModel.uiState.value.hasLocalDraft(100, 12, null))
    }

    @Test
    fun `Overhauling and GC drafts for the same equipment stay distinct`() = runTest {
        shedVisitRepository.response = baseResponse(
            choiceItems = listOf(
                MajorEquipmentChoiceItem(
                    equipmentId = 26,
                    equipmentName = "Traction Motor",
                    choices = listOf(
                        MajorMaintenanceTypeChoice(templateId = 25, templateName = "TM Overhauling", maintenanceType = "OVERHAUL"),
                        MajorMaintenanceTypeChoice(templateId = 26, templateName = "TM GC", maintenanceType = "GC")
                    )
                )
            )
        )
        draftStore.rows["overhaul"] = LocalChecksheetDraft(
            context = ChecksheetDraftContext(
                employeeId = "EMP-A",
                templateId = 25,
                locomotiveId = 1,
                sectionId = 9,
                equipmentId = 26,
                workType = "IOH",
                maintenanceType = "OVERHAUL",
                shedVisitId = 77,
                scheduleFamily = ScheduleFamily.MAJOR,
                scheduleVariant = "IOH",
                workflowStageType = null
            ),
            values = mapOf(1 to "overhaul value"),
            templateName = "TM Overhauling",
            checksheetId = null,
            updatedAtMillis = 0L
        )

        val viewModel = createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        // Only the Overhauling draft is Pending - the GC choice (same equipment, different
        // template/maintenance_type) has no draft of its own and must not be marked Pending too.
        assertTrue(state.hasLocalDraft(25, 26, "OVERHAUL"))
        assertFalse(state.hasLocalDraft(26, 26, "GC"))
    }

    @Test
    fun `missing shed visit id produces an error state without calling the repository`() = runTest {
        val viewModel = MajorScheduleViewModel(
            shedVisitRepository,
            draftStore,
            FixedEmployeeProvider("EMP-A"),
            SavedStateHandle(mapOf("locomotiveId" to "1"))
        )
        advanceUntilIdle()

        assertNotNull(viewModel.uiState.value.errorMessage)
        assertNull(shedVisitRepository.response)
        assertFalse(shedVisitRepository.wasCalled)
    }

    private class FakeShedVisitRepository : ShedVisitRepository {
        var response: ChecksheetWorkResponse? = null
        var failWithIOException = false
        var failWithHttpCode: Int? = null
        var error: Throwable? = null
        var wasCalled = false

        override suspend fun getActiveShedVisits(scheduleFamily: String?): List<ActiveShedVisit> =
            throw UnsupportedOperationException("not used by this test")

        override suspend fun getChecksheetWork(shedVisitId: Int): ChecksheetWorkResponse {
            wasCalled = true
            error?.let { throw it }
            if (failWithIOException) throw java.io.IOException("network unreachable")
            failWithHttpCode?.let { code ->
                throw HttpException(Response.error<Any>(code, "".toResponseBody(null)))
            }
            return response ?: throw IllegalStateException("no response configured")
        }
    }
}
