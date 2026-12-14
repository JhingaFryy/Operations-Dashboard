package com.checksheet.android.domain.checksheet

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import retrofit2.HttpException

/**
 * BL-DCMS's structured refusal when the checksheet being created is not this technician's to
 * create any more (HTTP 409, `{"detail": {"code", "message", "existing_checksheet_id",
 * "existing_status"}}`).
 *
 * Checksheet work is SHARED within a shed visit: two technicians can have the same work list open,
 * and the one who taps second must be told what happened rather than shown a generic failure. This
 * is the client half of that; the rule itself is enforced server-side
 * (backend/app/services/checksheet_visibility_service.py) and cannot be worked around from here.
 */
data class ChecksheetConflict(
    val code: String,
    val message: String,
    val existingChecksheetId: Int?,
    val existingStatus: String?
) {
    /** Someone else (or this technician, on another device) already submitted this work. */
    val isAlreadySubmitted: Boolean get() = code == ALREADY_SUBMITTED

    companion object {
        const val ALREADY_SUBMITTED = "CHECKSHEET_ALREADY_SUBMITTED"
        const val ALREADY_EXISTS = "CHECKSHEET_ALREADY_EXISTS"

        private const val HTTP_CONFLICT = 409

        /**
         * Reads the conflict out of a 409, or returns null for anything else - a different status,
         * a body in another shape, or an unreadable one. Never throws: a failure to parse an error
         * must not replace the error with a crash.
         */
        fun from(error: HttpException, json: Json): ChecksheetConflict? {
            if (error.code() != HTTP_CONFLICT) return null
            return runCatching {
                val body = error.response()?.errorBody()?.string() ?: return null
                val detail = json.parseToJsonElement(body).jsonObject["detail"] as? JsonObject
                    ?: return null
                val code = detail["code"]?.jsonPrimitive?.content ?: return null
                if (code != ALREADY_SUBMITTED && code != ALREADY_EXISTS) return null
                ChecksheetConflict(
                    code = code,
                    message = detail["message"]?.jsonPrimitive?.content ?: DEFAULT_MESSAGE,
                    existingChecksheetId = detail["existing_checksheet_id"]?.jsonPrimitive?.int,
                    existingStatus = detail["existing_status"]?.jsonPrimitive?.content
                )
            }.getOrNull()
        }

        const val DEFAULT_MESSAGE =
            "This checksheet is no longer available for this shed visit. Go back and refresh your work list."
    }
}
