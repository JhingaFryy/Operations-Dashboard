package com.checksheet.android.domain.draft

/**
 * One locally-saved, not-yet-submitted checksheet form.
 *
 * Terminology note (deliberate): this has no "status" in the backend sense at all - it either
 * exists on this device or it does not. It is never called a DRAFT in code to avoid colliding with
 * [com.checksheet.android.domain.workflow.ChecksheetStatus.DRAFT], which is a *backend* lifecycle
 * status. User-facing copy calls it "Pending" / "Draft - Pending Completion", never anything that
 * implies the checksheet reached the server.
 *
 * Never contains a password or a JWT.
 */
data class LocalChecksheetDraft(
    val context: ChecksheetDraftContext,
    /** field_id -> the value the technician has currently typed. */
    val values: Map<Int, String>,
    /** For display in a "Pending" list; purely cosmetic, never used for any decision. */
    val templateName: String? = null,
    /**
     * The backend checksheet id this local draft is associated with, when the technician reopened
     * an existing server DRAFT/REJECTED row. Null while no backend row exists yet.
     */
    val checksheetId: Int? = null,
    val updatedAtMillis: Long = 0L
) {
    val draftKey: String get() = context.draftKey
}
