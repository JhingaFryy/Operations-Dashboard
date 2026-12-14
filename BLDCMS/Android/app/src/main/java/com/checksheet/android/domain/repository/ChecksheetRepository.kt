package com.checksheet.android.domain.repository

import com.checksheet.android.data.model.ChecksheetDetail
import com.checksheet.android.data.model.ChecksheetFieldValue
import com.checksheet.android.data.model.ChecksheetHeaderResponse
import com.checksheet.android.data.model.PaginatedChecksheetResponse
import java.io.File

interface ChecksheetRepository {
    /**
     * Creates or updates the checksheet header with the current form values. There is no user-facing
     * "save as draft" action anywhere in the app - this is called internally, immediately followed by
     * [submitChecksheet], only to obtain a header id when one doesn't exist yet. Pass the
     * previously-returned [checksheetId] on every call after the first so the same row is updated in
     * place instead of creating duplicates.
     */
    suspend fun saveDraft(
        checksheetId: Int?,
        locomotiveId: Int,
        sectionId: Int,
        // Module 36: null for a section with no equipment at all (e.g. M6-HR).
        equipmentId: Int?,
        templateId: Int,
        workType: String,
        // Module 32: null for every equipment other than Traction Motor.
        tractionMotorNumber: String? = null,
        maintenanceType: String? = null,
        // Minor Schedule workflow (Test Before / Schedule Inspection / Test After) visit metadata -
        // see com.checksheet.android.domain.workflow.MinorScheduleWorkflow. Backend requires all
        // four together or all omitted; null for every checksheet outside that workflow.
        shedVisitId: Int? = null,
        scheduleFamily: String? = null,
        scheduleVariant: String? = null,
        workflowStageType: String? = null,
        values: List<ChecksheetFieldValue>
    ): ChecksheetHeaderResponse

    /**
     * Persists the current form values onto an *existing* checksheet row (a DRAFT or REJECTED one
     * being edited/resubmitted). PUT /checksheet/{id} carries only `values` (and, separately,
     * `work_type` - see [submitChecksheet]); it never carries section_id/locomotive_id/template_id,
     * so this path deliberately takes none of them. It exists so the update path can never be
     * forced to invent placeholder identifiers just to satisfy [saveDraft]'s create-oriented,
     * non-nullable parameter list (the `sectionId = sectionId ?: 0` this replaced).
     */
    suspend fun updateChecksheetValues(
        checksheetId: Int,
        values: List<ChecksheetFieldValue>
    ): ChecksheetHeaderResponse

    /**
     * Ensures the header's work_type is set (the backend rejects submission of a blank work_type),
     * then transitions the checksheet to SUBMITTED via the existing status endpoint.
     */
    suspend fun submitChecksheet(checksheetId: Int, workType: String): ChecksheetHeaderResponse

    /**
     * Full-parameter access to the GET /checksheet/ list endpoint. Used by Module 20's History
     * search/filter/sort and by the Minor Schedule workspace - all params are optional and map
     * 1:1 onto backend query parameters.
     */
    suspend fun getChecksheets(
        skip: Int = 0,
        limit: Int = 100,
        search: String? = null,
        status: String? = null,
        sectionId: Int? = null,
        equipmentId: Int? = null,
        locomotiveId: Int? = null,
        locomotiveType: String? = null,
        technology: String? = null,
        workType: String? = null,
        dateFrom: String? = null,
        dateTo: String? = null,
        // Minor Schedule workflow filters - see ChecksheetApi.getChecksheets for why these exist.
        shedVisitId: Int? = null,
        scheduleFamily: String? = null,
        scheduleVariant: String? = null,
        workflowStageType: String? = null,
        sortBy: String? = null,
        sortOrder: String = "desc"
    ): PaginatedChecksheetResponse

    suspend fun getChecksheetDetail(checksheetId: Int): ChecksheetDetail

    /** Reuses the existing GET /checksheet/{id}/pdf/download endpoint - streams the response
     * straight to [destination] rather than loading the whole PDF into memory. */
    suspend fun downloadChecksheetPdf(checksheetId: Int, destination: File)

    /**
     * The Minor Schedule Test Before + Test After combined PDF (GET
     * /checksheet/minor/{shedVisitId}/tb-ta/pdf) - a genuinely different document from a single
     * checksheet's PDF (it is keyed by shed visit, not by one checksheet id, and only exists once
     * both TB and TA are present). Reuses the exact same streaming-download shape as
     * [downloadChecksheetPdf] rather than introducing a second download stack.
     */
    suspend fun downloadCombinedTbTaPdf(shedVisitId: Int, destination: File)
}
