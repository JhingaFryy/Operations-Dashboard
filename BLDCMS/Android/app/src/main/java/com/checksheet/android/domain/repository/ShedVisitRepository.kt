package com.checksheet.android.domain.repository

import com.checksheet.android.data.model.ActiveShedVisit
import com.checksheet.android.data.model.ChecksheetWorkResponse

/**
 * Thin repository wrapper over GET /shed-visits/active and GET
 * /shed-visits/{id}/checksheet-work - see com.checksheet.android.data.api.ShedVisitApi for why
 * these endpoints (not the internal-API-key gated integration mirror) are the ones usable from a
 * human-authenticated Android session.
 */
interface ShedVisitRepository {
    suspend fun getActiveShedVisits(scheduleFamily: String? = null): List<ActiveShedVisit>

    /**
     * The server-authoritative work queue for one shed visit (task brief: Android renders this
     * result and never reconstructs section authorization or Test After completeness itself).
     */
    suspend fun getChecksheetWork(shedVisitId: Int): ChecksheetWorkResponse
}
