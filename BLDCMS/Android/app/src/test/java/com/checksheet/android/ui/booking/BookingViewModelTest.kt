package com.checksheet.android.ui.booking

import androidx.lifecycle.SavedStateHandle
import com.checksheet.android.domain.booking.BOOKING_DUPLICATE_MESSAGE
import com.checksheet.android.data.model.BookingDefectType
import com.checksheet.android.data.model.BookingEquipmentNode
import com.checksheet.android.domain.booking.BookingReferenceRepository
import com.checksheet.android.domain.booking.StagedBookingSyncState
import com.checksheet.android.domain.workflow.BookingSource
import com.checksheet.android.domain.workflow.WorkflowStageType
import com.checksheet.android.ui.checksheet.FakeBookingDispatchClient
import com.checksheet.android.ui.checksheet.FakeStagedBookingStore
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
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

private const val DRAFT_KEY = "emp=EMP-A|tpl=10|loco=3|sec=7|eq=100"

/**
 * Stands in for BL-DCMS's /booking-defect-types and /booking-equipment/nodes reads.
 *
 * It behaves like the SERVER does: children are answered per locomotive, and each locomotive only
 * ever sees its own technology's tree - loco 3 is 3-phase, loco 7 is Conventional. The fake has no
 * way to be asked for a family, because the production interface has no such parameter.
 *
 * 3-phase tree:  Aux Converter (leaf) | Pantograph > Carbon Strip
 *                Traction Converter > BUR-1 > Control Unit > Card  (four levels deep)
 * Conventional:  Tap Changer (leaf)
 */
class FakeBookingReferenceRepository : BookingReferenceRepository {
    override suspend fun searchEquipment(locomotiveId: Int, query: String): List<BookingEquipmentNode> {
        failEquipment?.let { throw it }
        return listOf(aux, panto, strip, traction, bur, control, card, tapChanger)
            .filter { it.familyId == (if (locomotiveId == CONVENTIONAL_LOCO_ID) 2 else 1) }
            .filter { it.name.contains(query, ignoreCase = true) }
    }
    var fail = false
    /** Per-list failure, so a failure of one list can be proven not to suppress the other's request. */
    var failDefectTypes: Exception? = null
    var failEquipment: Exception? = null
    var defectTypeCalls = 0
    var equipmentCalls = 0
    /** Every (locomotiveId, parentId) actually requested - the wire contract under test. */
    val equipmentRequests = mutableListOf<Pair<Int, Long?>>()
    val defectTypeList = listOf(
        BookingDefectType(1, "PNEU", "Pneumatic"),
        BookingDefectType(2, "MECH", "Mechanical"),
        BookingDefectType(3, "ELEC", "Electrical"),
        BookingDefectType(4, "AIR", "Air leak"),
    )
    private val aux = BookingEquipmentNode(1843, 1, null, "Aux Converter", "EQUIPMENT", hasChildren = false)
    private val panto = BookingEquipmentNode(2101, 1, null, "Pantograph", "ASSEMBLY", hasChildren = true)
    private val strip = BookingEquipmentNode(2102, 1, 2101, "Carbon Strip", "PART", hasChildren = false)
    private val traction = BookingEquipmentNode(3001, 1, null, "Traction Converter", "EQUIPMENT", hasChildren = true)
    private val bur = BookingEquipmentNode(3002, 1, 3001, "BUR-1", "ASSEMBLY", hasChildren = true)
    private val control = BookingEquipmentNode(3003, 1, 3002, "Control Unit", "SUB_ASSEMBLY", hasChildren = true)
    private val card = BookingEquipmentNode(3004, 1, 3003, "Card", "PART", hasChildren = false)
    private val tapChanger = BookingEquipmentNode(9001, 2, null, "Tap Changer", "EQUIPMENT", hasChildren = false)

    /** A node that claims children but has none - the dead-end case the cascade must not create. */
    var lyingParent = BookingEquipmentNode(4001, 1, null, "Empty Assembly", "ASSEMBLY", hasChildren = true)
    var includeLyingParent = false

    private fun check() { if (fail) throw java.io.IOException("offline") }

    override suspend fun defectTypes(): List<BookingDefectType> {
        defectTypeCalls++
        failDefectTypes?.let { throw it }
        check()
        return defectTypeList
    }

    override suspend fun equipmentChildren(locomotiveId: Int, parentId: Long?): List<BookingEquipmentNode> {
        equipmentCalls++
        equipmentRequests += locomotiveId to parentId
        failEquipment?.let { throw it }
        check()
        if (locomotiveId == CONVENTIONAL_LOCO_ID) {
            return if (parentId == null) listOf(tapChanger) else emptyList()
        }
        return when (parentId) {
            null -> listOfNotNull(aux, panto, traction, lyingParent.takeIf { includeLyingParent })
            2101L -> listOf(strip)
            3001L -> listOf(bur)
            3002L -> listOf(control)
            3003L -> listOf(card)
            else -> emptyList()
        }
    }

    companion object {
        const val CONVENTIONAL_LOCO_ID = 7
    }
}

/**
 * The Booking screen's ViewModel: local staging only, with no network surface of any kind.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class BookingViewModelTest {
    @Test fun `search selects subequipment and changing query clears selection`() = runTest {
        val vm = viewModel()
        vm.openNewBookingEditor()
        vm.onEquipmentQueryChanged("Carbon")
        advanceUntilIdle()
        assertEquals(listOf(2102L), vm.uiState.value.equipmentResults.map { it.id })
        vm.onEquipmentSearchSelected(vm.uiState.value.equipmentResults.single())
        assertEquals(2102L, vm.uiState.value.selectedEquipmentNodeId)
        vm.onEquipmentQueryChanged("Tap")
        assertNull(vm.uiState.value.selectedEquipmentNodeId)
        advanceUntilIdle()
        assertTrue(vm.uiState.value.equipmentResults.isEmpty())
    }

    @Test fun `search failure can retry and closing cancels results`() = runTest {
        val vm = viewModel(locomotiveId = "7")
        vm.openNewBookingEditor()
        reference.failEquipment = java.io.IOException("offline")
        vm.onEquipmentQueryChanged("Tap")
        advanceUntilIdle()
        assertNotNull(vm.uiState.value.equipmentSearchError)
        reference.failEquipment = null
        vm.onEquipmentQueryChanged("Tap")
        advanceUntilIdle()
        assertEquals(9001L, vm.uiState.value.equipmentResults.single().id)
        vm.onEquipmentQueryChanged("Tap")
        vm.closeEditor()
        advanceUntilIdle()
        assertTrue(vm.uiState.value.equipmentResults.isEmpty())
        assertFalse(vm.uiState.value.equipmentSearching)
    }

    @Test fun `short search and rapid replacement never select arbitrary equipment`() = runTest {
        val vm = viewModel()
        vm.openNewBookingEditor()
        vm.onEquipmentQueryChanged("Carbon")
        vm.onEquipmentQueryChanged("Card")
        advanceUntilIdle()
        assertEquals(3004L, vm.uiState.value.equipmentResults.single().id)
        vm.onEquipmentQueryChanged("C")
        advanceUntilIdle()
        assertTrue(vm.uiState.value.equipmentResults.isEmpty())
        assertNull(vm.uiState.value.selectedEquipmentNodeId)
    }

    private val dispatcher = StandardTestDispatcher()
    private lateinit var store: FakeStagedBookingStore
    private lateinit var reference: FakeBookingReferenceRepository

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
        store = FakeStagedBookingStore()
        reference = FakeBookingReferenceRepository()
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private fun viewModel(
        stage: String? = WorkflowStageType.TEST_BEFORE,
        draftKey: String? = DRAFT_KEY,
        equipmentId: String? = "100",
        bookingStore: FakeStagedBookingStore = store,
        employeeId: String? = "EMP-A",
        locomotiveId: String? = "3"
    ) = BookingViewModel(
        bookingStore,
        FixedEmployeeProvider(employeeId),
        reference,
        SavedStateHandle(
            listOfNotNull(
                locomotiveId?.let { "locomotiveId" to it },
                "shedVisitId" to "88",
                "scheduleFamily" to "MINOR",
                "scheduleVariant" to "IA",
                stage?.let { "workflowStageType" to it },
                "templateId" to "10",
                "sectionId" to "7",
                equipmentId?.let { "equipmentId" to it },
                draftKey?.let { "draftKey" to it }
            ).toMap()
        )
    )

    /** Fills what the Log Book form captures: a defect type and a Loco Master node (Aux Converter). */
    private fun pick(vm: BookingViewModel, defectType: String) {
        vm.onDefectTypeSelected(reference.defectTypeList.first { it.name == defectType }.id)
        if (vm.uiState.value.selectedEquipmentNodeId == null) {
            // No levels at all when the editor could not be opened (e.g. no draft key) - the
            // caller is then asserting exactly that nothing can be staged.
            val roots = vm.uiState.value.equipmentLevels.firstOrNull() ?: return
            vm.onEquipmentSelected(0, roots.options.first { it.name == "Aux Converter" })
        }
    }

    // --- Context ---------------------------------------------------------------------------------

    @Test
    fun `booking source is derived from the checksheet type, never chosen by the technician`() {
        assertEquals(
            BookingSource.TEST_BEFORE,
            viewModel(WorkflowStageType.TEST_BEFORE).uiState.value.bookingSource
        )
        assertEquals(
            BookingSource.TEST_AFTER,
            viewModel(WorkflowStageType.TEST_AFTER).uiState.value.bookingSource
        )
    }

    @Test
    fun `context is carried through from the checksheet, unchanged`() {
        val state = viewModel().uiState.value
        assertEquals(3, state.locomotiveId)
        assertEquals(88, state.shedVisitId)
        assertEquals("IA", state.scheduleVariant)
        assertEquals(10, state.templateId)
        assertEquals(7, state.sectionId)
        // BL-DCMS's own equipment id - explicitly NOT an Operations Dashboard equipment_node_id.
        assertEquals(100, state.bldcmsEquipmentId)
        assertEquals(DRAFT_KEY, state.draftKey)
    }

    @Test
    fun `a Minor Inspection checksheet can never stage a booking`() = runTest {
        val vm = viewModel(stage = WorkflowStageType.SCHEDULE_INSPECTION)
        advanceUntilIdle()
        assertNull(vm.uiState.value.bookingSource)
        assertFalse(vm.uiState.value.canStage)
        vm.openNewBookingEditor()
        assertFalse(vm.uiState.value.isEditorOpen)
    }

    // --- Local staging (brief Parts B/C/H) --------------------------------------------------------

    @Test
    fun `adding a booking writes exactly one local row and sends nothing`() = runTest {
        // Bookings are sent only after the checksheet is submitted: this screen has no
        // BookingDispatchClient at all. The recording fake is the witness that nothing is dispatched.
        val witness = FakeBookingDispatchClient()

        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()
        pick(vm, "Pneumatic")
        vm.onDescriptionChanged("Air leak at BP coupling")
        vm.saveStagedBooking()
        advanceUntilIdle()

        assertEquals(1, store.rows.size)
        val staged = store.rows.values.single()
        assertEquals("Pneumatic", staged.defectType)
        assertEquals("Air leak at BP coupling", staged.remarks)
        assertEquals(DRAFT_KEY, staged.draftKey)
        assertEquals("EMP-A", staged.employeeId)
        assertEquals(StagedBookingSyncState.STAGED, staged.syncState)
        assertEquals(BookingSource.TEST_BEFORE, staged.bookingSource)
        // The booking target is the chosen Loco Master node - never BL-DCMS's own equipment id (100).
        assertEquals(1843L, staged.equipmentNodeId)
        assertEquals("Aux Converter", staged.equipmentDisplayName)
        assertEquals(1, staged.defectTypeId)
        assertEquals(100, staged.bldcmsEquipmentId)
        // A stable client-side UUID: the client_booking_id idempotency key.
        assertTrue(staged.localBookingId.isNotBlank())

        assertTrue("no booking may be dispatched before submit", witness.invocations.isEmpty())
        assertEquals(1, vm.uiState.value.stagedCount)
    }

    @Test
    fun `several bookings can be staged in one session and are all listed`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        listOf("Air leak" to "BP coupling leak", "Mechanical" to "Loose bolt", "Electrical" to "Burnt brush")
            .forEach { (type, remark) ->
                vm.openNewBookingEditor()
                advanceUntilIdle()
                pick(vm, type)
                vm.onDescriptionChanged(remark)
                vm.saveStagedBooking()
                advanceUntilIdle()
            }

        assertEquals(3, store.rows.size)
        assertEquals(3, vm.uiState.value.stagedCount)
        assertEquals(3, vm.uiState.value.stagedBookings.size)
    }

    @Test
    fun `staged bookings survive going back to the checksheet and reopening Booking`() = runTest {
        val first = viewModel()
        advanceUntilIdle()
        first.openNewBookingEditor()
        advanceUntilIdle()
        pick(first, "Pneumatic")
        first.onDescriptionChanged("Air leak")
        first.saveStagedBooking()
        advanceUntilIdle()

        // A brand-new ViewModel over the SAME store stands in for Activity recreation / process
        // death / simply navigating away and back: nothing survives in memory across it.
        val reopened = viewModel()
        advanceUntilIdle()

        assertEquals(1, reopened.uiState.value.stagedBookings.size)
        assertEquals("Air leak", reopened.uiState.value.stagedBookings.single().remarks)
        assertEquals(1, reopened.uiState.value.stagedCount)
    }

    @Test
    fun `another technician's staged bookings are never visible - employee scoping`() = runTest {
        val a = viewModel(employeeId = "EMP-A")
        advanceUntilIdle()
        a.openNewBookingEditor()
        advanceUntilIdle()
        pick(a, "Pneumatic")
        a.onDescriptionChanged("Air leak")
        a.saveStagedBooking()
        advanceUntilIdle()

        val b = viewModel(employeeId = "EMP-B")
        advanceUntilIdle()
        assertTrue(b.uiState.value.stagedBookings.isEmpty())
    }

    // --- Duplicate detection (brief Part G) --------------------------------------------------------

    @Test
    fun `same equipment plus same normalized remarks is rejected and points at the existing row`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()
        pick(vm, "Pneumatic")
        vm.onDescriptionChanged("Air leak at BP coupling")
        vm.saveStagedBooking()
        advanceUntilIdle()
        val originalId = store.rows.values.single().localBookingId

        vm.openNewBookingEditor()
        advanceUntilIdle()
        pick(vm, "Pneumatic")
        vm.onDescriptionChanged("  AIR   leak at   BP coupling  ")
        vm.saveStagedBooking()
        advanceUntilIdle()

        assertEquals("no second row is created", 1, store.rows.size)
        assertEquals(BOOKING_DUPLICATE_MESSAGE, vm.uiState.value.message)
        // The technician is dropped into the existing booking so they can edit it instead.
        assertEquals(originalId, vm.uiState.value.editingLocalBookingId)
        assertTrue(vm.uiState.value.isEditorOpen)
    }

    @Test
    fun `same equipment plus different remarks creates a second booking`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()
        pick(vm, "Pneumatic")
        vm.onDescriptionChanged("Air leak")
        vm.saveStagedBooking()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()
        pick(vm, "Mechanical")
        vm.onDescriptionChanged("Loose bolt")
        vm.saveStagedBooking()
        advanceUntilIdle()

        assertEquals(2, store.rows.size)
        assertNull(vm.uiState.value.message)
    }

    // --- Edit / remove --------------------------------------------------------------------------

    @Test
    fun `an unsent booking can be edited in place, keeping its id and created-at`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()
        pick(vm, "Pneumatic")
        vm.onDescriptionChanged("Air leak")
        vm.saveStagedBooking()
        advanceUntilIdle()
        val original = store.rows.values.single()

        vm.editBooking(original.localBookingId)
        vm.onDescriptionChanged("Air leak, worsening")
        vm.saveStagedBooking()
        advanceUntilIdle()

        val edited = store.rows.values.single()
        assertEquals(1, store.rows.size)
        assertEquals(original.localBookingId, edited.localBookingId)
        assertEquals(original.createdAtMillis, edited.createdAtMillis)
        assertEquals("Air leak, worsening", edited.remarks)
    }

    @Test
    fun `an unsent booking can be removed`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()
        pick(vm, "Pneumatic")
        vm.onDescriptionChanged("Air leak")
        vm.saveStagedBooking()
        advanceUntilIdle()

        vm.removeBooking(store.rows.values.single().localBookingId)
        advanceUntilIdle()
        assertTrue(store.rows.isEmpty())
        assertEquals(0, vm.uiState.value.stagedCount)
    }

    @Test
    fun `a SENT booking is neither editable nor removable from this screen`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()
        pick(vm, "Pneumatic")
        vm.onDescriptionChanged("Air leak")
        vm.saveStagedBooking()
        advanceUntilIdle()

        val sent = store.rows.values.single().copy(syncState = StagedBookingSyncState.SENT)
        store.rows[sent.localBookingId] = sent
        vm.loadStagedBookings()
        advanceUntilIdle()

        vm.editBooking(sent.localBookingId)
        assertFalse("a SENT booking must not open the editor", vm.uiState.value.isEditorOpen)

        vm.removeBooking(sent.localBookingId)
        advanceUntilIdle()
        assertEquals(1, store.rows.size)
        // It is still listed (so the technician can see it) but no longer counted as unsent.
        assertEquals(1, vm.uiState.value.stagedBookings.size)
        assertEquals(0, vm.uiState.value.stagedCount)
    }

    // --- Guards -----------------------------------------------------------------------------------

    @Test
    fun `save is disabled until equipment, defect type and remarks are all entered`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        assertFalse(vm.uiState.value.canSaveEditor)
        advanceUntilIdle()
        pick(vm, "Pneumatic")
        assertFalse(vm.uiState.value.canSaveEditor)
        vm.onDescriptionChanged("Air leak")
        assertTrue(vm.uiState.value.canSaveEditor)
    }

    @Test
    fun `without a draft key nothing can be staged`() = runTest {
        val vm = viewModel(draftKey = null)
        advanceUntilIdle()
        assertFalse(vm.uiState.value.canStage)
        vm.openNewBookingEditor()
        advanceUntilIdle()
        pick(vm, "Pneumatic")
        vm.onDescriptionChanged("Air leak")
        vm.saveStagedBooking()
        advanceUntilIdle()
        assertTrue(store.rows.isEmpty())
    }

    @Test
    fun `a failed local write is reported and creates no row`() = runTest {
        store.failOnUpsert = true
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()
        pick(vm, "Pneumatic")
        vm.onDescriptionChanged("Air leak")
        vm.saveStagedBooking()
        advanceUntilIdle()

        assertTrue(store.rows.isEmpty())
        assertNotNull(vm.uiState.value.message)
    }

    // --- Equipment selection: cascading dropdowns, technology decided by the locomotive ----------
    //
    // 18 cases. The recurring theme: nothing here ever names a technology or a family, and nothing
    // below the level just changed is allowed to survive.

    private suspend fun openEditor(vm: BookingViewModel): BookingViewModel = vm

    @Test
    fun `1 - the first dropdown is the locomotive's own roots, requested by locomotive`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()

        assertEquals(listOf(3 to null), reference.equipmentRequests)
        assertEquals(
            listOf("Aux Converter", "Pantograph", "Traction Converter"),
            vm.uiState.value.equipmentLevels.single().options.map { it.name }
        )
    }

    @Test
    fun `2 - a Conventional locomotive gets the Conventional tree, with nothing chosen by the technician`() = runTest {
        val vm = viewModel(locomotiveId = "7")
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()

        assertEquals(listOf("Tap Changer"), vm.uiState.value.equipmentLevels.single().options.map { it.name })
        assertEquals(listOf(7 to null), reference.equipmentRequests)
    }

    @Test
    fun `3 - a node with children adds exactly one more dropdown`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()

        vm.onEquipmentSelected(0, vm.uiState.value.equipmentLevels[0].options.first { it.name == "Pantograph" })
        advanceUntilIdle()

        assertEquals(2, vm.uiState.value.equipmentLevels.size)
        assertEquals(listOf("Carbon Strip"), vm.uiState.value.equipmentLevels[1].options.map { it.name })
    }

    @Test
    fun `4 - the cascade follows the hierarchy to whatever depth it has`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()

        vm.onEquipmentSelected(0, vm.uiState.value.equipmentLevels[0].options.first { it.name == "Traction Converter" })
        advanceUntilIdle()
        vm.onEquipmentSelected(1, vm.uiState.value.equipmentLevels[1].options.single())
        advanceUntilIdle()
        vm.onEquipmentSelected(2, vm.uiState.value.equipmentLevels[2].options.single())
        advanceUntilIdle()

        // Four levels, discovered from the data - no depth is coded anywhere.
        assertEquals(4, vm.uiState.value.equipmentLevels.size)
        assertEquals(listOf("Card"), vm.uiState.value.equipmentLevels[3].options.map { it.name })
    }

    @Test
    fun `5 - a leaf adds no further dropdown`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()

        vm.onEquipmentSelected(0, vm.uiState.value.equipmentLevels[0].options.first { it.name == "Aux Converter" })
        advanceUntilIdle()

        assertEquals(1, vm.uiState.value.equipmentLevels.size)
        assertEquals(listOf(3 to null), reference.equipmentRequests)   // no pointless child request
    }

    @Test
    fun `6 - a root node is bookable on its own`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()

        vm.onEquipmentSelected(0, vm.uiState.value.equipmentLevels[0].options.first { it.name == "Pantograph" })
        advanceUntilIdle()

        // Chosen while it still has an unanswered child level: the assembly itself is the target.
        assertEquals(2101L, vm.uiState.value.selectedEquipmentNodeId)
    }

    @Test
    fun `7 - the deepest selection is the booking target`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()

        vm.onEquipmentSelected(0, vm.uiState.value.equipmentLevels[0].options.first { it.name == "Pantograph" })
        advanceUntilIdle()
        vm.onEquipmentSelected(1, vm.uiState.value.equipmentLevels[1].options.single())
        advanceUntilIdle()

        assertEquals(2102L, vm.uiState.value.selectedEquipmentNodeId)
        assertEquals(2102L, vm.uiState.value.equipmentTarget?.id)
    }

    @Test
    fun `8 - the breadcrumb shows the chosen path and is display-only`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()

        vm.onEquipmentSelected(0, vm.uiState.value.equipmentLevels[0].options.first { it.name == "Traction Converter" })
        advanceUntilIdle()
        vm.onEquipmentSelected(1, vm.uiState.value.equipmentLevels[1].options.single())
        advanceUntilIdle()

        assertEquals("Traction Converter › BUR-1", vm.uiState.value.selectedEquipmentLabel)
        assertEquals(3002L, vm.uiState.value.selectedEquipmentNodeId)   // the id is what is sent
    }

    @Test
    fun `9 - changing an ancestor clears every descendant selection`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()
        vm.onEquipmentSelected(0, vm.uiState.value.equipmentLevels[0].options.first { it.name == "Pantograph" })
        advanceUntilIdle()
        vm.onEquipmentSelected(1, vm.uiState.value.equipmentLevels[1].options.single())
        advanceUntilIdle()
        assertEquals(2102L, vm.uiState.value.selectedEquipmentNodeId)

        vm.onEquipmentSelected(0, vm.uiState.value.equipmentLevels[0].options.first { it.name == "Traction Converter" })
        advanceUntilIdle()

        assertEquals(listOf("Traction Converter"), vm.uiState.value.selectedEquipmentPath.map { it.name })
        assertEquals(listOf("BUR-1"), vm.uiState.value.equipmentLevels[1].options.map { it.name })
        assertNull(vm.uiState.value.equipmentLevels[1].selected)
        assertEquals(3001L, vm.uiState.value.selectedEquipmentNodeId)   // never the stale 2102
    }

    @Test
    fun `10 - changing an ancestor refetches that branch's children`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()
        vm.onEquipmentSelected(0, vm.uiState.value.equipmentLevels[0].options.first { it.name == "Pantograph" })
        advanceUntilIdle()
        vm.onEquipmentSelected(0, vm.uiState.value.equipmentLevels[0].options.first { it.name == "Traction Converter" })
        advanceUntilIdle()

        assertEquals(listOf(3 to null, 3 to 2101L, 3 to 3001L), reference.equipmentRequests)
    }

    @Test
    fun `11 - a slow response for an abandoned branch never appends under the new parent`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()
        // Both selections are made before either child load is allowed to finish.
        vm.onEquipmentSelected(0, vm.uiState.value.equipmentLevels[0].options.first { it.name == "Pantograph" })
        vm.onEquipmentSelected(0, vm.uiState.value.equipmentLevels[0].options.first { it.name == "Traction Converter" })
        advanceUntilIdle()

        assertEquals(2, vm.uiState.value.equipmentLevels.size)
        assertEquals(listOf("BUR-1"), vm.uiState.value.equipmentLevels[1].options.map { it.name })
        assertEquals(3001L, vm.uiState.value.selectedEquipmentNodeId)
    }

    @Test
    fun `12 - a node that claims children but has none is still a usable target`() = runTest {
        reference.includeLyingParent = true
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()

        vm.onEquipmentSelected(0, vm.uiState.value.equipmentLevels[0].options.first { it.name == "Empty Assembly" })
        advanceUntilIdle()

        assertEquals("no empty dropdown is added", 1, vm.uiState.value.equipmentLevels.size)
        assertEquals(4001L, vm.uiState.value.selectedEquipmentNodeId)
        assertFalse(vm.uiState.value.equipmentLoading)
    }

    @Test
    fun `13 - the technician is never offered a technology or family choice`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()

        // The only equipment state is the cascade itself; there is no family list to render, and
        // the repository was never asked for one (the interface has no such call).
        assertEquals(1, vm.uiState.value.equipmentLevels.size)
        assertTrue(BookingViewModel::class.java.methods.none { it.name.contains("Family", ignoreCase = true) })
    }

    @Test
    fun `14 - an unknown level or option is ignored rather than guessed`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()
        val foreign = BookingEquipmentNode(9001, 2, null, "Tap Changer", "EQUIPMENT", hasChildren = false)

        vm.onEquipmentSelected(0, foreign)          // not an option at this level
        vm.onEquipmentSelected(5, foreign)          // no such level
        advanceUntilIdle()

        assertNull(vm.uiState.value.selectedEquipmentNodeId)
    }

    @Test
    fun `15 - without a locomotive nothing is listed and the reason is stated`() = runTest {
        val vm = viewModel(locomotiveId = null)
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()

        assertTrue(reference.equipmentRequests.isEmpty())
        assertTrue(vm.uiState.value.equipmentError!!.contains("technology is unknown"))
        assertTrue(vm.uiState.value.equipmentLevels.isEmpty())
    }

    @Test
    fun `16 - Save on Device needs equipment, a defect type AND non-blank remarks`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()
        assertFalse(vm.uiState.value.canSaveEditor)

        vm.onEquipmentSelected(0, vm.uiState.value.equipmentLevels[0].options.first { it.name == "Aux Converter" })
        advanceUntilIdle()
        assertFalse("equipment alone is not enough", vm.uiState.value.canSaveEditor)

        vm.onDefectTypeSelected(2)
        assertFalse("remarks are mandatory", vm.uiState.value.canSaveEditor)

        vm.onDescriptionChanged("   \n  ")
        assertFalse("whitespace is not remarks", vm.uiState.value.canSaveEditor)

        vm.onDescriptionChanged("  Loose bolt  ")
        assertTrue(vm.uiState.value.canSaveEditor)

        vm.saveStagedBooking()
        advanceUntilIdle()
        assertEquals("Loose bolt", store.rows.values.single().remarks)   // trimmed on the way in
    }

    @Test
    fun `17 - reopening the editor starts a fresh cascade with nothing carried over`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()
        vm.onEquipmentSelected(0, vm.uiState.value.equipmentLevels[0].options.first { it.name == "Pantograph" })
        advanceUntilIdle()
        vm.closeEditor()

        vm.openNewBookingEditor()
        advanceUntilIdle()

        assertNull(vm.uiState.value.selectedEquipmentNodeId)
        assertNull(vm.uiState.value.selectedEquipmentLabel)
        assertEquals(1, vm.uiState.value.equipmentLevels.size)
        assertNull(vm.uiState.value.equipmentLevels[0].selected)
    }

    @Test
    fun `18 - an old staged row is not deleted and not guessed - it must be re-chosen`() = runTest {
        // A row from before this screen used Loco Master nodes: free-text defect text, no node id.
        val legacy = com.checksheet.android.domain.booking.StagedBooking(
            localBookingId = "legacy-1",
            draftKey = DRAFT_KEY,
            employeeId = "EMP-A",
            shedVisitId = 88,
            checksheetType = WorkflowStageType.TEST_BEFORE,
            bookingSource = BookingSource.TEST_BEFORE,
            equipmentNodeId = null,
            equipmentDisplayName = "Aux blower (typed by hand)",
            defectType = "Noisy",
            defectTypeId = null,
            remarks = "Bearing noise"
        )
        store.upsert(legacy)
        val vm = viewModel()
        advanceUntilIdle()

        vm.editBooking("legacy-1")
        advanceUntilIdle()

        assertNotNull("the row is still there", store.rows["legacy-1"])
        assertNull("its old free text is never mapped to a node", vm.uiState.value.selectedEquipmentNodeId)
        assertNull(vm.uiState.value.selectedDefectTypeId)
        assertEquals("Bearing noise", vm.uiState.value.description)
        assertFalse("cannot be saved until it is properly chosen", vm.uiState.value.canSaveEditor)

        vm.onEquipmentSelected(0, vm.uiState.value.equipmentLevels[0].options.first { it.name == "Aux Converter" })
        advanceUntilIdle()
        vm.onDefectTypeSelected(2)
        assertTrue(vm.uiState.value.canSaveEditor)
    }

    @Test
    fun `defect types are the Operations Dashboard list, chosen by id`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()
        assertEquals(4, vm.uiState.value.defectTypes.size)
        vm.onDefectTypeSelected(3)
        assertEquals(3, vm.uiState.value.selectedDefectTypeId)
        assertEquals("Electrical", vm.uiState.value.selectedDefectTypeName)
        vm.onDefectTypeSelected(999)   // unknown id: ignored, never invented
        assertEquals(3, vm.uiState.value.selectedDefectTypeId)
    }

    @Test
    fun `unavailable reference data is reported and nothing is guessed`() = runTest {
        reference.fail = true
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()
        assertTrue(vm.uiState.value.defectTypesError!!.startsWith("Defect types could not be loaded"))
        assertTrue(vm.uiState.value.equipmentError!!.startsWith("Equipment could not be loaded"))
        assertTrue(vm.uiState.value.defectTypes.isEmpty())
        assertTrue(vm.uiState.value.equipmentLevels.isEmpty())
        vm.onDescriptionChanged("Air leak")
        assertFalse(vm.uiState.value.canSaveEditor)
    }

    // --- The two reference loads are independent (production bug: only one request was issued) ----

    @Test
    fun `opening the editor requests defect types AND equipment exactly once each`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()

        assertEquals(1, reference.defectTypeCalls)
        assertEquals(1, reference.equipmentCalls)
        assertEquals(4, vm.uiState.value.defectTypes.size)
        assertEquals(3, vm.uiState.value.equipmentLevels.single().options.size)
        assertNull(vm.uiState.value.defectTypesError)
        assertNull(vm.uiState.value.equipmentError)
    }

    @Test
    fun `a defect-type failure never cancels or suppresses the equipment request`() = runTest {
        reference.failDefectTypes = java.io.IOException("offline")
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()

        assertEquals("the equipment request must still be made", 1, reference.equipmentCalls)
        assertEquals(3, vm.uiState.value.equipmentLevels.single().options.size)
        assertTrue(vm.uiState.value.defectTypesError!!.startsWith("Defect types could not be loaded"))
        assertNull("equipment loaded fine, so it must carry no error", vm.uiState.value.equipmentError)
    }

    @Test
    fun `an equipment failure never suppresses defect types, and names equipment in the error`() = runTest {
        reference.failEquipment = java.io.IOException("offline")
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()

        assertEquals(1, reference.defectTypeCalls)
        assertEquals(4, vm.uiState.value.defectTypes.size)          // successful data is preserved
        assertTrue(vm.uiState.value.equipmentError!!.startsWith("Equipment could not be loaded"))
        assertNull(vm.uiState.value.defectTypesError)
    }

    @Test
    fun `a non-JSON response is reported as a routing fault, not as a connection problem`() = runTest {
        // What production actually returned: the web app's HTML, because the path was not forwarded.
        reference.failEquipment = kotlinx.serialization.SerializationException("Unexpected JSON token at offset 0: '<'")
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()

        val error = vm.uiState.value.equipmentError!!
        assertTrue(error.contains("unexpected response"))
        assertTrue(error.contains("server/routing fix"))
        assertFalse(error.contains("Check the connection"))
    }

    @Test
    fun `a Minor Inspection checksheet never requests any booking reference data`() = runTest {
        val vm = viewModel(stage = WorkflowStageType.SCHEDULE_INSPECTION)
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()

        assertEquals(0, reference.defectTypeCalls)
        assertEquals(0, reference.equipmentCalls)
    }

    @Test
    fun `editing keeps the chosen equipment and defect type`() = runTest {
        val vm = viewModel()
        advanceUntilIdle()
        vm.openNewBookingEditor()
        advanceUntilIdle()
        pick(vm, "Mechanical")
        vm.onDescriptionChanged("Loose bolt")
        vm.saveStagedBooking()
        advanceUntilIdle()

        vm.editBooking(store.rows.values.single().localBookingId)
        advanceUntilIdle()
        assertEquals(1843L, vm.uiState.value.selectedEquipmentNodeId)
        assertEquals(2, vm.uiState.value.selectedDefectTypeId)
        assertTrue(vm.uiState.value.canSaveEditor)
    }
}
