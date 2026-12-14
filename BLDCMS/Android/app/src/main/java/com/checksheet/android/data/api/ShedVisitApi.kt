package com.checksheet.android.data.api

import com.checksheet.android.data.model.ActiveShedVisit
import com.checksheet.android.data.model.ChecksheetWorkResponse
import retrofit2.http.GET
import retrofit2.http.Path
import retrofit2.http.Query

/**
 * The existing, already-shipped human-authenticated read of Operations Dashboard's active shed
 * visits (app/api/shed_visit.py's `router`, GET /shed-visits/active - human-JWT-authenticated,
 * unlike app/api/integration.py's internal-API-key-gated mirror of the same underlying data).
 * This is the only source the app is allowed to use for "which locomotives are active in shed
 * right now" - never the master locomotive list (GET /locomotives/), and never a locally
 * fabricated/inferred answer.
 */
interface ShedVisitApi {
    @GET("/shed-visits/active")
    suspend fun getActiveShedVisits(
        @Query("schedule_family") scheduleFamily: String? = null
    ): List<ActiveShedVisit>

    /**
     * GET /shed-visits/{shed_visit_id}/checksheet-work (backend/app/api/shed_visit.py) - the
     * server-authoritative technician work queue for one active shed visit. Same JWT-authenticated
     * client as every other call here; no internal API key. Retrofit surfaces a non-2xx response
     * (404 = shed visit not currently active, 403 = calling technician has no section assigned,
     * 502 = Operations Dashboard unreachable) as an [retrofit2.HttpException] - callers distinguish
     * these by status code, never by re-deriving authorization client-side.
     */
    @GET("/shed-visits/{shed_visit_id}/checksheet-work")
    suspend fun getChecksheetWork(
        @Path("shed_visit_id") shedVisitId: Int
    ): ChecksheetWorkResponse
}
