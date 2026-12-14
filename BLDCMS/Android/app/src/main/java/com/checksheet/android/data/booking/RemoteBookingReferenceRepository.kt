package com.checksheet.android.data.booking

import com.checksheet.android.data.api.BookingApi
import com.checksheet.android.data.model.BookingDefectType
import com.checksheet.android.data.model.BookingEquipmentNode
import com.checksheet.android.domain.booking.BookingReferenceRepository
import javax.inject.Inject

class RemoteBookingReferenceRepository @Inject constructor(
    private val api: BookingApi
) : BookingReferenceRepository {
    override suspend fun searchEquipment(locomotiveId: Int, query: String): List<BookingEquipmentNode> =
        api.searchEquipmentNodes(locomotiveId, query)
    override suspend fun defectTypes(): List<BookingDefectType> = api.getDefectTypes()
    override suspend fun equipmentChildren(locomotiveId: Int, parentId: Long?): List<BookingEquipmentNode> =
        api.getEquipmentNodes(locomotiveId, parentId)
}
