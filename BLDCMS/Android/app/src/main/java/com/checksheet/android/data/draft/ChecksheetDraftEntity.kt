package com.checksheet.android.data.draft

import androidx.room.ColumnInfo
import androidx.room.Entity
import androidx.room.Index
import androidx.room.PrimaryKey

/**
 * Room row for one locally-saved, unsent checksheet form.
 *
 * [draftKey] is the composite identity built by
 * [com.checksheet.android.domain.draft.ChecksheetDraftContext.draftKey] - it already encodes the
 * employee id, so it is the primary key on its own; [employeeId] is stored separately (and indexed)
 * purely so listing/lookup can filter by the *currently authenticated* technician without parsing
 * the key string.
 *
 * [valuesJson] is a JSON object of field_id -> value, encoded with the same kotlinx.serialization
 * [kotlinx.serialization.json.Json] instance the network layer uses (see di/NetworkModule.provideJson).
 *
 * No password and no JWT is ever stored here.
 */
@Entity(tableName = "checksheet_drafts", indices = [Index("employee_id")])
data class ChecksheetDraftEntity(
    @PrimaryKey @ColumnInfo(name = "draft_key") val draftKey: String,
    @ColumnInfo(name = "employee_id") val employeeId: String,
    @ColumnInfo(name = "template_id") val templateId: Int,
    @ColumnInfo(name = "template_name") val templateName: String?,
    @ColumnInfo(name = "locomotive_id") val locomotiveId: Int?,
    @ColumnInfo(name = "section_id") val sectionId: Int?,
    @ColumnInfo(name = "equipment_id") val equipmentId: Int?,
    @ColumnInfo(name = "work_type") val workType: String?,
    @ColumnInfo(name = "traction_motor_number") val tractionMotorNumber: String?,
    @ColumnInfo(name = "maintenance_type") val maintenanceType: String?,
    @ColumnInfo(name = "shed_visit_id") val shedVisitId: Int?,
    @ColumnInfo(name = "schedule_family") val scheduleFamily: String?,
    @ColumnInfo(name = "schedule_variant") val scheduleVariant: String?,
    @ColumnInfo(name = "workflow_stage_type") val workflowStageType: String?,
    /** The backend checksheet id, when this draft corresponds to an existing server DRAFT/REJECTED row. */
    @ColumnInfo(name = "checksheet_id") val checksheetId: Int?,
    @ColumnInfo(name = "values_json") val valuesJson: String,
    @ColumnInfo(name = "updated_at_millis") val updatedAtMillis: Long
)
