package com.checksheet.android.data.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * Mirrors the backend's ActiveShedVisitResponse (app/schemas/shed_visit.py), returned by the
 * human-authenticated GET /shed-visits/active (app/api/shed_visit.py). This relays Operations
 * Dashboard's own active-shed-visit data through BL-DCMS's human session (never the
 * internal-API-key-gated integration mirror, which Android must never call), enriched by BL-DCMS
 * with its own locomotive lookup.
 *
 * locomotiveType/technology are nullable: a shed visit for a loco_number with no matching local
 * Locomotive record is still returned, just without enrichment - never dropped, and never
 * backfilled with a locally-inferred guess (see this endpoint's own docstring).
 */
@Serializable
data class ActiveShedVisit(
    @SerialName("shed_visit_id") val shedVisitId: Int,
    @SerialName("loco_number") val locoNumber: String,
    @SerialName("schedule_family") val scheduleFamily: String? = null,
    @SerialName("schedule_variant") val scheduleVariant: String? = null,
    val status: String,
    @SerialName("arrival_at") val arrivalAt: String? = null,
    @SerialName("locomotive_type") val locomotiveType: String? = null,
    val technology: String? = null
)
