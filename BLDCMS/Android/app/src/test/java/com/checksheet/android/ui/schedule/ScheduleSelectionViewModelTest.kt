package com.checksheet.android.ui.schedule

import com.checksheet.android.data.model.ActiveShedVisit
import com.checksheet.android.data.model.ChecksheetWorkResponse
import com.checksheet.android.data.model.Locomotive
import com.checksheet.android.domain.repository.LocomotiveRepository
import com.checksheet.android.domain.repository.ShedVisitRepository
import com.checksheet.android.domain.workflow.ScheduleFamily
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import retrofit2.HttpException
import retrofit2.Response
import java.io.IOException

/**
 * Covers the Active Shed Locomotives list: GET /shed-visits/active is called with no
 * schedule_family filter (every active visit is listed, for every section/schedule family - task
 * brief items 4/16, Android must not reconstruct server authorization by pre-filtering this list),
 * only what the API actually returns is shown (never fabricated/master-data entries), nullable
 * locomotive_type/technology are handled without a crash, empty vs. server-failure produce distinct
 * sealed states, retry re-calls the API, and selecting a visit resolves the correct row's data
 * (including its own local locomotive id) into the checksheet work-queue navigation args - never
 * some other row's, and even when technology/scheduleVariant are absent (e.g. a non-Minor visit).
 */
@OptIn(ExperimentalCoroutinesApi::class)
class ScheduleSelectionViewModelTest {
    private val dispatcher = StandardTestDispatcher()

    private lateinit var shedVisitRepository: FakeShedVisitRepository
    private lateinit var locomotiveRepository: FakeLocomotiveRepository
    private lateinit var viewModel: ScheduleSelectionViewModel

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
        shedVisitRepository = FakeShedVisitRepository()
        locomotiveRepository = FakeLocomotiveRepository()
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private fun createViewModel(): ScheduleSelectionViewModel =
        ScheduleSelectionViewModel(shedVisitRepository, locomotiveRepository).also { viewModel = it }

    @Test
    fun load_callsApiWithNoScheduleFamilyFilter_listsEveryActiveVisit() = runTest {
        createViewModel()
        advanceUntilIdle()

        assertEquals(listOf<String?>(null), shedVisitRepository.requestedScheduleFamilies)
    }

    @Test
    fun load_success_populatesLoadedStateWithOnlyReturnedVisits() = runTest {
        val visits = listOf(
            visit(shedVisitId = 1, locoNumber = "LOCO-1"),
            visit(shedVisitId = 2, locoNumber = "LOCO-2")
        )
        shedVisitRepository.visitsToReturn = visits
        createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertTrue(state is ScheduleSelectionUiState.Loaded)
        assertEquals(visits, (state as ScheduleSelectionUiState.Loaded).visits)
        assertEquals(2, state.visits.size)
    }

    @Test
    fun load_scheduleVariantComesFromVisitResponse_notALocalPicker() = runTest {
        shedVisitRepository.visitsToReturn = listOf(visit(shedVisitId = 1, locoNumber = "LOCO-1", scheduleVariant = "IB"))
        createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value as ScheduleSelectionUiState.Loaded
        assertEquals("IB", state.visits.single().scheduleVariant)
    }

    @Test
    fun load_nullableLocomotiveTypeAndTechnology_handledSafelyWithoutCrash() = runTest {
        shedVisitRepository.visitsToReturn = listOf(
            visit(shedVisitId = 1, locoNumber = "LOCO-1", locomotiveType = null, technology = null)
        )
        createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value as ScheduleSelectionUiState.Loaded
        val onlyVisit = state.visits.single()
        assertNull(onlyVisit.locomotiveType)
        assertNull(onlyVisit.technology)
    }

    @Test
    fun onVisitSelected_nullTechnology_stillNavigates_workQueueDecidesConfiguration() = runTest {
        shedVisitRepository.visitsToReturn = listOf(visit(shedVisitId = 1, locoNumber = "LOCO-1", technology = null))
        locomotiveRepository.locomotives = listOf(
            Locomotive(id = 5, locoNumber = "LOCO-1", locoModel = "M1", technology = "AC", isActive = true)
        )
        createViewModel()
        advanceUntilIdle()

        viewModel.onVisitSelected((viewModel.uiState.value as ScheduleSelectionUiState.Loaded).visits.single())
        advanceUntilIdle()

        // Selection is no longer gated on technology being present - a visit whose schedule turns
        // out not to be configured is a work-queue-screen state (configured=false), never a reason
        // to block selection from this list (task brief item 6).
        assertEquals(5, viewModel.navigationEvent.value?.locomotiveId)
        assertNull(viewModel.navigationEvent.value?.technology)
    }

    @Test
    fun load_emptyList_producesDistinctEmptyLoadedState() = runTest {
        shedVisitRepository.visitsToReturn = emptyList()
        createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertTrue(state is ScheduleSelectionUiState.Loaded)
        assertTrue((state as ScheduleSelectionUiState.Loaded).visits.isEmpty())
    }

    @Test
    fun load_serverFailure_producesDistinctErrorState_notEmpty() = runTest {
        shedVisitRepository.failWith502 = true
        createViewModel()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertTrue(state is ScheduleSelectionUiState.Error)
        assertEquals("Unable to load active shed locomotives.", (state as ScheduleSelectionUiState.Error).message)
    }

    @Test
    fun load_networkFailure_producesErrorState() = runTest {
        shedVisitRepository.failWithIOException = true
        createViewModel()
        advanceUntilIdle()

        assertTrue(viewModel.uiState.value is ScheduleSelectionUiState.Error)
    }

    @Test
    fun retry_reloadsVisits_callsApiAgain() = runTest {
        shedVisitRepository.failWith502 = true
        createViewModel()
        advanceUntilIdle()
        assertTrue(viewModel.uiState.value is ScheduleSelectionUiState.Error)

        shedVisitRepository.failWith502 = false
        shedVisitRepository.visitsToReturn = listOf(visit(shedVisitId = 1, locoNumber = "LOCO-1"))
        viewModel.retry()
        advanceUntilIdle()

        assertEquals(2, shedVisitRepository.requestedScheduleFamilies.size)
        assertTrue(viewModel.uiState.value is ScheduleSelectionUiState.Loaded)
    }

    @Test
    fun onVisitSelected_multipleVisits_navigatesWithSelectedRowsOwnData_notAnotherRows() = runTest {
        val visitOne = visit(shedVisitId = 1, locoNumber = "LOCO-1", scheduleVariant = "IA", locomotiveType = "TypeA", technology = "AC")
        val visitTwo = visit(shedVisitId = 2, locoNumber = "LOCO-2", scheduleVariant = "IC", locomotiveType = "TypeB", technology = "DC")
        shedVisitRepository.visitsToReturn = listOf(visitOne, visitTwo)
        locomotiveRepository.locomotives = listOf(
            Locomotive(id = 101, locoNumber = "LOCO-1", locoModel = "M1", technology = "AC", isActive = true),
            Locomotive(id = 202, locoNumber = "LOCO-2", locoModel = "M2", technology = "DC", isActive = true)
        )
        createViewModel()
        advanceUntilIdle()

        viewModel.onVisitSelected(visitTwo)
        advanceUntilIdle()

        val navArgs = viewModel.navigationEvent.value
        assertEquals(202, navArgs?.locomotiveId)
        assertEquals(2, navArgs?.shedVisitId)
        assertEquals("IC", navArgs?.scheduleVariant)
        assertEquals("LOCO-2", navArgs?.locomotiveNumber)
        assertEquals("TypeB", navArgs?.locomotiveType)
        assertEquals("DC", navArgs?.technology)
    }

    @Test
    fun onVisitSelected_passesShedVisitIdIntoNavigationArgs() = runTest {
        val theVisit = visit(shedVisitId = 42, locoNumber = "LOCO-9")
        shedVisitRepository.visitsToReturn = listOf(theVisit)
        locomotiveRepository.locomotives = listOf(
            Locomotive(id = 9, locoNumber = "LOCO-9", locoModel = "M9", technology = "AC", isActive = true)
        )
        createViewModel()
        advanceUntilIdle()

        viewModel.onVisitSelected(theVisit)
        advanceUntilIdle()

        assertEquals(42, viewModel.navigationEvent.value?.shedVisitId)
    }

    @Test
    fun onVisitSelected_majorFamily_navigatesToMajorEvent_notMinor() = runTest {
        val theVisit = visit(shedVisitId = 61, locoNumber = "LOCO-M1", scheduleVariant = "IOH").copy(
            scheduleFamily = ScheduleFamily.MAJOR
        )
        shedVisitRepository.visitsToReturn = listOf(theVisit)
        locomotiveRepository.locomotives = listOf(
            Locomotive(id = 61, locoNumber = "LOCO-M1", locoModel = "M1", technology = "AC", isActive = true)
        )
        createViewModel()
        advanceUntilIdle()

        viewModel.onVisitSelected(theVisit)
        advanceUntilIdle()

        // Family dispatch (task brief item 2): a MAJOR visit must go through majorNavigationEvent,
        // never the Minor one - Major must never be routed through MinorScheduleWorkflow.
        assertNull(viewModel.navigationEvent.value)
        assertEquals(61, viewModel.majorNavigationEvent.value?.locomotiveId)
        assertEquals(61, viewModel.majorNavigationEvent.value?.shedVisitId)
        assertEquals("IOH", viewModel.majorNavigationEvent.value?.scheduleVariant)
        assertEquals("LOCO-M1", viewModel.majorNavigationEvent.value?.locomotiveNumber)
    }

    @Test
    fun onVisitSelected_minorFamily_neverPopulatesMajorEvent() = runTest {
        val theVisit = visit(shedVisitId = 62, locoNumber = "LOCO-N1")
        shedVisitRepository.visitsToReturn = listOf(theVisit)
        locomotiveRepository.locomotives = listOf(
            Locomotive(id = 62, locoNumber = "LOCO-N1", locoModel = "M1", technology = "AC", isActive = true)
        )
        createViewModel()
        advanceUntilIdle()

        viewModel.onVisitSelected(theVisit)
        advanceUntilIdle()

        assertNull(viewModel.majorNavigationEvent.value)
        assertEquals(62, viewModel.navigationEvent.value?.locomotiveId)
    }

    @Test
    fun consumeMajorNavigationEvent_clearsTheEvent() = runTest {
        val theVisit = visit(shedVisitId = 63, locoNumber = "LOCO-M2").copy(scheduleFamily = ScheduleFamily.MAJOR)
        shedVisitRepository.visitsToReturn = listOf(theVisit)
        locomotiveRepository.locomotives = listOf(
            Locomotive(id = 63, locoNumber = "LOCO-M2", locoModel = "M1", technology = "AC", isActive = true)
        )
        createViewModel()
        advanceUntilIdle()
        viewModel.onVisitSelected(theVisit)
        advanceUntilIdle()
        assertNotNull(viewModel.majorNavigationEvent.value)

        viewModel.consumeMajorNavigationEvent()

        assertNull(viewModel.majorNavigationEvent.value)
    }

    @Test
    fun onVisitSelected_noLocalLocomotiveRecord_producesSelectionError_neverNavigates() = runTest {
        val theVisit = visit(shedVisitId = 7, locoNumber = "LOCO-7")
        shedVisitRepository.visitsToReturn = listOf(theVisit)
        locomotiveRepository.locomotives = emptyList()
        createViewModel()
        advanceUntilIdle()

        viewModel.onVisitSelected(theVisit)
        advanceUntilIdle()

        assertNull(viewModel.navigationEvent.value)
        assertTrue(viewModel.selectionError.value?.contains("LOCO-7") == true)
    }

    private fun visit(
        shedVisitId: Int,
        locoNumber: String,
        scheduleVariant: String? = "IA",
        locomotiveType: String? = "WDG4",
        technology: String? = "AC"
    ) = ActiveShedVisit(
        shedVisitId = shedVisitId,
        locoNumber = locoNumber,
        scheduleFamily = ScheduleFamily.MINOR,
        scheduleVariant = scheduleVariant,
        status = "IN_SHED",
        arrivalAt = "2026-09-04T00:00:00Z",
        locomotiveType = locomotiveType,
        technology = technology
    )

    private class FakeShedVisitRepository : ShedVisitRepository {
        var visitsToReturn: List<ActiveShedVisit> = emptyList()
        var failWith502 = false
        var failWithIOException = false
        val requestedScheduleFamilies = mutableListOf<String?>()

        override suspend fun getActiveShedVisits(scheduleFamily: String?): List<ActiveShedVisit> {
            requestedScheduleFamilies.add(scheduleFamily)
            if (failWith502) {
                throw HttpException(Response.error<Any>(502, "".toResponseBody(null)))
            }
            if (failWithIOException) {
                throw IOException("network unreachable")
            }
            return visitsToReturn
        }

        override suspend fun getChecksheetWork(shedVisitId: Int): ChecksheetWorkResponse =
            throw UnsupportedOperationException("not used by this test")
    }

    private class FakeLocomotiveRepository : LocomotiveRepository {
        var locomotives: List<Locomotive> = emptyList()

        override suspend fun getLocomotives(): List<Locomotive> = locomotives

        override suspend fun searchLocomotives(query: String): List<Locomotive> =
            locomotives.filter { it.locoNumber.startsWith(query) }
    }
}
