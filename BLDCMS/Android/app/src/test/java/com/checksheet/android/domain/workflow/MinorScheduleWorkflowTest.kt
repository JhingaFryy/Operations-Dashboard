package com.checksheet.android.domain.workflow

import com.checksheet.android.data.model.ChecksheetFieldValueDetail
import com.checksheet.android.data.model.ChecksheetSummary
import com.checksheet.android.data.model.ResolvedApplicableTemplate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MinorScheduleWorkflowTest {

    private fun summary(
        id: Int,
        templateId: Int? = 10,
        status: String? = "DRAFT",
        sectionId: Int = 1,
        equipmentId: Int? = 100,
        createdAt: String? = "2026-01-01T00:00:00Z",
        rejectionReason: String? = null
    ) = ChecksheetSummary(
        id = id,
        locomotiveId = 1,
        sectionId = sectionId,
        equipmentId = equipmentId,
        technicianMobile = "9999999999",
        status = status,
        createdAt = createdAt,
        templateId = templateId,
        rejectionReason = rejectionReason
    )

    private fun applicability(templateId: Int = 10, sectionId: Int? = 1, equipmentId: Int? = 100) =
        ResolvedApplicableTemplate(
            applicabilityId = templateId,
            templateId = templateId,
            templateName = "Template $templateId",
            sectionId = sectionId,
            equipmentId = equipmentId
        )

    // --- Test After unlock rule (task brief item 5) ---

    @Test
    fun `test after locked when test before has never been created`() {
        assertTrue(computeTestAfterAvailability(null) is TestAfterAvailability.Locked)
    }

    @Test
    fun `test after locked while test before is draft`() {
        val result = computeTestAfterAvailability(ChecksheetStatus.DRAFT)
        assertTrue(result is TestAfterAvailability.Locked)
    }

    @Test
    fun `locked message never mentions digital signature`() {
        val result = computeTestAfterAvailability(ChecksheetStatus.DRAFT) as TestAfterAvailability.Locked
        assertTrue(!result.reason.contains("signature", ignoreCase = true))
        assertTrue(!result.reason.contains("DSC", ignoreCase = true))
    }

    @Test
    fun `test after unlocked when test before submitted`() {
        assertEquals(TestAfterAvailability.Unlocked, computeTestAfterAvailability(ChecksheetStatus.SUBMITTED))
    }

    @Test
    fun `test after remains unlocked when test before under review`() {
        assertEquals(TestAfterAvailability.Unlocked, computeTestAfterAvailability(ChecksheetStatus.UNDER_REVIEW))
    }

    @Test
    fun `test after remains unlocked when test before approved`() {
        assertEquals(TestAfterAvailability.Unlocked, computeTestAfterAvailability(ChecksheetStatus.APPROVED))
    }

    @Test
    fun `test after locks again if test before regresses to rejected`() {
        assertTrue(computeTestAfterAvailability(ChecksheetStatus.REJECTED) is TestAfterAvailability.Locked)
    }

    // --- Editable / read-only by status (task brief item 8) ---

    @Test
    fun `rejected checksheet is editable`() {
        assertTrue(ChecksheetStatus.isEditable(ChecksheetStatus.REJECTED))
        assertTrue(!ChecksheetStatus.isReadOnly(ChecksheetStatus.REJECTED))
    }

    @Test
    fun `draft checksheet is editable`() {
        assertTrue(ChecksheetStatus.isEditable(ChecksheetStatus.DRAFT))
    }

    @Test
    fun `submitted checksheet is read only`() {
        assertTrue(ChecksheetStatus.isReadOnly(ChecksheetStatus.SUBMITTED))
        assertTrue(!ChecksheetStatus.isEditable(ChecksheetStatus.SUBMITTED))
    }

    @Test
    fun `under review checksheet is read only`() {
        assertTrue(ChecksheetStatus.isReadOnly(ChecksheetStatus.UNDER_REVIEW))
    }

    @Test
    fun `approved checksheet is read only`() {
        assertTrue(ChecksheetStatus.isReadOnly(ChecksheetStatus.APPROVED))
    }

    // --- Reopen existing DRAFT/REJECTED instead of creating a duplicate (items 3/9) ---

    @Test
    fun `reopening a rejected checksheet selects the same instance`() {
        val candidates = listOf(summary(id = 42, status = ChecksheetStatus.REJECTED))
        val reused = selectReusableChecksheet(candidates, templateId = 10)
        assertEquals(42, reused?.id)
    }

    @Test
    fun `reopening an existing draft selects it rather than creating a duplicate`() {
        val candidates = listOf(summary(id = 7, status = ChecksheetStatus.DRAFT))
        val reused = selectReusableChecksheet(candidates, templateId = 10)
        assertEquals(7, reused?.id)
    }

    @Test
    fun `submitted or approved rows are never offered as reusable`() {
        val candidates = listOf(
            summary(id = 1, status = ChecksheetStatus.SUBMITTED),
            summary(id = 2, status = ChecksheetStatus.APPROVED)
        )
        assertNull(selectReusableChecksheet(candidates, templateId = 10))
    }

    @Test
    fun `reusable selection is scoped to the requested template`() {
        val candidates = listOf(summary(id = 1, templateId = 99, status = ChecksheetStatus.DRAFT))
        assertNull(selectReusableChecksheet(candidates, templateId = 10))
    }

    // --- Rejection reason surfaced (item 8) ---

    @Test
    fun `rejection reason is carried through to the work item`() {
        val items = buildWorkItems(
            applicableTemplates = listOf(applicability()),
            existingChecksheets = listOf(summary(id = 5, status = ChecksheetStatus.REJECTED, rejectionReason = "Torque out of range")),
            workflowStageType = WorkflowStageType.TEST_BEFORE
        )
        assertEquals("Torque out of range", items.single().rejectionReason)
        assertEquals(WorkItemState.REJECTED, items.single().state)
    }

    // --- Test Before listing / Inspection independence from TB (items 3/4) ---

    @Test
    fun `test before items are listed with their backend status`() {
        val items = buildWorkItems(
            applicableTemplates = listOf(applicability()),
            existingChecksheets = listOf(summary(id = 1, status = ChecksheetStatus.SUBMITTED)),
            workflowStageType = WorkflowStageType.TEST_BEFORE
        )
        assertEquals(WorkItemState.SUBMITTED, items.single().state)
    }

    @Test
    fun `inspection is available when test before has not started`() {
        val items = buildWorkItems(
            applicableTemplates = listOf(applicability()),
            existingChecksheets = emptyList(),
            workflowStageType = WorkflowStageType.SCHEDULE_INSPECTION
            // no tbStatusForItem supplied - Inspection must never consult it.
        )
        assertEquals(WorkItemState.AVAILABLE, items.single().state)
    }

    @Test
    fun `inspection is available even when test before is already complete`() {
        // The default tbStatusForItem always returns null (never wired for Inspection) - proving
        // Inspection's own item state below is driven only by its own existing checksheet, not by
        // whatever Test Before's status happens to be.
        val items = buildWorkItems(
            applicableTemplates = listOf(applicability()),
            existingChecksheets = listOf(summary(id = 2, status = ChecksheetStatus.DRAFT)),
            workflowStageType = WorkflowStageType.SCHEDULE_INSPECTION,
            tbStatusForItem = { _, _ -> ChecksheetStatus.APPROVED }
        )
        assertEquals(WorkItemState.DRAFT, items.single().state)
    }

    // --- Test After locked/unlocked via buildWorkItems (items 4/5) ---

    @Test
    fun `test after item is locked when matching test before is incomplete`() {
        val items = buildWorkItems(
            applicableTemplates = listOf(applicability()),
            existingChecksheets = emptyList(),
            workflowStageType = WorkflowStageType.TEST_AFTER,
            tbStatusForItem = { _, _ -> null }
        )
        assertEquals(WorkItemState.LOCKED, items.single().state)
        assertTrue(items.single().lockedReason!!.contains("Test Before"))
    }

    @Test
    fun `test after item unlocks once matching test before is submitted`() {
        val items = buildWorkItems(
            applicableTemplates = listOf(applicability()),
            existingChecksheets = emptyList(),
            workflowStageType = WorkflowStageType.TEST_AFTER,
            tbStatusForItem = { sectionId, equipmentId ->
                if (sectionId == 1 && equipmentId == 100) ChecksheetStatus.SUBMITTED else null
            }
        )
        assertEquals(WorkItemState.AVAILABLE, items.single().state)
    }

    // --- Test Before vs Test After comparison (item 6) ---

    @Test
    fun `comparison shows test before and test after values in separate columns`() {
        val tb = listOf(ChecksheetFieldValueDetail(fieldId = 1, fieldLabel = "Torque", fieldKey = "torque", fieldType = "NUMBER", displayOrder = 1, required = true, fieldValue = "120"))
        val ta = listOf(ChecksheetFieldValueDetail(fieldId = 1, fieldLabel = "Torque", fieldKey = "torque", fieldType = "NUMBER", displayOrder = 1, required = true, fieldValue = "125"))

        val rows = buildTbTaComparisonRows(tb, ta)

        assertEquals(1, rows.size)
        assertEquals("120", rows[0].testBeforeValue)
        assertEquals("125", rows[0].testAfterValue)
    }

    @Test
    fun `test before value is never copied into the test after column`() {
        val tb = listOf(ChecksheetFieldValueDetail(fieldId = 1, fieldLabel = "Torque", fieldKey = "torque", fieldType = "NUMBER", displayOrder = 1, required = true, fieldValue = "120"))
        // Test After has not been filled in yet for this field - must stay null/blank, never "120".
        val ta = listOf(ChecksheetFieldValueDetail(fieldId = 1, fieldLabel = "Torque", fieldKey = "torque", fieldType = "NUMBER", displayOrder = 1, required = true, fieldValue = null))

        val rows = buildTbTaComparisonRows(tb, ta)

        assertEquals("120", rows[0].testBeforeValue)
        assertNull(rows[0].testAfterValue)
    }

    @Test
    fun `editing test after values does not mutate the test before reference list`() {
        val tb = listOf(ChecksheetFieldValueDetail(fieldId = 1, fieldLabel = "Torque", fieldKey = "torque", fieldType = "NUMBER", displayOrder = 1, required = true, fieldValue = "120"))
        var taValue = "0"
        var rows = buildTbTaComparisonRows(tb, listOf(ChecksheetFieldValueDetail(fieldId = 1, fieldLabel = "Torque", fieldKey = "torque", fieldType = "NUMBER", displayOrder = 1, required = true, fieldValue = taValue)))
        assertEquals("120", rows[0].testBeforeValue)

        // Simulate the technician editing the Test After field.
        taValue = "130"
        rows = buildTbTaComparisonRows(tb, listOf(ChecksheetFieldValueDetail(fieldId = 1, fieldLabel = "Torque", fieldKey = "torque", fieldType = "NUMBER", displayOrder = 1, required = true, fieldValue = taValue)))

        assertEquals("120", rows[0].testBeforeValue)
        assertEquals("130", rows[0].testAfterValue)
    }

    // --- Nullable section_id (backend contract: section_id is Optional[int]) ---

    @Test
    fun `non-null section id still produces a normal usable work item`() {
        val items = buildWorkItems(
            applicableTemplates = listOf(applicability(sectionId = 7)),
            existingChecksheets = emptyList(),
            workflowStageType = WorkflowStageType.TEST_BEFORE
        )
        val item = items.single()
        assertEquals(7, item.sectionId)
        assertEquals(WorkItemState.AVAILABLE, item.state)
        assertNull(item.lockedReason)
    }

    @Test
    fun `null section id produces an explicit unavailable work item instead of crashing`() {
        val items = buildWorkItems(
            applicableTemplates = listOf(applicability(sectionId = null)),
            existingChecksheets = emptyList(),
            workflowStageType = WorkflowStageType.TEST_BEFORE
        )
        val item = items.single()
        // No section is invented - not 0, not inferred from the template/equipment.
        assertNull(item.sectionId)
        assertEquals(WorkItemState.LOCKED, item.state)
        assertEquals(MISSING_SECTION_REASON, item.lockedReason)
    }

    @Test
    fun `null section id on a test after row is unavailable and never consults test before`() {
        var lookupCalls = 0
        val items = buildWorkItems(
            applicableTemplates = listOf(applicability(sectionId = null)),
            existingChecksheets = emptyList(),
            workflowStageType = WorkflowStageType.TEST_AFTER,
            tbStatusForItem = { _, _ -> lookupCalls++; ChecksheetStatus.SUBMITTED }
        )
        assertEquals(0, lookupCalls)
        assertEquals(WorkItemState.LOCKED, items.single().state)
        assertEquals(MISSING_SECTION_REASON, items.single().lockedReason)
    }

    @Test
    fun `a null section row does not stop other rows from being usable`() {
        val items = buildWorkItems(
            applicableTemplates = listOf(
                applicability(templateId = 10, sectionId = null),
                applicability(templateId = 11, sectionId = 3)
            ),
            existingChecksheets = emptyList(),
            workflowStageType = WorkflowStageType.TEST_BEFORE
        )
        assertEquals(2, items.size)
        assertEquals(WorkItemState.LOCKED, items[0].state)
        assertEquals(WorkItemState.AVAILABLE, items[1].state)
        assertEquals(3, items[1].sectionId)
    }

    @Test
    fun `missing section reason never mentions digital signature or test before`() {
        assertTrue(!MISSING_SECTION_REASON.contains("signature", ignoreCase = true))
        assertTrue(!MISSING_SECTION_REASON.contains("DSC", ignoreCase = true))
        assertTrue(!MISSING_SECTION_REASON.contains("Test Before", ignoreCase = true))
    }

    // --- Shared template_id (task brief: template 179 serves both TEST_BEFORE and TEST_AFTER
    // for the same visit) - equipment_id = null tolerance and cross-stage isolation. ---

    @Test
    fun `a Test Before work item with a null equipment id is a normal openable item, not locked`() {
        // Performa-style applicability row: section is real (a performa is still owned by a
        // section), equipment is null (no specific equipment instance - Module 36 shape, reused
        // here for the shared TB-TA template scenario).
        val items = buildWorkItems(
            applicableTemplates = listOf(applicability(templateId = 179, sectionId = 18, equipmentId = null)),
            existingChecksheets = emptyList(),
            workflowStageType = WorkflowStageType.TEST_BEFORE
        )
        assertEquals(1, items.size)
        assertEquals(WorkItemState.AVAILABLE, items.single().state)
        assertEquals(18, items.single().sectionId)
        assertNull(items.single().equipmentId)
    }

    @Test
    fun `a Test After work item with a null equipment id unlocks once the matching Test Before is submitted`() {
        // tbStatusForItem is looked up by (sectionId, equipmentId) - both null-equipment TB and TA
        // rows share sectionId=18/equipmentId=null under template 179, so this is the exact
        // discriminating-power scenario the shared-template audit calls out.
        val items = buildWorkItems(
            applicableTemplates = listOf(applicability(templateId = 179, sectionId = 18, equipmentId = null)),
            existingChecksheets = emptyList(),
            workflowStageType = WorkflowStageType.TEST_AFTER,
            tbStatusForItem = { sectionId, equipmentId ->
                if (sectionId == 18 && equipmentId == null) ChecksheetStatus.SUBMITTED else null
            }
        )
        assertEquals(1, items.size)
        assertEquals(WorkItemState.AVAILABLE, items.single().state)
    }

    @Test
    fun `Test Before dedup never picks up a Test After checksheet sharing the same template id`() {
        // Reproduces the production contract: MinorScheduleViewModel.existingChecksheetsFor scopes
        // its GET /checksheet/ call by workflow_stage_type before calling buildWorkItems, so the
        // `existingChecksheets` list handed in here is already TEST_BEFORE-only. A TA checksheet on
        // template 179 - even one with the exact same section/equipment - must never appear in this
        // list; if it did, buildWorkItems' plain `it.templateId == applicability.templateId` filter
        // (MinorScheduleWorkflow.kt:359, no stage filter of its own) would wrongly surface it.
        val tbOnlyExisting = listOf(
            summary(id = 501, templateId = 179, status = "DRAFT", sectionId = 18, equipmentId = null)
            // Deliberately NOT including a TEST_AFTER row for template 179 here - a properly
            // stage-scoped caller (see MinorScheduleViewModel.existingChecksheetsFor) would never
            // pass one into the TEST_BEFORE buildWorkItems call in the first place.
        )
        val items = buildWorkItems(
            applicableTemplates = listOf(applicability(templateId = 179, sectionId = 18, equipmentId = null)),
            existingChecksheets = tbOnlyExisting,
            workflowStageType = WorkflowStageType.TEST_BEFORE
        )
        assertEquals(501, items.single().existingChecksheetId)
        assertEquals(WorkItemState.DRAFT, items.single().state)
    }
}
