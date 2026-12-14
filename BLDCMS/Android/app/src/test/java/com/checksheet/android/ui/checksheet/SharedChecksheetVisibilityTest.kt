package com.checksheet.android.ui.checksheet

import androidx.lifecycle.SavedStateHandle
import com.checksheet.android.data.model.ActiveShedVisit
import com.checksheet.android.data.model.ChecksheetWorkResponse
import com.checksheet.android.data.model.InspectionWorkItem
import com.checksheet.android.domain.checksheet.ChecksheetConflict
import com.checksheet.android.domain.repository.ShedVisitRepository
import com.checksheet.android.domain.workflow.WorkItemState
import com.checksheet.android.ui.minorschedule.MinorScheduleViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import retrofit2.HttpException
import retrofit2.Response

/**
 * The Android half of shared checksheet visibility.
 *
 * Android is not the authority here and does not filter anything itself: it renders whatever the
 * server says is still actionable, re-asks whenever the work screen is resumed, and turns the
 * server's duplicate refusal into a message the technician can act on. These tests pin those three
 * behaviours - the rule itself is enforced and tested in BL-DCMS
 * (backend/tests/test_shared_checksheet_visibility.py).
 */
@OptIn(ExperimentalCoroutinesApi::class)
class SharedChecksheetVisibilityTest {

    private val dispatcher = StandardTestDispatcher()
    private lateinit var repository: RecordingShedVisitRepository
    private val json = Json { ignoreUnknownKeys = true }

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
        repository = RecordingShedVisitRepository()
    }

    @After
    fun tearDown() = Dispatchers.resetMain()

    private class RecordingShedVisitRepository : ShedVisitRepository {
        /** Successive answers, so a refresh can legitimately return something different. */
        val responses = ArrayDeque<ChecksheetWorkResponse>()
        var calls = 0
        override suspend fun getActiveShedVisits(scheduleFamily: String?): List<ActiveShedVisit> =
            throw UnsupportedOperationException("not used")
        override suspend fun getChecksheetWork(shedVisitId: Int): ChecksheetWorkResponse {
            calls++
            return if (responses.size > 1) responses.removeFirst() else responses.first()
        }
    }

    private fun inspection(templateId: Int, status: String? = null, checksheetId: Int? = null) =
        InspectionWorkItem(
            applicabilityId = templateId,
            templateId = templateId,
            templateName = "Performa $templateId",
            sectionId = 3,
            isRequired = true,
            existingChecksheetId = checksheetId,
            existingStatus = status,
        )

    private fun work(vararg items: InspectionWorkItem) = ChecksheetWorkResponse(
        shedVisitId = 55, locoNumber = "39015", scheduleFamily = "MINOR", scheduleVariant = "IA",
        technology = "3_PHASE", sectionId = 3, sectionName = "M2-HR", isShiftSection = false,
        configured = true, inspectionItems = items.toList(),
    )

    private fun viewModel() = MinorScheduleViewModel(
        repository,
        FakeChecksheetDraftStore(),
        FixedEmployeeProvider("EMP-A"),
        SavedStateHandle(mapOf("locomotiveId" to "1", "shedVisitId" to "55", "locomotiveNumber" to "39015")),
    )

    // --- the work list is whatever the server says, nothing more -------------------------------

    @Test
    fun `the work list renders exactly the requirements the server still offers`() = runTest {
        // The server has already dropped the requirement another technician submitted; Android
        // must not resurrect it from anything it knows locally.
        repository.responses += work(inspection(101))
        val viewModel = viewModel()
        advanceUntilIdle()

        assertEquals(listOf(101), viewModel.uiState.value.inspectionItems.map { it.templateId })
    }

    @Test
    fun `a rejected requirement comes back carrying the same checksheet id to resume`() = runTest {
        repository.responses += work(inspection(101, status = "REJECTED", checksheetId = 900))
        val viewModel = viewModel()
        advanceUntilIdle()

        val item = viewModel.uiState.value.inspectionItems.single()
        assertEquals(WorkItemState.REJECTED, item.state)
        assertEquals(900, item.existingChecksheetId)   // resumes the SAME row, never a new one
    }

    @Test
    fun `refreshing re-asks the server and drops work someone else has taken`() = runTest {
        repository.responses += work(inspection(101), inspection(102))
        repository.responses += work(inspection(102))          // 101 submitted by someone else
        val viewModel = viewModel()
        advanceUntilIdle()
        assertEquals(listOf(101, 102), viewModel.uiState.value.inspectionItems.map { it.templateId })

        viewModel.refresh()                                     // what the screen does on resume
        advanceUntilIdle()

        assertEquals(listOf(102), viewModel.uiState.value.inspectionItems.map { it.templateId })
        assertEquals(2, repository.calls)
    }

    @Test
    fun `refresh asks the server again rather than trusting the list it already has`() = runTest {
        repository.responses += work(inspection(101))
        val viewModel = viewModel()
        advanceUntilIdle()

        viewModel.refresh()
        advanceUntilIdle()

        assertEquals(2, repository.calls)
    }

    // --- the stale-client refusal -------------------------------------------------------------

    private fun conflict(code: String, message: String, status: String, id: Int = 900) =
        HttpException(
            Response.error<Any>(
                409,
                """{"detail":{"code":"$code","message":"$message","existing_checksheet_id":$id,
                   "existing_status":"$status"}}""".toResponseBody("application/json".toMediaType()),
            )
        )

    @Test
    fun `an already-submitted refusal is read as such, with the server's own words`() {
        val parsed = ChecksheetConflict.from(
            conflict(ChecksheetConflict.ALREADY_SUBMITTED,
                "This checksheet has already been submitted for this shed visit and is no longer available. " +
                    "Refresh your work list.", "SUBMITTED"),
            json,
        )!!

        assertTrue(parsed.isAlreadySubmitted)
        assertEquals("SUBMITTED", parsed.existingStatus)
        assertEquals(900, parsed.existingChecksheetId)
        assertTrue(parsed.message.contains("already been submitted"))
        assertFalse(parsed.message.contains("Unable to"))       // never the generic failure
    }

    @Test
    fun `an already-exists refusal is a resume, not a submitted one`() {
        val parsed = ChecksheetConflict.from(
            conflict(ChecksheetConflict.ALREADY_EXISTS, "Open the existing checksheet instead.", "DRAFT"),
            json,
        )!!

        assertEquals(ChecksheetConflict.ALREADY_EXISTS, parsed.code)
        assertFalse(parsed.isAlreadySubmitted)
        assertEquals("DRAFT", parsed.existingStatus)
    }

    @Test
    fun `an unrelated failure is never rendered as a checksheet conflict`() {
        val notConflict = HttpException(Response.error<Any>(500, "boom".toResponseBody(null)))
        val wrongShape = HttpException(
            Response.error<Any>(409, """{"detail":"plain string"}""".toResponseBody("application/json".toMediaType()))
        )
        val unreadable = HttpException(Response.error<Any>(409, "<html>".toResponseBody(null)))

        assertNull(ChecksheetConflict.from(notConflict, json))
        assertNull(ChecksheetConflict.from(wrongShape, json))
        assertNull(ChecksheetConflict.from(unreadable, json))   // parses to nothing, never throws
    }
}
