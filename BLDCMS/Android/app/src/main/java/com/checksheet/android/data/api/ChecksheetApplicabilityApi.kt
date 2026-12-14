package com.checksheet.android.data.api

import com.checksheet.android.data.model.ResolvedApplicableTemplate
import retrofit2.http.GET
import retrofit2.http.Query

/**
 * The existing, already-shipped applicability resolver
 * (app/api/checksheet_template_applicability.py's `resolver_router`, human-JWT-authenticated,
 * unlike app/api/integration.py's internal-API-key-gated mirror of the same query). Used by the
 * Minor Schedule workflow to discover which templates are applicable for a locomotive's
 * technology + schedule_family "MINOR" + schedule_variant (IA/IB/IC) + workflow_stage_type
 * (TEST_BEFORE / SCHEDULE_INSPECTION / TEST_AFTER) - never hardcoded in the app.
 */
interface ChecksheetApplicabilityApi {
    @GET("/checksheet-applicability/resolve")
    suspend fun resolve(
        @Query("technology") technology: String,
        @Query("schedule_family") scheduleFamily: String,
        @Query("schedule_variant") scheduleVariant: String,
        @Query("workflow_stage_type") workflowStageType: String
    ): List<ResolvedApplicableTemplate>
}
