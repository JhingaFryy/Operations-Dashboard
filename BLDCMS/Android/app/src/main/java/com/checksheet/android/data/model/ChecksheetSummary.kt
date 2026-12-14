package com.checksheet.android.data.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * Minimal projection of the backend's ChecksheetHeaderResponse - only what the Pending Approvals
 * list card needs. ignoreUnknownKeys discards the rest.
 */
@Serializable
data class ChecksheetSummary(
    val id: Int,
    @SerialName("locomotive_id") val locomotiveId: Int,
    @SerialName("section_id") val sectionId: Int,
    // Module 36: null for a section with no equipment at all (e.g. M6-HR).
    @SerialName("equipment_id") val equipmentId: Int? = null,
    @SerialName("technician_mobile") val technicianMobile: String,
    @SerialName("work_type") val workType: String? = null,
    val status: String? = null,
    @SerialName("submitted_at") val submittedAt: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("pdf_path") val pdfPath: String? = null,
    @SerialName("locomotive_number") val locomotiveNumber: String? = null,
    @SerialName("locomotive_type") val locomotiveType: String? = null,
    val technology: String? = null,
    @SerialName("equipment_name") val equipmentName: String? = null,
    @SerialName("section_name") val sectionName: String? = null,
    // Minor Schedule workflow (Test Before / Schedule Inspection / Test After): needed to match a
    // list-endpoint row back to a specific applicable template, and to know which visit/stage it
    // belongs to when reopening an existing DRAFT/REJECTED checksheet instead of creating a
    // duplicate. Null for every checksheet outside that workflow (unchanged legacy behavior).
    @SerialName("template_id") val templateId: Int? = null,
    @SerialName("template_name") val templateName: String? = null,
    @SerialName("shed_visit_id") val shedVisitId: Int? = null,
    @SerialName("schedule_family") val scheduleFamily: String? = null,
    @SerialName("schedule_variant") val scheduleVariant: String? = null,
    @SerialName("workflow_stage_type") val workflowStageType: String? = null,
    @SerialName("rejection_reason") val rejectionReason: String? = null
)
