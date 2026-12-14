package com.checksheet.android.data.api

import com.checksheet.android.data.model.BookingCreateRequest
import com.checksheet.android.data.model.BookingCreateResponse
import com.checksheet.android.data.model.BookingDefectType
import com.checksheet.android.data.model.BookingEquipmentNode
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Query

/**
 * BL-DCMS booking routes (backend app/api/booking.py), all authenticated with the technician's
 * ordinary JWT. BL-DCMS relays to Operations Dashboard server-side; this app never holds an internal
 * API key.
 *
 * TECHNOLOGY IS NOT A PARAMETER. The equipment reads name the LOCOMOTIVE, and BL-DCMS derives its
 * technology - and therefore which Loco Master equipment family may be browsed - from its own
 * locomotives row. There is deliberately no `family=` or `technology=` query here: a value this app
 * sent could not be trusted anyway, and the server refuses a node from the wrong family whatever
 * this app displays.
 */
interface BookingApi {
    @GET("/booking-equipment/nodes/search")
    suspend fun searchEquipmentNodes(
        @Query("locomotive_id") locomotiveId: Int,
        @Query("q") query: String
    ): List<BookingEquipmentNode>
    /** One booking from a SUBMITTED Test Before / Test After checksheet. Idempotent by client_booking_id. */
    @POST("/bookings")
    suspend fun createBooking(@Body body: BookingCreateRequest): BookingCreateResponse

    @GET("/booking-defect-types")
    suspend fun getDefectTypes(): List<BookingDefectType>

    /**
     * Children of [parentId] - the roots of the locomotive's own equipment family when null.
     * Called once per cascade level, to whatever depth the hierarchy actually has.
     */
    @GET("/booking-equipment/nodes")
    suspend fun getEquipmentNodes(
        @Query("locomotive_id") locomotiveId: Int,
        @Query("parent_id") parentId: Long? = null
    ): List<BookingEquipmentNode>
}
