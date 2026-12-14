package com.checksheet.android.data.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * BL-DCMS POST /bookings (backend app/schemas/booking.py BookingCreateRequest).
 *
 * The data captured matches the Operations Dashboard Log Book booking form: a Loco Master equipment
 * node (the booking target), a defect type and remarks. The booking SOURCE is never sent as a choice -
 * BL-DCMS derives TEST_BEFORE / TEST_AFTER from the submitted checksheet's own stage; [bookingSource]
 * is only an echo it validates.
 */
@Serializable
data class BookingCreateRequest(
    @SerialName("client_booking_id") val clientBookingId: String,
    @SerialName("checksheet_id") val checksheetId: Int,
    val remarks: String,
    @SerialName("defect_type_id") val defectTypeId: Int,
    /** Loco Master equipment_nodes.id - never BL-DCMS / Minor Inspection equipment. */
    @SerialName("equipment_node_id") val equipmentNodeId: Long,
    @SerialName("shed_visit_id") val shedVisitId: Int? = null,
    @SerialName("booking_source") val bookingSource: String? = null
)

@Serializable
data class BookingCreateResponse(
    @SerialName("client_booking_id") val clientBookingId: String,
    @SerialName("booking_id") val bookingId: Long,
    val status: String,
    @SerialName("booking_source") val bookingSource: String,
    @SerialName("section_codes") val sectionCodes: List<String> = emptyList(),
    /** False when an earlier attempt with the same client_booking_id already created it - still success. */
    val created: Boolean = true
)

/** GET /booking-defect-types - Operations Dashboard's authoritative active defect types. */
@Serializable
data class BookingDefectType(
    val id: Int,
    val code: String,
    val name: String
)

@Serializable
data class BookingEquipmentPathItem(
    val id: Long,
    val name: String
)

/**
 * One Loco Master equipment_nodes row, as returned by GET /booking-equipment/nodes.
 *
 * [familyId] is informational: the app never filters on it and never asks for a family. BL-DCMS
 * returns only the locomotive's own family, and rejects a booking against any other, so filtering
 * here would duplicate a rule that is enforced where it counts. [hasChildren] is what makes the
 * cascade add one more dropdown. [path] (root -> node) is populated by the search route only.
 */
@Serializable
data class BookingEquipmentNode(
    val id: Long,
    @SerialName("family_id") val familyId: Int,
    @SerialName("parent_id") val parentId: Long? = null,
    val name: String,
    @SerialName("node_type") val nodeType: String = "",
    val description: String? = null,
    @SerialName("has_children") val hasChildren: Boolean = false,
    val path: List<BookingEquipmentPathItem> = emptyList()
)
