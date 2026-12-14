package com.checksheet.android.data.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * The backend's ChecksheetHeaderDetailResponse has many more fields (technician_mobile, created_at,
 * values, etc.) - only [id] is needed here (to support re-saving the same draft via PUT instead of
 * creating duplicates), and the shared Json config (ignoreUnknownKeys = true) safely discards the rest.
 */
@Serializable
data class ChecksheetHeaderResponse(
    val id: Int,
    /** The status the server recorded (e.g. SUBMITTED). Optional: older responses are still read. */
    val status: String? = null,
    /**
     * True when the server accepted a Test After SUBMISSION provisionally: Test Before is satisfied but the
     * Schedule Inspection / defect work is not complete yet. It is a successful submission - not an error -
     * and becomes final only after a SHIFT Supervisor revalidates it once maintenance is complete.
     */
    @SerialName("ta_submission_provisional") val taSubmissionProvisional: Boolean = false
)
