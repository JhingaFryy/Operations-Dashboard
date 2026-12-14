package com.checksheet.android.domain.repository

import com.checksheet.android.data.model.ResolvedApplicableTemplate

/**
 * Thin repository wrapper over GET /checksheet-applicability/resolve - see
 * com.checksheet.android.data.api.ChecksheetApplicabilityApi for why this endpoint (not the
 * internal-API-key-gated integration mirror) is the one usable from a human-authenticated
 * Android session.
 */
interface ChecksheetApplicabilityRepository {
    suspend fun resolveApplicableTemplates(
        technology: String,
        scheduleFamily: String,
        scheduleVariant: String,
        workflowStageType: String
    ): List<ResolvedApplicableTemplate>
}
