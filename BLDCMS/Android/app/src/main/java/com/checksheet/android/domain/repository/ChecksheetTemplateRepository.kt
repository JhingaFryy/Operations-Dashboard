package com.checksheet.android.domain.repository

import com.checksheet.android.data.model.ChecksheetTemplate

interface ChecksheetTemplateRepository {
    suspend fun getTemplate(templateId: Int, sectionId: Int? = null): ChecksheetTemplate

    /**
     * Same template, with the visit's REAL schedule variant (IA/IA0/IB/IC/IC0) so the server returns
     * only the Minor Inspection checkpoints that apply to it. Ignored server-side for every other
     * template. Default delegates to [getTemplate] so existing implementations keep working.
     */
    suspend fun getTemplateForSchedule(templateId: Int, sectionId: Int?, scheduleVariant: String?): ChecksheetTemplate =
        getTemplate(templateId, sectionId)

    suspend fun getTemplates(): List<ChecksheetTemplate>
}
