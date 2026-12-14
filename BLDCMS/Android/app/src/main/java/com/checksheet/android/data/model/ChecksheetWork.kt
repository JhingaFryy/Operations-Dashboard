package com.checksheet.android.data.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * Mirrors the backend's response for GET /shed-visits/{shed_visit_id}/checksheet-work
 * (backend/app/schemas/checksheet_work.py:ChecksheetWorkResponse). This is the server-authoritative
 * technician work queue for one active shed visit: the backend (never Android) decides, from the
 * calling technician's own section (derived from their JWT), which checksheets they are authorized
 * and expected to fill. Android renders exactly this result - it never re-derives section
 * authorization, Test After availability, or "is this configured" from local data.
 *
 * `testBeforeItems`/`testAfterItems` are populated only for a SHIFT (performa-owning) technician;
 * `inspectionItems` only for a non-SHIFT (equipment-owning) technician - all are always present on
 * the wire (empty list), never omitted, so this DTO decodes unconditionally.
 *
 * A STAGE CARRIES ONE ITEM PER PERFORMA. A 3_PHASE visit's Test Before is the Electrical/Pneumatic
 * performa AND the Bogie & Underframe performa; each has its own template, its own checksheet and
 * its own status, and each must be opened, filled and submitted separately. The stage is complete
 * only when every required performa in it is. `testBefore`/`testAfter` remain on the wire as the
 * backend's transitional single-performa aliases (the first item of each list) for builds older
 * than this one - this build must read the LISTS, or a technician would never see the second
 * performa.
 */
@Serializable
data class ChecksheetWorkResponse(
    @SerialName("shed_visit_id") val shedVisitId: Int,
    @SerialName("loco_number") val locoNumber: String,
    @SerialName("schedule_family") val scheduleFamily: String? = null,
    @SerialName("schedule_variant") val scheduleVariant: String? = null,
    val technology: String? = null,
    @SerialName("section_id") val sectionId: Int,
    @SerialName("section_name") val sectionName: String? = null,
    @SerialName("is_shift_section") val isShiftSection: Boolean,
    val configured: Boolean = true,
    val message: String? = null,
    @SerialName("test_before_items") val testBeforeItems: List<CheckAvailability> = emptyList(),
    @SerialName("test_after_items") val testAfterItems: List<CheckAvailability> = emptyList(),
    /** Transitional server-side aliases (first item of the corresponding list). Decoded so an
     * older server that sends only these still works; never read in preference to the lists. */
    @SerialName("test_before") val testBefore: CheckAvailability? = null,
    @SerialName("test_after") val testAfter: CheckAvailability? = null,
    @SerialName("inspection_items") val inspectionItems: List<InspectionWorkItem> = emptyList(),

    // --- MAJOR (IOH/TOH) only. Null/empty for every MINOR response - byte-for-byte unchanged from
    // before Major support existed (backend/app/schemas/checksheet_work.py:ChecksheetWorkResponse's
    // own docstring). `majorStatus` is the sole, authoritative discriminator for which of Pattern
    // A/B/C applies - see [com.checksheet.android.domain.workflow.MajorStatus] for its exact
    // semantics (OK / NOT_CONFIGURED / AMBIGUOUS_CONFIGURATION / NO_CAPABILITY). Android must never
    // infer Major mode or capability from schedule text, template_id presence, equipment
    // nullability, or template names - only from this field. ---
    @SerialName("major_status") val majorStatus: String? = null,
    @SerialName("major_equipment_items") val majorEquipmentItems: List<MajorEquipmentTemplateItem> = emptyList(),
    @SerialName("major_choice_items") val majorChoiceItems: List<MajorEquipmentChoiceItem> = emptyList(),
    @SerialName("major_direct_item") val majorDirectItem: MajorDirectChecksheetItem? = null
)

/**
 * Pattern A (equipment mapped to exactly one active template): mirrors the backend's
 * MajorEquipmentTemplateItem exactly (backend/app/schemas/checksheet_work.py).
 *
 * `existingChecksheetId`/`existingStatus` are now populated by the backend, but ONLY for a row
 * belonging to THIS shed visit that is still actionable (DRAFT or REJECTED) - a requirement whose
 * checksheet is submitted for this visit is not returned as work at all, and the 80 legacy Major
 * rows (which carry no shed_visit_id) can never match. Android still never searches checksheet
 * history locally to infer prior state for these fields: the server decides, as it always did.
 */
@Serializable
data class MajorEquipmentTemplateItem(
    @SerialName("equipment_id") val equipmentId: Int,
    @SerialName("equipment_name") val equipmentName: String? = null,
    @SerialName("template_id") val templateId: Int,
    @SerialName("template_name") val templateName: String,
    @SerialName("maintenance_type") val maintenanceType: String? = null,
    @SerialName("existing_checksheet_id") val existingChecksheetId: Int? = null,
    @SerialName("existing_status") val existingStatus: String? = null
)

/**
 * One (template_id, maintenance_type) option within a [MajorEquipmentChoiceItem] - e.g. Traction
 * Motor's GC vs Overhaul templates. `maintenanceType` is nullable defensively (mirrors the
 * backend's own schema comment): every real multi-template equipment in today's data has it set on
 * both templates - since that is the only way they are disambiguated at all - but this DTO does not
 * assume that will always be true of future data.
 */
@Serializable
data class MajorMaintenanceTypeChoice(
    @SerialName("template_id") val templateId: Int,
    @SerialName("template_name") val templateName: String,
    @SerialName("maintenance_type") val maintenanceType: String? = null,
    // Shared visibility: each choice is its own requirement, so each carries its own instance for
    // this visit. Present only for a DRAFT or REJECTED row to resume - a choice whose checksheet
    // is submitted for this visit is not returned at all.
    @SerialName("existing_checksheet_id") val existingChecksheetId: Int? = null,
    @SerialName("existing_status") val existingStatus: String? = null
)

/**
 * Pattern C: one piece of equipment (e.g. Traction Motor) that resolves to MORE THAN ONE active
 * template for the locomotive's technology, disambiguated only by maintenance_type. [choices] is
 * always rendered as explicit, distinct options - never collapsed to "pick the first" - and no
 * equipment id or template id is ever hardcoded to identify this pattern; it is driven entirely by
 * this response (task brief item 6 - no M35-TM/equipment-26 special-casing).
 */
@Serializable
data class MajorEquipmentChoiceItem(
    @SerialName("equipment_id") val equipmentId: Int,
    @SerialName("equipment_name") val equipmentName: String? = null,
    val choices: List<MajorMaintenanceTypeChoice>
)

/**
 * Pattern B (e.g. M6-HR): a section with no equipment at all, whose Major checksheet resolves
 * directly by section + locomotive technology - no equipment chooser, and never a
 * synthesized/fake equipment row or an "Equipment: null" label.
 *
 * `existingChecksheetId`/`existingStatus` follow the same rule as [MajorEquipmentTemplateItem]:
 * populated only for this visit's own still-actionable row.
 */
@Serializable
data class MajorDirectChecksheetItem(
    @SerialName("template_id") val templateId: Int,
    @SerialName("template_name") val templateName: String,
    @SerialName("existing_checksheet_id") val existingChecksheetId: Int? = null,
    @SerialName("existing_status") val existingStatus: String? = null
)

/**
 * One TEST_BEFORE/TEST_AFTER performa slot for a SHIFT technician. `available`/`lockedReason` are
 * always server-derived - for TEST_AFTER specifically this folds in Test Before's status AND every
 * other section's required Minor Inspection checksheets, which a SHIFT technician's own session has
 * no visibility into. Android must render [available]/[lockedReason] verbatim and must never
 * recompute Test After availability itself (e.g. from a locally-seen Test Before status alone).
 */
@Serializable
data class CheckAvailability(
    @SerialName("workflow_stage_type") val workflowStageType: String,
    @SerialName("applicability_id") val applicabilityId: Int? = null,
    @SerialName("template_id") val templateId: Int? = null,
    @SerialName("template_name") val templateName: String? = null,
    @SerialName("existing_checksheet_id") val existingChecksheetId: Int? = null,
    @SerialName("existing_status") val existingStatus: String? = null,
    val available: Boolean = true,
    @SerialName("locked_reason") val lockedReason: String? = null
)

/**
 * One SCHEDULE_INSPECTION (Minor Inspection) checksheet, already scoped server-side to the
 * requesting technician's own section - a non-SHIFT technician never receives another section's row
 * here. Deliberately has no `equipment_name` field (contract gap - see the Android work-queue
 * mapping code for how this is rendered without inventing one).
 */
@Serializable
data class InspectionWorkItem(
    @SerialName("applicability_id") val applicabilityId: Int,
    @SerialName("template_id") val templateId: Int,
    @SerialName("template_name") val templateName: String,
    @SerialName("section_id") val sectionId: Int,
    @SerialName("equipment_id") val equipmentId: Int? = null,
    @SerialName("is_required") val isRequired: Boolean,
    @SerialName("existing_checksheet_id") val existingChecksheetId: Int? = null,
    @SerialName("existing_status") val existingStatus: String? = null,
    // Minor Inspection equipment directory (e.g. M2-HR "A" / "VCD"). Server-provided; null for any
    // template outside the directory. Never hardcoded on Android.
    @SerialName("minor_inspection_equipment_id") val minorInspectionEquipmentId: Int? = null,
    @SerialName("minor_inspection_equipment_code") val minorInspectionEquipmentCode: String? = null,
    @SerialName("minor_inspection_equipment_name") val minorInspectionEquipmentName: String? = null,
    // Server-computed label: "A - VCD" when the code is printed on the performa, otherwise the name.
    @SerialName("minor_inspection_equipment_label") val minorInspectionEquipmentLabel: String? = null,
    // Set when the equipment has alternative performas (e.g. pantograph make) - one item per performa
    // until one is opened for the visit.
    @SerialName("minor_inspection_performa_variant") val minorInspectionPerformaVariant: String? = null,
    @SerialName("applicable_checkpoint_count") val applicableCheckpointCount: Int? = null
)

/**
 * Label for a Minor Inspection directory equipment: the server label (plus the performa variant when
 * the equipment has alternatives), falling back to "code - name" for older servers, otherwise the
 * template name unchanged. Never section-specific.
 */
fun InspectionWorkItem.displayName(): String {
    val base = minorInspectionEquipmentLabel
        ?: if (minorInspectionEquipmentCode != null && minorInspectionEquipmentName != null) {
            "$minorInspectionEquipmentCode - $minorInspectionEquipmentName"
        } else {
            return templateName
        }
    return if (minorInspectionPerformaVariant != null) "$base ($minorInspectionPerformaVariant)" else base
}
