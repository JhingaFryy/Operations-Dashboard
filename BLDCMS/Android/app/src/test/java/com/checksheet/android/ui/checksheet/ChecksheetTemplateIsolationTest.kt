package com.checksheet.android.ui.checksheet

import androidx.lifecycle.SavedStateHandle
import com.checksheet.android.data.model.ChecksheetTemplate
import com.checksheet.android.data.model.TemplateField
import com.checksheet.android.domain.checksheet.restrictedToOwnFields
import com.checksheet.android.domain.draft.ChecksheetDraftContext
import com.checksheet.android.domain.draft.LocalChecksheetDraft
import com.checksheet.android.domain.repository.ChecksheetRepository
import com.checksheet.android.domain.repository.ChecksheetTemplateRepository
import com.checksheet.android.domain.workflow.ScheduleFamily
import kotlinx.coroutines.CompletableDeferred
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
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/**
 * Production defect, Major TOH (loco 39066, visit 15): opening a Major equipment checksheet showed
 * ANOTHER checksheet on page 1 (e.g. M1-HR's Minor Inspection "FB PANEL/CUBICLE" template 296 in
 * front of HR Pantograph template 131) and the real one on page 2. Cause: the template endpoint,
 * asked with section_id, prepended any equipment-less template of that section as a "common page".
 *
 * The fake server here reproduces that response shape exactly - neighbour fields on page 1, the
 * requested template's own fields shifted to page 2 - so every test proves the screen never shows,
 * validates or saves a field of any other template, even against an old server.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class ChecksheetTemplateIsolationTest {

    private val dispatcher = StandardTestDispatcher()
    private lateinit var server: LegacyComposingTemplateServer
    private lateinit var drafts: FakeChecksheetDraftStore

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
        server = LegacyComposingTemplateServer()
        drafts = FakeChecksheetDraftStore()
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private fun viewModel(
        templateId: Int,
        sectionId: Int = M1,
        equipmentId: Int? = null,
        maintenanceType: String? = null,
        variant: String = "TOH",
        visit: Int = VISIT,
        repository: ChecksheetTemplateRepository = server,
    ) = ChecksheetViewModel(
        repository,
        org.mockito.Mockito.mock(ChecksheetRepository::class.java),
        drafts,
        FakeStagedBookingStore(),
        FakeBookingDispatchClient(),
        FixedEmployeeProvider(EMPLOYEE),
        org.mockito.Mockito.mock(com.checksheet.android.util.PdfLauncher::class.java),
        SavedStateHandle(
            mapOf(
                "templateId" to "$templateId",
                "locomotiveId" to "7",
                "sectionId" to "$sectionId",
                "workType" to variant,
                "equipmentId" to equipmentId?.toString(),
                "maintenanceType" to maintenanceType,
                "shedVisitId" to "$visit",
                "scheduleFamily" to ScheduleFamily.MAJOR,
                "scheduleVariant" to variant,
            ).filterValues { it != null }
        )
    )

    private fun ChecksheetUiState.renderedFieldIds(): List<Int> = template!!.fields.map { it.id }

    private fun assertOnlyOwnFields(state: ChecksheetUiState, templateId: Int) {
        assertNotNull(state.template)
        val template = state.template!!
        assertEquals(templateId, template.id)
        assertTrue("foreign field rendered", template.fields.all { it.templateId == templateId })
        assertTrue(state.formState.values.keys.all { id -> template.fields.any { it.id == id } })
        assertTrue(state.formState.errors.keys.all { id -> template.fields.any { it.id == id } })
    }

    // 1 + 4: Pattern A (section + equipment)
    @Test
    fun `pattern A TOH checksheet shows only its own fields and starts on its own page 1`() = runTest(dispatcher) {
        val vm = viewModel(HR_PANTOGRAPH, equipmentId = 1)
        advanceUntilIdle()
        val state = vm.uiState.value

        assertOnlyOwnFields(state, HR_PANTOGRAPH)
        assertEquals(listOf(13100, 13101, 13102), state.renderedFieldIds())
        // 10: pager (1-indexed here) opens on the checksheet's OWN first page.
        assertEquals(1, state.currentPage)
        assertEquals(2, state.totalPages)
        assertEquals(listOf(13100, 13101), checksheetPageSections(state.template!!.fields, 1).checkpoints.map { it.id })
        assertEquals(listOf(13102), checksheetPageSections(state.template!!.fields, 2).checkpoints.map { it.id })
        // Composition is never even requested.
        assertEquals(listOf(Request(HR_PANTOGRAPH, null, "TOH")), server.requests)
    }

    // 2 + 7: back, then another equipment of the same section
    @Test
    fun `opening template B after A shows no A fields and no neighbour fields`() = runTest(dispatcher) {
        val a = viewModel(HR_PANTOGRAPH, equipmentId = 1)
        advanceUntilIdle()
        val b = viewModel(EM_CONTACTOR, equipmentId = 2)
        advanceUntilIdle()

        assertOnlyOwnFields(b.uiState.value, EM_CONTACTOR)
        assertEquals(listOf(13300), b.uiState.value.renderedFieldIds())
        assertEquals(1, b.uiState.value.totalPages)
        assertOnlyOwnFields(a.uiState.value, HR_PANTOGRAPH)
    }

    // 3: a late response for a superseded load cannot overwrite the current one
    @Test
    fun `a late response from a superseded load never overwrites the current template`() = runTest(dispatcher) {
        val gated = GatedServer(server)
        val vm = viewModel(HR_PANTOGRAPH, equipmentId = 1, repository = gated)
        advanceUntilIdle()                 // load #1 is suspended
        vm.retry()
        advanceUntilIdle()                 // load #2 is suspended, #1 cancelled
        gated.release(1, server.composed(HR_PANTOGRAPH))
        advanceUntilIdle()
        // The earlier call answers LATE, and with a different template's body.
        gated.release(0, server.composed(EM_CONTACTOR))
        advanceUntilIdle()

        assertOnlyOwnFields(vm.uiState.value, HR_PANTOGRAPH)
        assertEquals(listOf(13100, 13101, 13102), vm.uiState.value.renderedFieldIds())
    }

    @Test
    fun `a response for a different template is a load error, never rendered`() = runTest(dispatcher) {
        val wrong = object : ChecksheetTemplateRepository by server {
            override suspend fun getTemplateForSchedule(templateId: Int, sectionId: Int?, scheduleVariant: String?) =
                server.composed(EM_CONTACTOR)
        }
        val vm = viewModel(HR_PANTOGRAPH, equipmentId = 1, repository = wrong)
        advanceUntilIdle()

        assertNull(vm.uiState.value.template)
        assertEquals("Unable to load checksheet template", vm.uiState.value.errorMessage)
    }

    // 5: Pattern B (direct, equipment-less template)
    @Test
    fun `pattern B direct TOH checksheet is exactly its own template`() = runTest(dispatcher) {
        val vm = viewModel(M6_DIRECT, sectionId = M6)
        advanceUntilIdle()

        assertOnlyOwnFields(vm.uiState.value, M6_DIRECT)
        assertEquals(listOf(4200, 4201, 4202), vm.uiState.value.renderedFieldIds())
        assertEquals(1, vm.uiState.value.totalPages)
    }

    // 6 + 8: Pattern C (same equipment, two maintenance types)
    @Test
    fun `pattern C maintenance types of one equipment never leak into each other`() = runTest(dispatcher) {
        val gc = viewModel(TM_GC, equipmentId = 3, maintenanceType = "GC")
        val overhaul = viewModel(TM_OVERHAUL, equipmentId = 3, maintenanceType = "OVERHAUL")
        advanceUntilIdle()

        assertOnlyOwnFields(gc.uiState.value, TM_GC)
        assertOnlyOwnFields(overhaul.uiState.value, TM_OVERHAUL)
        assertEquals(listOf(7000), gc.uiState.value.renderedFieldIds())
        assertEquals(listOf(7100, 7101), overhaul.uiState.value.renderedFieldIds())
    }

    // 9: a draft of another template / equipment / maintenance type / visit is never restored
    @Test
    fun `a draft for A is never restored into B, while A's own draft still resumes`() = runTest(dispatcher) {
        drafts.save(draft(HR_PANTOGRAPH, equipmentId = 1, values = mapOf(13100 to "A-value")))
        drafts.save(draft(TM_GC, equipmentId = 3, maintenanceType = "GC", values = mapOf(7000 to "GC-value")))
        drafts.save(draft(EM_CONTACTOR, equipmentId = 2, visit = VISIT - 1, values = mapOf(13300 to "old-visit")))

        val b = viewModel(EM_CONTACTOR, equipmentId = 2)
        val overhaul = viewModel(TM_OVERHAUL, equipmentId = 3, maintenanceType = "OVERHAUL")
        val a = viewModel(HR_PANTOGRAPH, equipmentId = 1)
        advanceUntilIdle()

        assertFalse(b.uiState.value.hasLocalDraft)
        assertEquals("", b.uiState.value.formState.values[13300].orEmpty())
        assertFalse(b.uiState.value.formState.values.containsKey(13100))
        assertFalse(overhaul.uiState.value.hasLocalDraft)
        assertFalse(overhaul.uiState.value.formState.values.containsKey(7000))
        // Same checksheet: resume still works.
        assertTrue(a.uiState.value.hasLocalDraft)
        assertEquals("A-value", a.uiState.value.formState.values[13100])
    }

    // 11: nothing outside the template can be validated or saved either
    @Test
    fun `every field id in form state belongs to the current template`() = runTest(dispatcher) {
        val vm = viewModel(HR_PANTOGRAPH, equipmentId = 1)
        advanceUntilIdle()
        vm.onFieldValueChanged(29600, "neighbour")   // a field of the prepended template
        vm.onFieldValueChanged(13100, "own")
        advanceUntilIdle()

        assertOnlyOwnFields(vm.uiState.value, HR_PANTOGRAPH)
        val saved = drafts.rows.values.single()
        assertEquals(HR_PANTOGRAPH, saved.context.templateId)
        assertEquals(mapOf(13100 to "own"), saved.values.filterValues { it.isNotEmpty() })
        assertFalse(saved.values.containsKey(29600))
    }

    // 12: IOH and TOH share applicability - never merged templates
    @Test
    fun `IOH and TOH open the same single template with identical fields`() = runTest(dispatcher) {
        val toh = viewModel(HR_PANTOGRAPH, equipmentId = 1, variant = "TOH")
        val ioh = viewModel(HR_PANTOGRAPH, equipmentId = 1, variant = "IOH", visit = VISIT + 1)
        advanceUntilIdle()

        assertEquals(toh.uiState.value.template, ioh.uiState.value.template)
        assertOnlyOwnFields(ioh.uiState.value, HR_PANTOGRAPH)
        assertEquals(
            listOf(Request(HR_PANTOGRAPH, null, "TOH"), Request(HR_PANTOGRAPH, null, "IOH")),
            server.requests
        )
    }

    // --- restrictedToOwnFields ------------------------------------------------------------------

    @Test
    fun `restriction drops foreign fields and orphaned children and compacts pages`() {
        val template = template(
            50,
            field(900, 99, page = 1),                     // foreign
            field(901, 99, page = 1, parent = 900),       // foreign child
            field(5000, 50, page = 2),
            field(5001, 50, page = 2, parent = 5000),
            field(5002, 50, page = 2, parent = 900),      // own field hanging off a foreign parent
            field(5003, 50, page = 4),
        )
        val restricted = template.restrictedToOwnFields(50)!!

        assertEquals(listOf(5000, 5001, 5003), restricted.fields.map { it.id })
        assertEquals(listOf(1, 1, 2), restricted.fields.map { it.pageNumber })
        assertNull(template.restrictedToOwnFields(51))
    }

    @Test
    fun `restriction leaves a clean template untouched`() {
        val clean = template(50, field(5000, 50, page = 1), field(5001, 50, page = 2))
        assertSame(clean, clean.restrictedToOwnFields(50))
    }

    // --- fixtures -------------------------------------------------------------------------------

    private fun draft(
        templateId: Int,
        equipmentId: Int?,
        maintenanceType: String? = null,
        visit: Int = VISIT,
        values: Map<Int, String>,
    ) = LocalChecksheetDraft(
        context = ChecksheetDraftContext(
            employeeId = EMPLOYEE, templateId = templateId, locomotiveId = 7, sectionId = M1,
            equipmentId = equipmentId, workType = "TOH", tractionMotorNumber = null,
            maintenanceType = maintenanceType, shedVisitId = visit, scheduleFamily = ScheduleFamily.MAJOR,
            scheduleVariant = "TOH", workflowStageType = null,
        ),
        values = values,
        templateName = "Template $templateId",
        checksheetId = null,
        updatedAtMillis = 0L,
    )

    data class Request(val templateId: Int, val sectionId: Int?, val variant: String?)

    /** Answers like the production server BEFORE the fix whenever section_id is sent. */
    class LegacyComposingTemplateServer : ChecksheetTemplateRepository {
        val requests = mutableListOf<Request>()

        private val own = mapOf(
            HR_PANTOGRAPH to listOf(field(13100, HR_PANTOGRAPH, 1), field(13101, HR_PANTOGRAPH, 1), field(13102, HR_PANTOGRAPH, 2)),
            EM_CONTACTOR to listOf(field(13300, EM_CONTACTOR, 1)),
            TM_GC to listOf(field(7000, TM_GC, 1)),
            TM_OVERHAUL to listOf(field(7100, TM_OVERHAUL, 1), field(7101, TM_OVERHAUL, 1)),
            M6_DIRECT to listOf(field(4200, M6_DIRECT, 1), field(4201, M6_DIRECT, 1), field(4202, M6_DIRECT, 1)),
        )
        // The Minor Inspection template the old server picked as M1-HR's "common page".
        private val neighbour = listOf(field(29600, 296, 1), field(29601, 296, 1))

        fun composed(templateId: Int): ChecksheetTemplate {
            val fields = if (templateId == M6_DIRECT) {
                own.getValue(templateId)
            } else {
                neighbour + own.getValue(templateId).map { it.copy(pageNumber = it.pageNumber + 1) }
            }
            return template(templateId, *fields.toTypedArray())
        }

        override suspend fun getTemplateForSchedule(templateId: Int, sectionId: Int?, scheduleVariant: String?): ChecksheetTemplate {
            requests += Request(templateId, sectionId, scheduleVariant)
            // Even when the client sends no section_id, still answer with the polluted body: the
            // client's own guard must hold regardless of which server version it talks to.
            return composed(templateId)
        }

        override suspend fun getTemplate(templateId: Int, sectionId: Int?) = composed(templateId)
        override suspend fun getTemplates(): List<ChecksheetTemplate> = emptyList()
    }

    /** Each call suspends until the test releases it - lets a stale call answer after a newer one. */
    class GatedServer(private val delegate: ChecksheetTemplateRepository) : ChecksheetTemplateRepository by delegate {
        private val gates = mutableListOf<CompletableDeferred<ChecksheetTemplate>>()

        override suspend fun getTemplateForSchedule(templateId: Int, sectionId: Int?, scheduleVariant: String?): ChecksheetTemplate {
            val gate = CompletableDeferred<ChecksheetTemplate>()
            gates += gate
            return gate.await()
        }

        fun release(call: Int, body: ChecksheetTemplate) {
            gates[call].complete(body)
        }
    }

    companion object {
        const val EMPLOYEE = "E-ISO"
        const val VISIT = 15
        const val M1 = 9
        const val M6 = 11
        const val HR_PANTOGRAPH = 131
        const val EM_CONTACTOR = 133
        const val TM_GC = 70
        const val TM_OVERHAUL = 71
        const val M6_DIRECT = 42

        fun field(id: Int, templateId: Int, page: Int, parent: Int? = null) = TemplateField(
            id = id, templateId = templateId, fieldKey = "k$id", fieldLabel = "Field $id", fieldType = "text",
            displayOrder = id, required = false, isActive = true, parentFieldId = parent, pageNumber = page,
        )

        fun template(id: Int, vararg fields: TemplateField) = ChecksheetTemplate(
            id = id, templateCode = "T$id", version = 1, equipmentId = null, sectionId = null,
            technology = "3_PHASE", templateName = "Template $id", isActive = true, fields = fields.toList(),
        )
    }
}
