package com.checksheet.android.domain.checksheet

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import retrofit2.HttpException

/**
 * Turns BL-DCMS's refusal of a create/submit into something a technician standing at the loco can
 * act on, for the three statuses the backend actually refuses with:
 *
 *  * **409** - the work is no longer this technician's to file (already submitted by someone else,
 *    an existing draft to resume, Test After still locked, Test Before skipped by an Admin).
 *  * **400** - the checksheet does not match the locomotive or its own template: wrong locomotive
 *    model, wrong technology, a template that is not this equipment's, values for fields of
 *    another template, a combination the shed's configuration does not define, or missing
 *    mandatory values.
 *  * **422** - the request itself was malformed (a stale app build against a newer contract).
 *
 * Safety rule, deliberately conservative: server text is shown ONLY when the body is the backend's
 * own structured `{"detail": {"code", "message"}}` shape, or a plain-string `detail` that matches
 * one of the known refusal messages below. Anything else - an unrecognised string, an HTML error
 * page, a database or framework message - is replaced by [GENERIC], so no stack trace, SQL
 * fragment or internal path can ever reach the screen. The rules themselves live on the server
 * (see backend/app/services/checksheet_eligibility_service.py and checksheet_visibility_service.py);
 * nothing here can relax them.
 */
data class ChecksheetSubmitError(
    val code: String?,
    val message: String,
    val existingChecksheetId: Int?,
    val existingStatus: String?,
    val workNoLongerAvailable: Boolean
) {
    companion object {
        const val GENERIC = "Unable to submit checksheet."

        /** 422, and any 400 whose body we do not recognise as one of ours. */
        const val STALE_REQUEST =
            "This checksheet could not be sent. Go back and refresh your work list, then open it again."

        private const val HTTP_BAD_REQUEST = 400
        private const val HTTP_CONFLICT = 409
        private const val HTTP_UNPROCESSABLE = 422

        /** Structured codes the backend returns in `detail.code`; their own message is shown. */
        private val KNOWN_CODES = setOf(
            ChecksheetConflict.ALREADY_SUBMITTED,
            ChecksheetConflict.ALREADY_EXISTS,
            "TEST_AFTER_LOCKED",
            "TEST_BEFORE_SKIPPED",
            "TEMPLATE_NOT_APPLICABLE",
            "FIELD_NOT_IN_TEMPLATE",
            "CHECKPOINT_NOT_APPLICABLE",
            // A newer server drops checking points outside the visit's schedule instead of
            // refusing them; this code only arrives from a server that still refuses.
            "CHECKPOINT_NOT_IN_SCHEDULE",
            // A checking point that genuinely applies to this locomotive was answered "N/A".
            "N_A_NOT_ALLOWED_FOR_LOCO_MODEL"
        )

        /**
         * Plain-string `detail` refusals, each rewritten for the technician. Matched by a distinctive
         * fragment of the server's sentence so a wording change on either side degrades to [GENERIC]
         * rather than to a wrong explanation.
         */
        private val KNOWN_MESSAGES = listOf(
            "does not match the locomotive's model" to
                "This checksheet belongs to a different locomotive model. Refresh your work list and open the item listed for this loco.",
            "technology does not match the locomotive's technology" to
                "This checksheet is for a different traction technology than this locomotive.",
            "does not match the locomotive's technology" to
                "This checksheet is for a different traction technology than this locomotive.",
            "does not belong to the selected equipment" to
                "This checksheet does not belong to the selected equipment. Refresh your work list and open the item again.",
            "does not belong to the selected section" to
                "This checksheet belongs to another section.",
            "does not match the selected maintenance type" to
                "This checksheet does not match the selected maintenance type. Choose the maintenance type again from your work list.",
            "not Major work resolved for section" to
                "This equipment and checksheet combination is not part of this shed's Major schedule configuration. Refresh your work list.",
            "No Major checksheet work is configured" to
                "No Major checksheet is configured for your section and this locomotive. Contact an Administrator.",
            // The refusal behind the production "Unable to submit the checksheet" reports: this
            // app build rendered a checking point that the visit's schedule does not include (it
            // asked for the template without naming the schedule variant) and sent a value for it,
            // and the server refused the whole checksheet with this sentence. Recognised here so a
            // device talking to a server that still refuses says something the technician can act
            // on instead of the generic failure. Newer servers drop those values and accept.
            "do not apply to schedule" to
                "This checksheet included checking points that are not part of this loco's schedule. Go back, refresh your work list and open the checksheet again.",
            "Missing required field values" to null, // safe to show verbatim: it lists field labels
            "work_type is required" to
                "This checksheet is missing its schedule type. Go back and open it from your work list again.",
            "Only draft or rejected checksheets can be submitted" to
                "This checksheet has already been submitted and cannot be submitted again.",
            "Invalid status transition" to
                "This checksheet is no longer in a state that can be submitted. Refresh your work list.",
            "Technicians may only create checksheets for their own section" to
                "This checksheet belongs to another section.",
            "Schedule mismatch" to
                "This checksheet does not match the shed visit's schedule. Refresh your work list.",
            "is not currently active" to
                "This shed visit is no longer open. Refresh your work list."
        )

        /**
         * Never throws: a failure to read an error must not replace the error with a crash. Returns
         * null for statuses this does not speak for, leaving the caller's own handling in place.
         */
        fun from(error: HttpException, json: Json): ChecksheetSubmitError? {
            val status = error.code()
            if (status != HTTP_BAD_REQUEST && status != HTTP_CONFLICT && status != HTTP_UNPROCESSABLE) {
                return null
            }
            val parsed = runCatching {
                val body = error.response()?.errorBody()?.string() ?: return@runCatching null
                json.parseToJsonElement(body).jsonObject["detail"]
            }.getOrNull()

            val detailObject = parsed as? JsonObject
            if (detailObject != null) {
                val code = detailObject["code"]?.jsonPrimitive?.content
                val message = detailObject["message"]?.jsonPrimitive?.content
                if (code != null && code in KNOWN_CODES && message != null) {
                    return ChecksheetSubmitError(
                        code = code,
                        message = message,
                        existingChecksheetId = runCatching {
                            detailObject["existing_checksheet_id"]?.jsonPrimitive?.content?.toInt()
                        }.getOrNull(),
                        existingStatus = detailObject["existing_status"]?.jsonPrimitive?.content,
                        workNoLongerAvailable = code == ChecksheetConflict.ALREADY_SUBMITTED
                    )
                }
                return fallback(status)
            }

            val detailText = (parsed as? JsonPrimitive)?.takeIf { it.isString }?.content
                ?: return fallback(status)
            val match = KNOWN_MESSAGES.firstOrNull { (fragment, _) -> detailText.contains(fragment) }
                ?: return fallback(status)
            return ChecksheetSubmitError(
                code = null,
                message = match.second ?: detailText,
                existingChecksheetId = null,
                existingStatus = null,
                workNoLongerAvailable = false
            )
        }

        private fun fallback(status: Int) = ChecksheetSubmitError(
            code = null,
            message = if (status == HTTP_UNPROCESSABLE) STALE_REQUEST else GENERIC,
            existingChecksheetId = null,
            existingStatus = null,
            workNoLongerAvailable = false
        )
    }
}
