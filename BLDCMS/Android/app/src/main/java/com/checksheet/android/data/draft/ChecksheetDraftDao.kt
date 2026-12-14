package com.checksheet.android.data.draft

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query

@Dao
interface ChecksheetDraftDao {

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsert(entity: ChecksheetDraftEntity)

    /** Employee-scoped on purpose: a draft key alone must never be enough to read another technician's work. */
    @Query("SELECT * FROM checksheet_drafts WHERE draft_key = :draftKey AND employee_id = :employeeId LIMIT 1")
    suspend fun find(employeeId: String, draftKey: String): ChecksheetDraftEntity?

    /** Deletes exactly one row, and only this employee's. Never a bulk/clear-all. */
    @Query("DELETE FROM checksheet_drafts WHERE draft_key = :draftKey AND employee_id = :employeeId")
    suspend fun delete(employeeId: String, draftKey: String)

    @Query("SELECT * FROM checksheet_drafts WHERE employee_id = :employeeId ORDER BY updated_at_millis DESC")
    suspend fun listForEmployee(employeeId: String): List<ChecksheetDraftEntity>
}
