package com.checksheet.android.domain.booking

import com.checksheet.android.data.model.BookingDefectType
import com.checksheet.android.data.model.BookingEquipmentNode

/**
 * Live reference data for the booking form - the same vocabulary the Operations Dashboard Log Book
 * form uses: Operations Dashboard's defect types, and the Loco Master equipment hierarchy as the
 * booking target. Never BL-DCMS / Minor Inspection equipment. Nothing is cached or hardcoded; a
 * failure throws and the form says so.
 *
 * [equipmentChildren] takes the LOCOMOTIVE, not a technology or a family: the server decides which
 * family this locomotive may book against, at the roots and at every level below them.
 */
interface BookingReferenceRepository {
    suspend fun searchEquipment(locomotiveId: Int, query: String): List<BookingEquipmentNode>
    suspend fun defectTypes(): List<BookingDefectType>
    suspend fun equipmentChildren(locomotiveId: Int, parentId: Long?): List<BookingEquipmentNode>
}
