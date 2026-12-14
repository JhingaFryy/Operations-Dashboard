package com.checksheet.android.data.booking

import com.checksheet.android.domain.booking.StagedBooking
import com.checksheet.android.domain.booking.StagedBookingStore
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import javax.inject.Inject
import javax.inject.Singleton

/** Room-backed [StagedBookingStore]. All work happens on [Dispatchers.IO]. */
@Singleton
class RoomStagedBookingStore @Inject constructor(
    private val dao: StagedBookingDao
) : StagedBookingStore {

    private val ioDispatcher: CoroutineDispatcher = Dispatchers.IO

    override suspend fun upsert(booking: StagedBooking) = withContext(ioDispatcher) {
        dao.upsert(booking.toEntity())
    }

    override suspend fun listForDraft(employeeId: String, draftKey: String): List<StagedBooking> =
        withContext(ioDispatcher) { dao.listForDraft(employeeId, draftKey).map { it.toDomain() } }

    override suspend fun find(employeeId: String, localBookingId: String): StagedBooking? =
        withContext(ioDispatcher) { dao.find(employeeId, localBookingId)?.toDomain() }

    override suspend fun delete(employeeId: String, localBookingId: String) = withContext(ioDispatcher) {
        dao.delete(employeeId, localBookingId)
    }

    override suspend fun deleteUnsentForDraft(employeeId: String, draftKey: String) = withContext(ioDispatcher) {
        dao.deleteUnsentForDraft(employeeId, draftKey)
    }
}
