package com.checksheet.android.data.booking

import com.checksheet.android.data.api.BookingApi
import com.checksheet.android.data.model.BookingCreateRequest
import com.checksheet.android.data.model.BookingCreateResponse
import com.checksheet.android.data.model.BookingDefectType
import com.checksheet.android.data.model.BookingEquipmentNode
import com.checksheet.android.domain.booking.BOOKING_INCOMPLETE_MESSAGE
import com.checksheet.android.domain.booking.BookingDispatchResult
import com.checksheet.android.domain.booking.StagedBooking
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import retrofit2.HttpException
import retrofit2.Response
import java.io.IOException

/** The production dispatch client against a fake BL-DCMS booking API. */
class RemoteBookingDispatchClientTest {

    private class FakeApi(var behaviour: (BookingCreateRequest) -> BookingCreateResponse) : BookingApi {
        val requests = mutableListOf<BookingCreateRequest>()
        override suspend fun searchEquipmentNodes(locomotiveId: Int, query: String): List<BookingEquipmentNode> = emptyList()
        override suspend fun createBooking(body: BookingCreateRequest): BookingCreateResponse {
            requests += body
            return behaviour(body)
        }
        override suspend fun getDefectTypes(): List<BookingDefectType> = emptyList()
        override suspend fun getEquipmentNodes(locomotiveId: Int, parentId: Long?): List<BookingEquipmentNode> = emptyList()
    }

    private val json = Json { ignoreUnknownKeys = true }

    private fun booking(nodeId: Long? = 1843, defectTypeId: Int? = 2) = StagedBooking(
        localBookingId = "5b1f0c2e-uuid",
        draftKey = "k",
        employeeId = "EMP-A",
        shedVisitId = 88,
        checksheetType = "TEST_AFTER",
        bookingSource = "TEST_AFTER",
        equipmentNodeId = nodeId,
        bldcmsEquipmentId = 100,
        defectType = "Mechanical",
        defectTypeId = defectTypeId,
        remarks = "Loose bolt"
    )

    private fun ok(created: Boolean = true): (BookingCreateRequest) -> BookingCreateResponse = { r ->
        BookingCreateResponse(r.clientBookingId, 77, "OPEN", "TEST_AFTER", listOf("M1-HR"), created)
    }

    @Test
    fun `sends the Log Book data, the checksheet link and the idempotency key`() = runTest {
        val api = FakeApi(ok())
        val result = RemoteBookingDispatchClient(api, json).dispatch(booking(), checksheetId = 4401)

        assertEquals(BookingDispatchResult.Success(77L), result)
        val sent = api.requests.single()
        assertEquals("5b1f0c2e-uuid", sent.clientBookingId)
        assertEquals(4401, sent.checksheetId)
        assertEquals(1843L, sent.equipmentNodeId)        // Loco Master node, never BL-DCMS equipment 100
        assertEquals(2, sent.defectTypeId)
        assertEquals("Loose bolt", sent.remarks)
        assertEquals("TEST_AFTER", sent.bookingSource)
        assertEquals(88, sent.shedVisitId)
    }

    @Test
    fun `an idempotent repeat is a success, not an error`() = runTest {
        val result = RemoteBookingDispatchClient(FakeApi(ok(created = false)), json).dispatch(booking(), 4401)
        assertEquals(BookingDispatchResult.Success(77L), result)
    }

    @Test
    fun `an incomplete row is never sent`() = runTest {
        for (row in listOf(booking(nodeId = null), booking(defectTypeId = null))) {
            val api = FakeApi(ok())
            val result = RemoteBookingDispatchClient(api, json).dispatch(row, 4401)
            assertEquals(BookingDispatchResult.Failure(BOOKING_INCOMPLETE_MESSAGE), result)
            assertTrue(api.requests.isEmpty())
        }
    }

    @Test
    fun `a server refusal carries the server's own message and stays retryable`() = runTest {
        val body = """{"detail":{"code":"CHECKSHEET_NOT_BOOKABLE","message":"Bookings cannot be raised from this type of checksheet."}}"""
        val api = FakeApi { throw HttpException(Response.error<Any>(409, body.toResponseBody("application/json".toMediaType()))) }
        val result = RemoteBookingDispatchClient(api, json).dispatch(booking(), 4401)
        assertEquals(BookingDispatchResult.Failure("Bookings cannot be raised from this type of checksheet."), result)
    }

    @Test
    fun `no connection is a retryable failure`() = runTest {
        val api = FakeApi { throw IOException("offline") }
        val result = RemoteBookingDispatchClient(api, json).dispatch(booking(), 4401)
        assertTrue(result is BookingDispatchResult.Failure)
        assertTrue((result as BookingDispatchResult.Failure).message.contains("still saved on this device"))
    }
}
