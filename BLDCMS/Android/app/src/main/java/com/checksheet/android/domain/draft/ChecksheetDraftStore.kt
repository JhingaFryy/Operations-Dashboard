package com.checksheet.android.domain.draft

/**
 * Local persistence for unsent checksheet form values.
 *
 * Deliberately an interface in the domain layer so ViewModel-level behaviour (autosave, restore,
 * discard, delete-on-submit) is testable in a plain JVM unit test with a fake - this project has no
 * Robolectric/instrumentation harness, so a real Room/SQLite instance cannot be opened from
 * `testDebugUnitTest`. The Room implementation is data/draft/RoomChecksheetDraftStore.kt.
 *
 * Every method is employee-scoped. A draft belonging to technician A must never be returned to
 * technician B, even on a shared factory-floor device where B logs in after A logs out.
 */
interface ChecksheetDraftStore {

    /** Inserts or replaces the draft identified by [LocalChecksheetDraft.draftKey]. */
    suspend fun save(draft: LocalChecksheetDraft)

    /** Returns the draft for [draftKey], but only if it belongs to [employeeId]. */
    suspend fun find(employeeId: String, draftKey: String): LocalChecksheetDraft?

    /** Deletes exactly one draft row, and only if it belongs to [employeeId]. */
    suspend fun delete(employeeId: String, draftKey: String)

    /** Every unsent draft belonging to [employeeId], most recently updated first. */
    suspend fun listForEmployee(employeeId: String): List<LocalChecksheetDraft>
}
