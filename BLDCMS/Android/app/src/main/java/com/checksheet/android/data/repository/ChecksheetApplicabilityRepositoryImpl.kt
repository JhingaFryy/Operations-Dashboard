package com.checksheet.android.data.repository

import com.checksheet.android.data.api.ChecksheetApplicabilityApi
import com.checksheet.android.data.model.ResolvedApplicableTemplate
import com.checksheet.android.domain.repository.ChecksheetApplicabilityRepository
import javax.inject.Inject

class ChecksheetApplicabilityRepositoryImpl @Inject constructor(
    private val api: ChecksheetApplicabilityApi
) : ChecksheetApplicabilityRepository {

    override suspend fun resolveApplicableTemplates(
        technology: String,
        scheduleFamily: String,
        scheduleVariant: String,
        workflowStageType: String
    ): List<ResolvedApplicableTemplate> =
        api.resolve(
            technology = technology,
            scheduleFamily = scheduleFamily,
            scheduleVariant = scheduleVariant,
            workflowStageType = workflowStageType
        )
}
