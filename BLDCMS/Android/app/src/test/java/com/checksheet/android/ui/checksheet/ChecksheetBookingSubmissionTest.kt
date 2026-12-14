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
import com.checksheet.android.domain.booking.BookingDispatchResult
import com.checksheet.android.domain.booking.StagedBooking
import com.checksheet.android.domain.booking.StagedBookingSyncState
import com.checksheet.android.domain.draft.ChecksheetDraftContext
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
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import retrofit2.Response
import java.io.IOException

/**
 * Submission orchestration for a checksheet that owns locally-staged bookings (brief Parts I, K, L,
 * N and O), exercised through the real [ChecksheetViewModel].
 *
 * A fake dispatch client stands in for BL-DCMS POST /bookings (whose real client,
 * RemoteBookingDispatchClient, is tested separately).
 */
@OptIn(ExperimentalCoroutinesApi::class)
class ChecksheetBookingSubmissionTest {

    private val dispatcher = StandardTestDispatcher()

    private lateinit var api: SubmissionApi
    private lateinit var draftStore: FakeChecksheetDraftStore
    private lateinit var bookingStore: FakeStagedBookingStore

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
        api = SubmissionApi()
        draftStore = FakeChecksheetDraftStore()
        bookingStore = FakeStagedBookingStore()
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private val args = mapOf(
        "templateId" to "10",
        "locomotiveId" to "3",
        "sectionId" to "7",
        "equipmentId" to "100",
        "workType" to "IA",
        "shedVisitId" to "88",
        "scheduleFamily" to ScheduleFamily.MINOR,
        "scheduleVariant" to "IA",
        "workflowStageType" to WorkflowStageType.TEST_BEFORE
    )

    /** The draft key ChecksheetViewModel will derive for [args] - staged bookings must match it. */
    private val draftKey = ChecksheetDraftContext(
        employeeId = "EMP-A",
        templateId = 10,
        locomotiveId = 3,
        sectionId = 7,
        equipmentId = 100,
        workType = "IA",
        shedVisitId = 88,
        scheduleFamily = ScheduleFamily.MINOR,
        scheduleVariant = "IA",
        workflowStageType = WorkflowStageType.TEST_BEFORE
    ).draftKey

    private fun viewModel(
        client: com.checksheet.android.domain.booking.BookingDispatchClient = FakeBookingDispatchClient()
    ) = ChecksheetViewModel(
        FakeTemplateRepo(),
        ChecksheetRepositoryImpl(api),
        draftStore,
        bookingStore,
        client,
        FixedEmployeeProvider("EMP-A"),
        org.mockito.Mockito.mock(com.checksheet.android.util.PdfLauncher::class.java),
        SavedStateHandle(args)
    )

    private fun seedBooking(
        id: String,
        remarks: String = "Air leak",
        state: StagedBookingSyncState = StagedBookingSyncState.STAGED,
        key: String = draftKey
    ) {
        bookingStore.rows[id] = StagedBooking(
            localBookingId = id,
            draftKey = key,
            employeeId = "EMP-A",
            bldcmsEquipmentId = 100,
            checksheetType = WorkflowStageType.TEST_BEFORE,
            bookingSource = "TEST_BEFORE",
            defectType = "Pneumatic",
            remarks = remarks,
            syncState = state,
            createdAtMillis = 1L
        )
    }

    // --- Resume (brief Part O) --------------------------------------------------------------------

    @Test
    fun `reopening a checksheet restores its staged bookings alongside the form values`() = runTest {
        seedBooking("a", "Air leak")
        seedBooking("b", "Loose bolt")

        val vm = viewModel()
        advanceUntilIdle()

        assertEquals(2, vm.uiState.value.stagedBookingCount)
        assertEquals(draftKey, vm.uiState.value.draftKey)
    }

    @Test
    fun `the count reflects only unsent rows - a SENT booking is not counted as outstanding`() = runTest {
        seedBooking("a", "Air leak", StagedBookingSyncState.SENT)
        seedBooking("b", "Loose bolt")

        val vm = viewModel()
        advanceUntilIdle()
        assertEquals(1, vm.uiState.value.stagedBookingCount)
    }

    @Test
    fun `bookings belonging to a different draft are never counted for this one`() = runTest {
        seedBooking("other", "Air leak", key = "emp=EMP-A|tpl=999")
        val vm = viewModel()
        advanceUntilIdle()
        assertEquals(0, vm.uiState.value.stagedBookingCount)
    }

    // --- Checksheet submit failure (brief Part K) --------------------------------------------------

    @Test
    fun `a failed checksheet submission dispatches ZERO bookings and touches none of them`() = runTest {
        seedBooking("a")
        seedBooking("b")
        api.failCreate = true
        val client = FakeBookingDispatchClient()

        val vm = viewModel(client)
        advanceUntilIdle()
        vm.submitChecksheet()
        advanceUntilIdle()

        assertTrue("no booking may be dispatched when the checksheet failed", client.invocations.isEmpty())
        assertFalse(vm.uiState.value.submitSuccess)
        assertNotNull(vm.uiState.value.submitError)
        // Every staged booking is exactly as it was, still STAGED and still retryable.
        assertEquals(2, bookingStore.rows.size)
        assertTrue(bookingStore.rows.values.all { it.syncState == StagedBookingSyncState.STAGED })
        // ...and the local draft survives too, so the technician can retry without re-entry.
        assertEquals(0, bookingStore.deleteCount)
    }

    @Test
    fun `a failed status transition also dispatches zero bookings`() = runTest {
        seedBooking("a")
        api.failSubmit = true
        val client = FakeBookingDispatchClient()

        val vm = viewModel(client)
        advanceUntilIdle()
        vm.submitChecksheet()
        advanceUntilIdle()

        assertTrue(client.invocations.isEmpty())
        assertFalse(vm.uiState.value.submitSuccess)
        assertEquals(StagedBookingSyncState.STAGED, bookingStore.rows["a"]!!.syncState)
    }

    // --- Successful submission triggers dispatch (brief Part I steps 4-5) --------------------------

    @Test
    fun `a successful submission triggers the dispatch pass over exactly this draft's bookings`() = runTest {
        seedBooking("a", "Air leak")
        seedBooking("b", "Loose bolt")
        seedBooking("elsewhere", "Not mine", key = "emp=EMP-A|tpl=999")
        val client = FakeBookingDispatchClient { BookingDispatchResult.Success(11L) }

        val vm = viewModel(client)
        advanceUntilIdle()
        vm.submitChecksheet()
        advanceUntilIdle()

        assertTrue(vm.uiState.value.submitSuccess)
        assertEquals(setOf("a", "b"), client.invocations.map { it.localBookingId }.toSet())
        assertEquals(StagedBookingSyncState.SENT, bookingStore.rows["a"]!!.syncState)
        assertEquals(StagedBookingSyncState.SENT, bookingStore.rows["b"]!!.syncState)
        // Another draft's booking is untouched.
        assertEquals(StagedBookingSyncState.STAGED, bookingStore.rows["elsewhere"]!!.syncState)
        assertEquals(0, vm.uiState.value.stagedBookingCount)
        assertTrue(vm.uiState.value.bookingDispatchMessage!!.contains("2 booking(s) sent"))
    }

    // --- Partial failure (brief Part L) ------------------------------------------------------------

    @Test
    fun `partial dispatch failure keeps the checksheet SUBMITTED and reports the pending count`() = runTest {
        seedBooking("a", "Air leak")
        seedBooking("b", "Loose bolt")
        val client = FakeBookingDispatchClient { booking ->
            if (booking.localBookingId == "b") BookingDispatchResult.Failure("Server rejected this booking.")
            else BookingDispatchResult.Success(11L)
        }

        val vm = viewModel(client)
        advanceUntilIdle()
        vm.submitChecksheet()
        advanceUntilIdle()

        // The checksheet's own transaction completed independently and stays successful.
        assertTrue(vm.uiState.value.submitSuccess)
        assertEquals(StagedBookingSyncState.SENT, bookingStore.rows["a"]!!.syncState)
        assertEquals(StagedBookingSyncState.FAILED, bookingStore.rows["b"]!!.syncState)
        // Neither is deleted - the failed one is retryable, the sent one is history.
        assertEquals(2, bookingStore.rows.size)
        assertEquals(1, vm.uiState.value.stagedBookingCount)
        assertTrue(vm.uiState.value.bookingDispatchMessage!!.contains("1 still pending synchronization"))
    }

    @Test
    fun `an already-SENT booking is never re-dispatched on a later submission`() = runTest {
        seedBooking("already", "Air leak", StagedBookingSyncState.SENT)
        seedBooking("fresh", "Loose bolt")
        val client = FakeBookingDispatchClient { BookingDispatchResult.Success(11L) }

        val vm = viewModel(client)
        advanceUntilIdle()
        vm.submitChecksheet()
        advanceUntilIdle()

        assertEquals(listOf("fresh"), client.invocations.map { it.localBookingId })
    }

    // --- Unreachable server: nothing faked, everything retryable -----------------------------------

    @Test
    fun `when every send fails nothing is faked and the bookings stay pending on the device`() = runTest {
        seedBooking("a", "Air leak")
        seedBooking("b", "Loose bolt")
        val client = FakeBookingDispatchClient { BookingDispatchResult.Failure("Could not reach the server.") }

        val vm = viewModel(client)
        advanceUntilIdle()
        vm.submitChecksheet()
        advanceUntilIdle()

        assertTrue(vm.uiState.value.submitSuccess)
        assertEquals(2, bookingStore.rows.size)
        assertTrue(bookingStore.rows.values.all { it.syncState == StagedBookingSyncState.FAILED })
        assertEquals(2, vm.uiState.value.stagedBookingCount)
        assertTrue(vm.uiState.value.bookingDispatchMessage!!.contains("2 booking(s) still pending synchronization"))
    }

    @Test
    fun `bookings are sent with the id of the checksheet that was just submitted`() = runTest {
        seedBooking("a", "Air leak")
        val client = FakeBookingDispatchClient { BookingDispatchResult.Success(11L) }

        val vm = viewModel(client)
        advanceUntilIdle()
        vm.submitChecksheet()
        advanceUntilIdle()

        val submittedId = vm.uiState.value.checksheetId
        assertNotNull(submittedId)
        assertEquals(listOf(submittedId), client.checksheetIds)
    }

    @Test
    fun `a resubmission after rejection re-sends only what never reached the server`() = runTest {
        // First submission: one booking lands, one does not.
        seedBooking("landed", "Air leak")
        seedBooking("lost", "Loose bolt")
        val first = FakeBookingDispatchClient { b ->
            if (b.localBookingId == "lost") BookingDispatchResult.Failure("Could not reach the server.")
            else BookingDispatchResult.Success(11L)
        }
        val vm = viewModel(first)
        advanceUntilIdle()
        vm.submitChecksheet()
        advanceUntilIdle()

        // Rejected, corrected, resubmitted - a new booking is added meanwhile.
        seedBooking("new", "Brush worn")
        val second = FakeBookingDispatchClient { BookingDispatchResult.Success(12L) }
        val reopened = viewModel(second)
        advanceUntilIdle()
        reopened.submitChecksheet()
        advanceUntilIdle()

        // The SENT booking is never sent twice; the lost one and the genuinely new one are sent
        // (the lost one under its SAME client_booking_id, so the server cannot duplicate it).
        assertEquals(setOf("lost", "new"), second.invocations.map { it.localBookingId }.toSet())
        assertTrue(bookingStore.rows.values.all { it.syncState == StagedBookingSyncState.SENT })
    }

    @Test
    fun `submitting a checksheet with no staged bookings behaves exactly as before`() = runTest {
        val client = FakeBookingDispatchClient()
        val vm = viewModel(client)
        advanceUntilIdle()
        vm.submitChecksheet()
        advanceUntilIdle()

        assertTrue(vm.uiState.value.submitSuccess)
        assertTrue(client.invocations.isEmpty())
        assertEquals("Checksheet submitted.", vm.uiState.value.bookingDispatchMessage)
    }

    // --- Discard with staged bookings (brief Part N) -----------------------------------------------

    @Test
    fun `discarding a draft removes its unsent bookings but never a SENT one`() = runTest {
        seedBooking("unsent-1", "Air leak")
        seedBooking("unsent-2", "Loose bolt", StagedBookingSyncState.FAILED)
        seedBooking("sent", "Cracked hose", StagedBookingSyncState.SENT)
        seedBooking("other-draft", "Not mine", key = "emp=EMP-A|tpl=999")

        val vm = viewModel()
        advanceUntilIdle()
        vm.onFieldValueChanged(1, "42")
        advanceUntilIdle()
        assertEquals(1, draftStore.rows.size)

        vm.discardLocalDraft()
        advanceUntilIdle()

        assertTrue("the draft itself is gone", draftStore.rows.isEmpty())
        // Server-confirmed history is preserved even here.
        assertEquals(setOf("sent", "other-draft"), bookingStore.rows.keys)
        assertEquals(StagedBookingSyncState.SENT, bookingStore.rows["sent"]!!.syncState)
        assertEquals(0, vm.uiState.value.stagedBookingCount)
        assertFalse(vm.uiState.value.hasLocalDraft)
    }

    @Test
    fun `cancelling the discard dialog touches nothing - discardLocalDraft is simply never called`() = runTest {
        seedBooking("a", "Air leak")
        val vm = viewModel()
        advanceUntilIdle()
        vm.onFieldValueChanged(1, "42")
        advanceUntilIdle()

        val draftsBefore = draftStore.rows.toMap()
        val bookingsBefore = bookingStore.rows.toMap()

        // Cancel is a pure UI dismissal: the ViewModel is not asked to do anything at all.
        assertEquals(draftsBefore, draftStore.rows.toMap())
        assertEquals(bookingsBefore, bookingStore.rows.toMap())
        assertEquals(1, vm.uiState.value.stagedBookingCount)
        assertTrue(vm.uiState.value.hasLocalDraft)
    }

    // --- Fakes ----------------------------------------------------------------------------------

    private class FakeTemplateRepo : ChecksheetTemplateRepository {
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
                    )
                )
            )

        override suspend fun getTemplates(): List<ChecksheetTemplate> = emptyList()
    }

    private class SubmissionApi : ChecksheetApi {
        var failCreate = false
        var failSubmit = false

        override suspend fun createChecksheet(request: ChecksheetHeaderCreateRequest): ChecksheetHeaderResponse {
            if (failCreate) throw IOException("simulated network failure")
            return ChecksheetHeaderResponse(id = 123)
        }

        override suspend fun updateChecksheet(
            checksheetId: Int,
            request: ChecksheetHeaderUpdateRequest
        ): ChecksheetHeaderResponse = ChecksheetHeaderResponse(id = checksheetId)

        override suspend fun updateStatus(
            checksheetId: Int,
            request: ChecksheetStatusUpdateRequest
        ): ChecksheetHeaderResponse {
            if (failSubmit) throw IOException("simulated network failure")
            return ChecksheetHeaderResponse(id = checksheetId)
        }

        override suspend fun getChecksheets(
            skip: Int, limit: Int, search: String?, status: String?, sectionId: Int?,
            equipmentId: Int?, locomotiveId: Int?, locomotiveType: String?, technology: String?,
            workType: String?, dateFrom: String?, dateTo: String?, shedVisitId: Int?,
            scheduleFamily: String?, scheduleVariant: String?, workflowStageType: String?,
            sortBy: String?, sortOrder: String
        ): PaginatedChecksheetResponse = PaginatedChecksheetResponse(emptyList(), 0)

        override suspend fun getChecksheetDetail(checksheetId: Int): ChecksheetDetail =
            throw IllegalStateException("not used by this test")

        override suspend fun downloadChecksheetPdf(checksheetId: Int): Response<ResponseBody> =
            throw UnsupportedOperationException("not used by this test")

        override suspend fun downloadCombinedTbTaPdf(shedVisitId: Int): Response<ResponseBody> =
            throw UnsupportedOperationException("not used by this test")
    }
}
