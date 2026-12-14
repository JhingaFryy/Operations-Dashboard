package com.checksheet.android.ui.checksheet

import androidx.lifecycle.SavedStateHandle
import com.checksheet.android.data.api.ChecksheetApi
import com.checksheet.android.data.model.ChecksheetDetail
import com.checksheet.android.data.model.ChecksheetHeaderCreateRequest
import com.checksheet.android.data.model.ChecksheetHeaderResponse
import com.checksheet.android.data.model.ChecksheetHeaderUpdateRequest
import com.checksheet.android.data.model.ChecksheetStatusUpdateRequest
import com.checksheet.android.data.model.ChecksheetTemplate
import com.checksheet.android.data.model.PaginatedChecksheetResponse
import com.checksheet.android.data.model.TemplateField
import com.checksheet.android.data.repository.ChecksheetRepositoryImpl
import com.checksheet.android.domain.draft.ChecksheetDraftContext
import com.checksheet.android.domain.draft.LocalChecksheetDraft
import com.checksheet.android.domain.repository.ChecksheetTemplateRepository
import com.checksheet.android.domain.workflow.ScheduleFamily
import com.checksheet.android.domain.workflow.WorkflowStageType
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import okhttp3.ResponseBody
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test
import retrofit2.Response

/**
 * Shared-template_id audit (task brief highest priority - template 179 will serve BOTH
 * TEST_BEFORE and TEST_AFTER for the same shed visit): resume/discard must stay stage-isolated,
 * and the Test After comparison must only ever read TEST_BEFORE data. Exercised through the real
 * [ChecksheetViewModel] + real [ChecksheetRepositoryImpl] on top of a recording fake [ChecksheetApi],
 * following the same convention as ChecksheetViewModelSectionIdTest/ChecksheetBookingSubmissionTest.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class ChecksheetViewModelMinorScheduleTest {

    private val dispatcher = StandardTestDispatcher()

    private lateinit var api: RecordingApi
    private lateinit var templateRepository: FakeTemplateRepository
    private lateinit var draftStore: FakeChecksheetDraftStore

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
        api = RecordingApi()
        templateRepository = FakeTemplateRepository()
        draftStore = FakeChecksheetDraftStore()
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private fun args(stage: String) = mapOf(
        "templateId" to "179",
        "locomotiveId" to "3",
        "sectionId" to "18",
        // equipmentId deliberately omitted - both TB and TA performa rows are equipment_id = null.
        "workType" to "IA",
        "shedVisitId" to "88",
        "scheduleFamily" to ScheduleFamily.MINOR,
        "scheduleVariant" to "IA",
        "workflowStageType" to stage
    )

    private fun viewModel(stage: String) = ChecksheetViewModel(
        templateRepository,
        ChecksheetRepositoryImpl(api),
        draftStore,
        FakeStagedBookingStore(),
        FakeBookingDispatchClient(),
        FixedEmployeeProvider("EMP-A"),
        org.mockito.Mockito.mock(com.checksheet.android.util.PdfLauncher::class.java),
        SavedStateHandle(args(stage))
    )

    private fun draftContextFor(stage: String) = ChecksheetDraftContext(
        employeeId = "EMP-A",
        templateId = 179,
        locomotiveId = 3,
        sectionId = 18,
        equipmentId = null,
        workType = "IA",
        shedVisitId = 88,
        scheduleFamily = ScheduleFamily.MINOR,
        scheduleVariant = "IA",
        workflowStageType = stage
    )

    @Test
    fun `resuming Test Before never restores Test After's local draft values`() = runTest {
        draftStore.rows[draftContextFor(WorkflowStageType.TEST_BEFORE).draftKey] = LocalChecksheetDraft(
            context = draftContextFor(WorkflowStageType.TEST_BEFORE),
            values = mapOf(1 to "TB_VALUE"),
            templateName = "Template 179",
            checksheetId = null,
            updatedAtMillis = 1L
        )
        draftStore.rows[draftContextFor(WorkflowStageType.TEST_AFTER).draftKey] = LocalChecksheetDraft(
            context = draftContextFor(WorkflowStageType.TEST_AFTER),
            values = mapOf(1 to "TA_VALUE"),
            templateName = "Template 179",
            checksheetId = null,
            updatedAtMillis = 1L
        )

        val vm = viewModel(WorkflowStageType.TEST_BEFORE)
        advanceUntilIdle()

        assertEquals("TB_VALUE", vm.uiState.value.formState.values[1])
    }

    @Test
    fun `resuming Test After never restores Test Before's local draft values`() = runTest {
        draftStore.rows[draftContextFor(WorkflowStageType.TEST_BEFORE).draftKey] = LocalChecksheetDraft(
            context = draftContextFor(WorkflowStageType.TEST_BEFORE),
            values = mapOf(1 to "TB_VALUE"),
            templateName = "Template 179",
            checksheetId = null,
            updatedAtMillis = 1L
        )
        draftStore.rows[draftContextFor(WorkflowStageType.TEST_AFTER).draftKey] = LocalChecksheetDraft(
            context = draftContextFor(WorkflowStageType.TEST_AFTER),
            values = mapOf(1 to "TA_VALUE"),
            templateName = "Template 179",
            checksheetId = null,
            updatedAtMillis = 1L
        )

        val vm = viewModel(WorkflowStageType.TEST_AFTER)
        advanceUntilIdle()

        assertEquals("TA_VALUE", vm.uiState.value.formState.values[1])
    }

    @Test
    fun `Test After comparison requests Test Before values scoped to workflow_stage_type=TEST_BEFORE only`() = runTest {
        val vm = viewModel(WorkflowStageType.TEST_AFTER)
        advanceUntilIdle()

        assertEquals(listOf(WorkflowStageType.TEST_BEFORE), api.requestedWorkflowStageTypes)
    }

    @Test
    fun `template is requested with the visit's real schedule variant`() = runTest {
        viewModel(WorkflowStageType.TEST_BEFORE)
        advanceUntilIdle()

        assertEquals(listOf("IA"), templateRepository.requestedScheduleVariants)
    }

    private class FakeTemplateRepository : ChecksheetTemplateRepository {
        val requestedScheduleVariants = mutableListOf<String?>()

        override suspend fun getTemplateForSchedule(templateId: Int, sectionId: Int?, scheduleVariant: String?): ChecksheetTemplate {
            requestedScheduleVariants.add(scheduleVariant)
            return getTemplate(templateId, sectionId)
        }

        override suspend fun getTemplate(templateId: Int, sectionId: Int?): ChecksheetTemplate =
            ChecksheetTemplate(
                id = templateId,
                templateCode = "3PH-TBTA",
                version = 1,
                equipmentId = null,
                sectionId = sectionId,
                technology = "3_PHASE",
                templateName = "Template $templateId",
                isActive = true,
                fields = listOf(
                    TemplateField(
                        id = 1, templateId = templateId, fieldKey = "f1", fieldLabel = "F1",
                        fieldType = "TEXT", displayOrder = 1, required = false, isActive = true
                    )
                )
            )

        override suspend fun getTemplates(): List<ChecksheetTemplate> = emptyList()
    }

    private class RecordingApi : ChecksheetApi {
        val requestedWorkflowStageTypes = mutableListOf<String?>()

        override suspend fun createChecksheet(request: ChecksheetHeaderCreateRequest): ChecksheetHeaderResponse =
            ChecksheetHeaderResponse(id = 123)

        override suspend fun updateChecksheet(
            checksheetId: Int,
            request: ChecksheetHeaderUpdateRequest
        ): ChecksheetHeaderResponse = ChecksheetHeaderResponse(id = checksheetId)

        override suspend fun updateStatus(
            checksheetId: Int,
            request: ChecksheetStatusUpdateRequest
        ): ChecksheetHeaderResponse = ChecksheetHeaderResponse(id = checksheetId)

        override suspend fun getChecksheets(
            skip: Int,
            limit: Int,
            search: String?,
            status: String?,
            sectionId: Int?,
            equipmentId: Int?,
            locomotiveId: Int?,
            locomotiveType: String?,
            technology: String?,
            workType: String?,
            dateFrom: String?,
            dateTo: String?,
            shedVisitId: Int?,
            scheduleFamily: String?,
            scheduleVariant: String?,
            workflowStageType: String?,
            sortBy: String?,
            sortOrder: String
        ): PaginatedChecksheetResponse {
            requestedWorkflowStageTypes += workflowStageType
            return PaginatedChecksheetResponse(emptyList(), 0)
        }

        override suspend fun getChecksheetDetail(checksheetId: Int): ChecksheetDetail =
            throw UnsupportedOperationException("not used by this test")

        override suspend fun downloadChecksheetPdf(checksheetId: Int): Response<ResponseBody> =
            throw UnsupportedOperationException("not used by this test")

        override suspend fun downloadCombinedTbTaPdf(shedVisitId: Int): Response<ResponseBody> =
            throw UnsupportedOperationException("not used by this test")
    }
}
