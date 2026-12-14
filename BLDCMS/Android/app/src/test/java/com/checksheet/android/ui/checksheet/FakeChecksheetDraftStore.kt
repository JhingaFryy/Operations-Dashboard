package com.checksheet.android.ui.checksheet

import com.checksheet.android.domain.draft.ChecksheetDraftStore
import com.checksheet.android.domain.draft.CurrentEmployeeProvider
import com.checksheet.android.domain.draft.LocalChecksheetDraft

/**
 * In-memory [ChecksheetDraftStore] for pure JVM unit tests.
 *
 * This project has no Robolectric/instrumentation harness (there is no app/src/androidTest source
 * set and no Robolectric dependency), so a real Room/SQLite database cannot be opened from
 * `testDebugUnitTest`. [ChecksheetDraftStore] exists as a domain interface precisely so every
 * ViewModel-level draft behaviour - autosave, restore, precedence, discard, delete-on-submit,
 * per-employee scoping - is still fully testable here against the same contract Room implements.
 *
 * The employee-scoping rules are enforced by this fake exactly as the DAO's SQL enforces them
 * (`WHERE draft_key = ? AND employee_id = ?`), so a scoping regression fails here too.
 */
class FakeChecksheetDraftStore : ChecksheetDraftStore {

    /** Every saved row, keyed by draft key (which itself already embeds the employee id). */
    val rows = mutableMapOf<String, LocalChecksheetDraft>()

    var saveCount = 0
    var deleteCount = 0
    var failOnSave = false

    override suspend fun save(draft: LocalChecksheetDraft) {
        if (failOnSave) throw IllegalStateException("simulated local write failure")
        saveCount++
        rows[draft.draftKey] = draft
    }

    override suspend fun find(employeeId: String, draftKey: String): LocalChecksheetDraft? =
        rows[draftKey]?.takeIf { it.context.employeeId == employeeId }

    override suspend fun delete(employeeId: String, draftKey: String) {
        val existing = rows[draftKey] ?: return
        if (existing.context.employeeId != employeeId) return
        deleteCount++
        rows.remove(draftKey)
    }

    override suspend fun listForEmployee(employeeId: String): List<LocalChecksheetDraft> =
        rows.values
            .filter { it.context.employeeId == employeeId }
            .sortedByDescending { it.updatedAtMillis }
}

/** Returns a fixed employee id, standing in for the authenticated technician. */
class FixedEmployeeProvider(private val employeeId: String?) : CurrentEmployeeProvider {
    override suspend fun currentEmployeeId(): String? = employeeId
}
