package com.checksheet.android.data.booking

import com.checksheet.android.data.api.BookingApi
import com.checksheet.android.data.model.BookingCreateRequest
import com.checksheet.android.domain.booking.BOOKING_INCOMPLETE_MESSAGE
import com.checksheet.android.domain.booking.BookingDispatchClient
import com.checksheet.android.domain.booking.BookingDispatchResult
import com.checksheet.android.domain.booking.StagedBooking
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import retrofit2.HttpException
import java.io.IOException
import javax.inject.Inject

/**
 * The production [BookingDispatchClient]: POST /bookings on BL-DCMS for one staged booking of a
 * SUBMITTED Test Before / Test After checksheet.
 *
 * Idempotent end to end: [StagedBooking.localBookingId] is sent as client_booking_id and Operations
 * Dashboard returns the existing booking for a repeat, so a retry after a lost acknowledgement never
 * creates a second booking. Every non-success is reported as a retryable [BookingDispatchResult.Failure]
 * carrying the server's own technician-safe message; the row stays on the device.
 */
class RemoteBookingDispatchClient @Inject constructor(
    private val api: BookingApi,
    private val json: Json
) : BookingDispatchClient {

    override suspend fun dispatch(booking: StagedBooking, checksheetId: Int): BookingDispatchResult {
        val nodeId = booking.equipmentNodeId
        val defectTypeId = booking.defectTypeId
        if (nodeId == null || defectTypeId == null) {
            // A row staged before equipment/defect-type selection existed. Never guessed; the
            // technician completes it and it is sent on the next pass.
            return BookingDispatchResult.Failure(BOOKING_INCOMPLETE_MESSAGE)
        }
        return try {
            val response = api.createBooking(
                BookingCreateRequest(
                    clientBookingId = booking.localBookingId,
                    checksheetId = checksheetId,
                    remarks = booking.remarks,
                    defectTypeId = defectTypeId,
                    equipmentNodeId = nodeId,
                    shedVisitId = booking.shedVisitId,
                    bookingSource = booking.bookingSource
                )
            )
            BookingDispatchResult.Success(response.bookingId)
        } catch (e: HttpException) {
            BookingDispatchResult.Failure(serverMessage(e) ?: "The server did not accept this booking. It is still saved on this device.")
        } catch (e: IOException) {
            BookingDispatchResult.Failure("Could not reach the server. This booking is still saved on this device.")
        }
    }

    /** BL-DCMS errors are `{"detail": {"code": ..., "message": ...}}` with a technician-safe message. */
    private fun serverMessage(e: HttpException): String? = runCatching {
        val body = e.response()?.errorBody()?.string() ?: return null
        val detail = json.parseToJsonElement(body).jsonObject["detail"]
        (detail as? JsonObject)?.get("message")?.jsonPrimitive?.content
    }.getOrNull()
}
