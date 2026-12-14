package com.checksheet.android.data.api

import com.checksheet.android.data.model.ChecksheetTemplate
import retrofit2.http.GET
import retrofit2.http.Path
import retrofit2.http.Query

interface ChecksheetTemplateApi {
    // section_id is legacy: the checksheet screen never sends it. It used to make the backend
    // prepend another template of the section as page 1; the backend now ignores it.
    @GET("/templates/{templateId}")
    suspend fun getTemplate(
        @Path("templateId") templateId: Int,
        @Query("section_id") sectionId: Int? = null,
        // Minor Inspection: the visit's real schedule variant; the server filters checkpoints by it.
        @Query("schedule_variant") scheduleVariant: String? = null
    ): ChecksheetTemplate

    @GET("/templates/")
    suspend fun getTemplates(): List<ChecksheetTemplate>
}
