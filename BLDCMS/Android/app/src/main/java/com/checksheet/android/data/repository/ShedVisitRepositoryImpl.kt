package com.checksheet.android.data.repository

import com.checksheet.android.data.api.ShedVisitApi
import com.checksheet.android.data.model.ActiveShedVisit
import com.checksheet.android.data.model.ChecksheetWorkResponse
import com.checksheet.android.domain.repository.ShedVisitRepository
import javax.inject.Inject

class ShedVisitRepositoryImpl @Inject constructor(
    private val api: ShedVisitApi
) : ShedVisitRepository {

    override suspend fun getActiveShedVisits(scheduleFamily: String?): List<ActiveShedVisit> =
        api.getActiveShedVisits(scheduleFamily = scheduleFamily)

    override suspend fun getChecksheetWork(shedVisitId: Int): ChecksheetWorkResponse =
        api.getChecksheetWork(shedVisitId = shedVisitId)
}
