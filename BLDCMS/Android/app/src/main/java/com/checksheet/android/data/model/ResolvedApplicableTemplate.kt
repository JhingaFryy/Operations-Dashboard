package com.checksheet.android.data.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * Mirrors the backend's ResolvedApplicableTemplate (app/schemas/checksheet_template_applicability.py),
 * returned by the human-authenticated GET /checksheet-applicability/resolve
 * (app/api/checksheet_template_applicability.py's `resolver_router`). This is the same
 * applicability configuration/resolution logic used elsewhere in BL-DCMS - the Minor Schedule
 * workflow does not duplicate or hardcode any template/equipment applicability rules of its own,
 * it only reads this endpoint's answer for the caller's (technology, schedule_family,
 * schedule_variant, workflow_stage_type) combination.
 */
@Serializable
data class ResolvedApplicableTemplate(
    @SerialName("applicability_id") val applicabilityId: Int,
    @SerialName("template_id") val templateId: Int,
    @SerialName("template_code") val templateCode: String? = null,
    @SerialName("template_name") val templateName: String? = null,
    val version: Int? = null,
    @SerialName("equipment_id") val equipmentId: Int? = null,
    // Nullable + defaulted to match the backend contract exactly: the resolver's own Pydantic
    // schema declares `section_id: Optional[int] = None`
    // (app/schemas/checksheet_template_applicability.py). Declaring this as a non-nullable Int
    // here made a single null section_id anywhere in the response throw a SerializationException
    // that aborted decoding of the *whole* resolve response.
    @SerialName("section_id") val sectionId: Int? = null,
    val technology: String? = null,
    @SerialName("is_required") val isRequired: Boolean = false
)
