package com.checksheet.android.data.repository

import com.checksheet.android.data.api.ChecksheetApi
import com.checksheet.android.data.model.ChecksheetDetail
import com.checksheet.android.data.model.ChecksheetHeaderCreateRequest
import com.checksheet.android.data.model.ChecksheetHeaderResponse
import com.checksheet.android.data.model.ChecksheetHeaderUpdateRequest
import com.checksheet.android.data.model.ChecksheetStatusUpdateRequest
import com.checksheet.android.data.model.PaginatedChecksheetResponse
import kotlinx.coroutines.test.runTest
import okhttp3.ResponseBody
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import retrofit2.Response
import java.io.File

/**
 * Task brief Priority 7 (combined Test Before + Test After PDF): the request must be keyed by
 * shed_visit_id, a genuinely different identity from any single checksheet id - see
 * ChecksheetApi.downloadCombinedTbTaPdf's GET /checksheet/minor/{shedVisitId}/tb-ta/pdf and
 * ChecksheetRepository.downloadCombinedTbTaPdf's doc comment. These tests wire the real
 * [ChecksheetRepositoryImpl] on top of a recording fake [ChecksheetApi] so the assertion is made
 * against the actual path argument that would go on the wire, not merely inferred from
 * ViewModel/PdfLauncher behaviour.
 */
class ChecksheetRepositoryImplCombinedPdfTest {

    @Test
    fun `downloadCombinedTbTaPdf calls the API with the shed visit id, never a checksheet id`() = runTest {
        val api = RecordingApi()
        val repository = ChecksheetRepositoryImpl(api)
        val destination = File.createTempFile("combined", ".pdf")
        destination.deleteOnExit()

        repository.downloadCombinedTbTaPdf(shedVisitId = 4242, destination = destination)

        assertEquals(listOf(4242), api.combinedPdfRequests)
        assertTrue(destination.readBytes().isNotEmpty())
    }

    @Test
    fun `downloadChecksheetPdf and downloadCombinedTbTaPdf are distinct calls, never conflated`() = runTest {
        val api = RecordingApi()
        val repository = ChecksheetRepositoryImpl(api)
        val single = File.createTempFile("single", ".pdf")
        val combined = File.createTempFile("combined", ".pdf")
        single.deleteOnExit()
        combined.deleteOnExit()

        repository.downloadChecksheetPdf(checksheetId = 55, destination = single)
        repository.downloadCombinedTbTaPdf(shedVisitId = 4242, destination = combined)

        assertEquals(listOf(55), api.singlePdfRequests)
        assertEquals(listOf(4242), api.combinedPdfRequests)
    }

    private class RecordingApi : ChecksheetApi {
        val singlePdfRequests = mutableListOf<Int>()
        val combinedPdfRequests = mutableListOf<Int>()

        override suspend fun createChecksheet(request: ChecksheetHeaderCreateRequest): ChecksheetHeaderResponse =
            throw UnsupportedOperationException("not used by this test")

        override suspend fun updateChecksheet(
            checksheetId: Int,
            request: ChecksheetHeaderUpdateRequest
        ): ChecksheetHeaderResponse = throw UnsupportedOperationException("not used by this test")

        override suspend fun updateStatus(
            checksheetId: Int,
            request: ChecksheetStatusUpdateRequest
        ): ChecksheetHeaderResponse = throw UnsupportedOperationException("not used by this test")

        override suspend fun getChecksheets(
            skip: Int,
            limit: Int,
            search: String?,
            status: String?,
            sectionId: Int?,
            equipmentId: Int?,
            locomotiveId: Int?,
            locomotiveType: String?,
            technology: String?,
            workType: String?,
            dateFrom: String?,
            dateTo: String?,
            shedVisitId: Int?,
            scheduleFamily: String?,
            scheduleVariant: String?,
            workflowStageType: String?,
            sortBy: String?,
            sortOrder: String
        ): PaginatedChecksheetResponse = PaginatedChecksheetResponse(emptyList(), 0)

        override suspend fun getChecksheetDetail(checksheetId: Int): ChecksheetDetail =
            throw UnsupportedOperationException("not used by this test")

        override suspend fun downloadChecksheetPdf(checksheetId: Int): Response<ResponseBody> {
            singlePdfRequests += checksheetId
            return Response.success("single-pdf-bytes".toResponseBody(null))
        }

        override suspend fun downloadCombinedTbTaPdf(shedVisitId: Int): Response<ResponseBody> {
            combinedPdfRequests += shedVisitId
            return Response.success("combined-pdf-bytes".toResponseBody(null))
        }
    }
}
