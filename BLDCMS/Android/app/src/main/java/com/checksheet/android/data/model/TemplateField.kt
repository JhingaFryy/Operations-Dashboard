package com.checksheet.android.data.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable
data class TemplateField(
    val id: Int,
    @SerialName("template_id") val templateId: Int,
    @SerialName("field_key") val fieldKey: String,
    @SerialName("field_label") val fieldLabel: String,
    @SerialName("field_type") val fieldType: String,
    @SerialName("display_order") val displayOrder: Int,
    val required: Boolean,
    val unit: String? = null,
    @SerialName("default_value") val defaultValue: String? = null,
    val options: String? = null,
    @SerialName("help_text") val helpText: String? = null,
    @SerialName("is_active") val isActive: Boolean,
    // --- Module 29.5: Dynamic Checksheet Template Engine ---
    // All generic/reusable, mirroring app/schemas/template_field.py - never specific to any equipment.
    @SerialName("min_value") val minValue: Double? = null,
    @SerialName("max_value") val maxValue: Double? = null,
    @SerialName("decimal_precision") val decimalPrecision: Int? = null,
    @SerialName("standard_value") val standardValue: String? = null,
    @SerialName("authority_reference") val authorityReference: String? = null,
    @SerialName("parent_field_id") val parentFieldId: Int? = null,
    @SerialName("page_number") val pageNumber: Int = 1,
    // Minor Inspection instance metadata (backend migration 031): a per-checksheet identification value
    // such as a pantograph serial number. Optional, not a checkpoint, and rendered ahead of the
    // checkpoints under its server-provided group label (e.g. "PT Details"). False for every other field.
    @SerialName("instance_metadata") val instanceMetadata: Boolean = false,
    @SerialName("source_group_label") val sourceGroupLabel: String? = null,
    // Per-field locomotive-model metadata from the backend. Neither of these hides a row on its own:
    // the server has already left out anything this locomotive must not see.
    //   locoModels             - the models the row is rendered for at all (backend migration 060).
    //   requiredForLocoModels  - the models the row GENUINELY applies to (backend migration 064).
    //                            The row is shown to every eligible model and may be answered "N/A"
    //                            by the others; for a model in this list the server refuses "N/A",
    //                            so the option is not offered here either. Null = no restriction,
    //                            which is every field outside M7-HR 3_PHASE points 18-18.3.
    @SerialName("loco_models") val locoModels: List<String>? = null,
    @SerialName("required_for_loco_models") val requiredForLocoModels: List<String>? = null
)
