package com.checksheet.android.ui.checksheet

import androidx.lifecycle.SavedStateHandle
import com.checksheet.android.data.model.ChecksheetDetail
import com.checksheet.android.data.model.ChecksheetHeaderCreateRequest
import com.checksheet.android.data.model.ChecksheetHeaderResponse
import com.checksheet.android.data.model.ChecksheetHeaderUpdateRequest
import com.checksheet.android.data.model.ChecksheetStatusUpdateRequest
import com.checksheet.android.data.model.ChecksheetTemplate
import com.checksheet.android.data.model.PaginatedChecksheetResponse
import com.checksheet.android.data.model.TemplateField
import com.checksheet.android.data.api.ChecksheetApi
import com.checksheet.android.data.repository.ChecksheetRepositoryImpl
import com.checksheet.android.domain.repository.ChecksheetTemplateRepository
import com.checksheet.android.domain.workflow.MISSING_SECTION_REASON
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
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import retrofit2.Response

/**
 * Goal 1 of the contract-hardening phase: a missing section id must never become a fabricated one.
 *
 * These tests deliberately wire the *real* [ChecksheetRepositoryImpl] on top of a recording fake
 * [ChecksheetApi], rather than faking the repository, so the assertions are made against the actual
 * [ChecksheetHeaderCreateRequest]/[ChecksheetHeaderUpdateRequest] objects that would go on the wire
 * - "no request ever carries section_id = 0" is checked on the request object itself, not merely
 * inferred from ViewModel behaviour.
 *
 * Conventions follow the existing ViewModel tests in this project (see
 * ui/minorschedule/MinorScheduleViewModelTest): hand-written fakes, StandardTestDispatcher, no
 * mocking framework.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class ChecksheetViewModelSectionIdTest {

    private val dispatcher = StandardTestDispatcher()

    private lateinit var api: RecordingChecksheetApi
    private lateinit var templateRepository: FakeTemplateRepository

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
        api = RecordingChecksheetApi()
        templateRepository = FakeTemplateRepository()
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    // The two extra constructor arguments are the local-draft store and the employee-id provider
    // added for local draft persistence. These tests are about request shapes only, so they use the
    // shared in-memory fakes (see FakeChecksheetDraftStore) - no behaviour asserted here changes.
    private fun viewModel(args: Map<String, String?>) = ChecksheetViewModel(
        templateRepository,
        ChecksheetRepositoryImpl(api),
        FakeChecksheetDraftStore(),
        FakeStagedBookingStore(),
        FakeBookingDispatchClient(),
        FixedEmployeeProvider("E-TEST"),
        org.mockito.Mockito.mock(com.checksheet.android.util.PdfLauncher::class.java),
        SavedStateHandle(args.filterValues { it != null })
    )

    /** A brand-new checksheet reached with a full, valid nav route. */
    private fun createArgs(sectionId: String? = "7") = mapOf(
        "templateId" to "10",
        "locomotiveId" to "3",
        "sectionId" to sectionId,
        "equipmentId" to "100",
        "workType" to "IA"
    )

    // --- Regression: the happy path is untouched ---

    @Test
    fun `a valid non-null section id still creates and submits normally`() = runTest {
        val vm = viewModel(createArgs())
        advanceUntilIdle()

        vm.onFieldValueChanged(1, "42")
        vm.submitChecksheet()
        advanceUntilIdle()

        val created = api.createdRequests.single()
        assertEquals(7, created.sectionId)
        assertEquals(3, created.locomotiveId)
        assertEquals(10, created.templateId)
        assertEquals("IA", created.workType)

        val state = vm.uiState.value
        assertTrue(state.submitSuccess)
        assertNull(state.submitError)
        // Created, then work_type-set + status PATCHed by submitChecksheet().
        assertEquals(listOf("SUBMITTED"), api.statusUpdates.map { it.second.status })
    }

    // --- The fix ---

    @Test
    fun `a missing section id never calls the create endpoint`() = runTest {
        val vm = viewModel(createArgs(sectionId = null))
        advanceUntilIdle()

        vm.onFieldValueChanged(1, "42")
        vm.submitChecksheet()
        advanceUntilIdle()

        assertTrue(api.createdRequests.isEmpty())
        assertTrue(api.updatedRequests.isEmpty())
        assertTrue(api.statusUpdates.isEmpty())
    }

    @Test
    fun `a missing section id surfaces the controlled unavailable message`() = runTest {
        val vm = viewModel(createArgs(sectionId = null))
        advanceUntilIdle()

        vm.submitChecksheet()
        advanceUntilIdle()

        val state = vm.uiState.value
        assertEquals(MISSING_SECTION_REASON, state.submitError)
        assertTrue(state.submitError!!.contains("not mapped to a section"))
        assertTrue(state.submitError!!.contains("Contact your supervisor"))
        assertFalse(state.isSubmitting)
        assertFalse(state.submitSuccess)
    }

    @Test
    fun `a missing section id preserves whatever the technician has typed`() = runTest {
        val vm = viewModel(createArgs(sectionId = null))
        advanceUntilIdle()

        vm.onFieldValueChanged(1, "42")
        vm.onFieldValueChanged(2, "typed note")
        val before = vm.uiState.value.formState.values

        vm.submitChecksheet()
        advanceUntilIdle()

        assertEquals(before, vm.uiState.value.formState.values)
        assertEquals("42", vm.uiState.value.formState.values[1])
        assertEquals("typed note", vm.uiState.value.formState.values[2])
        // The template is still rendered behind the error - this is an error state, not a reset.
        assertNotNull(vm.uiState.value.template)
    }

    @Test
    fun `no request built anywhere in this suite ever carries section_id 0`() = runTest {
        // Exercise both paths, with and without a section, in one go.
        viewModel(createArgs()).let { vm ->
            advanceUntilIdle(); vm.onFieldValueChanged(1, "1"); vm.submitChecksheet(); advanceUntilIdle()
        }
        viewModel(createArgs(sectionId = null)).let { vm ->
            advanceUntilIdle(); vm.onFieldValueChanged(1, "1"); vm.submitChecksheet(); advanceUntilIdle()
        }

        assertTrue(api.createdRequests.isNotEmpty())
        assertTrue(api.createdRequests.none { it.sectionId == 0 })
        assertTrue(api.createdRequests.none { it.locomotiveId == 0 })
        assertTrue(api.createdRequests.none { it.templateId == 0 })
    }

    // --- Regression: the existing DRAFT/REJECTED update path ---

    @Test
    fun `reopening a REJECTED checksheet still saves values and resubmits`() = runTest {
        api.detail = detail(id = 55, status = "REJECTED")
        val vm = viewModel(createArgs() + mapOf("checksheetId" to "55"))
        advanceUntilIdle()

        vm.onFieldValueChanged(1, "99")
        vm.submitChecksheet()
        advanceUntilIdle()

        // No create - the row already exists.
        assertTrue(api.createdRequests.isEmpty())
        // PUT /checksheet/{id} with the edited values, exactly as before, then the status PATCH.
        val valueUpdate = api.updatedRequests.first { it.second.values != null }
        assertEquals(55, valueUpdate.first)
        assertEquals("99", valueUpdate.second.values!!.first { it.fieldId == 1 }.value)
        assertEquals(listOf(55 to "SUBMITTED"), api.statusUpdates.map { it.first to it.second.status })
        assertTrue(vm.uiState.value.submitSuccess)
    }

    @Test
    fun `the update path does not depend on a freshly supplied section id`() = runTest {
        api.detail = detail(id = 55, status = "DRAFT")
        // Same existing row, but the nav route carries no sectionId at all.
        val vm = viewModel(createArgs(sectionId = null) + mapOf("checksheetId" to "55"))
        advanceUntilIdle()

        vm.onFieldValueChanged(1, "99")
        vm.submitChecksheet()
        advanceUntilIdle()

        assertTrue(api.createdRequests.isEmpty())
        assertTrue(vm.uiState.value.submitSuccess)
        assertNull(vm.uiState.value.submitError)
        // PUT /checksheet/{id} carries values only - it never carried a section id to fabricate.
        assertTrue(api.updatedRequests.all { it.second.values != null || it.second.workType != null })
    }

    private fun detail(id: Int, status: String) = ChecksheetDetail(
        id = id,
        locomotiveId = 3,
        sectionId = 7,
        equipmentId = 100,
        templateId = 10,
        technicianMobile = "9000000000",
        status = status,
        values = emptyList()
    )

    // --- Fakes ---

    private class FakeTemplateRepository : ChecksheetTemplateRepository {
        override suspend fun getTemplate(templateId: Int, sectionId: Int?): ChecksheetTemplate =
            ChecksheetTemplate(
                id = templateId,
                templateCode = "TPL",
                version = 1,
                equipmentId = 100,
                sectionId = sectionId,
                technology = "IGBT",
                templateName = "Template $templateId",
                isActive = true,
                fields = listOf(
                    TemplateField(
                        id = 1, templateId = templateId, fieldKey = "f1", fieldLabel = "F1",
                        fieldType = "TEXT", displayOrder = 1, required = false, isActive = true
                    ),
                    TemplateField(
                        id = 2, templateId = templateId, fieldKey = "f2", fieldLabel = "F2",
                        fieldType = "TEXT", displayOrder = 2, required = false, isActive = true
                    )
                )
            )

        override suspend fun getTemplates(): List<ChecksheetTemplate> = emptyList()
    }

    /** Records every request object the repository actually builds. */
    private class RecordingChecksheetApi : ChecksheetApi {
        val createdRequests = mutableListOf<ChecksheetHeaderCreateRequest>()
        val updatedRequests = mutableListOf<Pair<Int, ChecksheetHeaderUpdateRequest>>()
        val statusUpdates = mutableListOf<Pair<Int, ChecksheetStatusUpdateRequest>>()
        var detail: ChecksheetDetail? = null

        override suspend fun createChecksheet(request: ChecksheetHeaderCreateRequest): ChecksheetHeaderResponse {
            createdRequests += request
            return ChecksheetHeaderResponse(id = 123)
        }

        override suspend fun updateChecksheet(
            checksheetId: Int,
            request: ChecksheetHeaderUpdateRequest
        ): ChecksheetHeaderResponse {
            updatedRequests += checksheetId to request
            return ChecksheetHeaderResponse(id = checksheetId)
        }

        override suspend fun updateStatus(
            checksheetId: Int,
            request: ChecksheetStatusUpdateRequest
        ): ChecksheetHeaderResponse {
            statusUpdates += checksheetId to request
            return ChecksheetHeaderResponse(id = checksheetId)
        }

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
        ): PaginatedChecksheetResponse = PaginatedChecksheetResponse(emptyList(), 0)

        override suspend fun getChecksheetDetail(checksheetId: Int): ChecksheetDetail =
            detail ?: throw IllegalStateException("no detail seeded")

        override suspend fun downloadChecksheetPdf(checksheetId: Int): Response<ResponseBody> =
            throw UnsupportedOperationException("not used by this test")

        override suspend fun downloadCombinedTbTaPdf(shedVisitId: Int): Response<ResponseBody> =
            throw UnsupportedOperationException("not used by this test")
    }
}
