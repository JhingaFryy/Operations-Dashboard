package com.checksheet.android.data.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable
data class ChecksheetHeaderCreateRequest(
    @SerialName("locomotive_id") val locomotiveId: Int,
    @SerialName("section_id") val sectionId: Int,
    // Module 36: null for a section with no equipment at all (e.g. M6-HR).
    @SerialName("equipment_id") val equipmentId: Int? = null,
    @SerialName("template_id") val templateId: Int,
    @SerialName("work_type") val workType: String,
    // Module 32: null for every equipment other than Traction Motor.
    @SerialName("traction_motor_number") val tractionMotorNumber: String? = null,
    @SerialName("maintenance_type") val maintenanceType: String? = null,
    val status: String = "DRAFT",
    // BL-DCMS Integration Phase 3 metadata (backend app/schemas/checksheet_header.py's
    // ChecksheetHeaderCreate): the backend's model_validator requires all four together or all
    // omitted - see com.checksheet.android.domain.workflow.MinorScheduleWorkflow, which is the
    // only caller populating these today. Null for every checksheet created outside the Minor
    // Schedule workflow (unchanged legacy behavior).
    @SerialName("shed_visit_id") val shedVisitId: Int? = null,
    @SerialName("schedule_family") val scheduleFamily: String? = null,
    @SerialName("schedule_variant") val scheduleVariant: String? = null,
    @SerialName("workflow_stage_type") val workflowStageType: String? = null,
    val values: List<ChecksheetFieldValue>
)
