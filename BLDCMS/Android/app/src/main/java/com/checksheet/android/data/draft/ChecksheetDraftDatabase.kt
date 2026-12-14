package com.checksheet.android.data.draft

import androidx.room.Database
import androidx.room.RoomDatabase
import androidx.room.migration.Migration
import androidx.sqlite.db.SupportSQLiteDatabase
import com.checksheet.android.data.booking.StagedBookingDao
import com.checksheet.android.data.booking.StagedBookingEntity

/**
 * The local database holding nothing but a technician's UNSENT work: checksheet form values, and
 * the defect bookings staged against them.
 *
 * This is intentionally NOT a mirror of the backend schema and NOT an offline-sync cache: no
 * checksheet header, no template, no lifecycle status, no locomotive/section/equipment master data
 * is cached here. The server remains the sole authority for everything that has been submitted.
 *
 * `staged_bookings` was added here rather than in a database of its own precisely because a draft
 * and its staged bookings are one unit of unsent work (brief Part N): they must be restorable
 * together and discardable together, and splitting them across two SQLite files would make that
 * two independent, separately-failable operations.
 */
@Database(
    entities = [ChecksheetDraftEntity::class, StagedBookingEntity::class],
    version = 3,
    exportSchema = false
)
abstract class ChecksheetDraftDatabase : RoomDatabase() {
    abstract fun checksheetDraftDao(): ChecksheetDraftDao
    abstract fun stagedBookingDao(): StagedBookingDao

    companion object {
        const val NAME = "checksheet_drafts.db"

        /**
         * v1 -> v2: adds `staged_bookings`. A real migration, never a destructive fallback - an
         * existing device holding a technician's half-filled checksheet must come through this
         * upgrade with that work intact. `checksheet_drafts` is not touched at all.
         *
         * The DDL below must stay compatible with what Room generates for [StagedBookingEntity]
         * (column names/affinity/nullability and both indices), otherwise Room's own identity check
         * fails loudly at open time.
         */
        val MIGRATION_1_2: Migration = object : Migration(1, 2) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL(
                    """
                    CREATE TABLE IF NOT EXISTS `staged_bookings` (
                        `local_booking_id` TEXT NOT NULL,
                        `draft_key` TEXT NOT NULL,
                        `employee_id` TEXT NOT NULL,
                        `shed_visit_id` INTEGER,
                        `locomotive_id` INTEGER,
                        `locomotive_number` TEXT,
                        `checksheet_type` TEXT,
                        `booking_source` TEXT,
                        `schedule_family` TEXT,
                        `schedule_variant` TEXT,
                        `equipment_node_id` INTEGER,
                        `bldcms_equipment_id` INTEGER,
                        `equipment_display_name` TEXT,
                        `defect_type` TEXT NOT NULL,
                        `remarks` TEXT NOT NULL,
                        `sync_state` TEXT NOT NULL,
                        `last_sync_message` TEXT,
                        `created_at_millis` INTEGER NOT NULL,
                        `updated_at_millis` INTEGER NOT NULL,
                        PRIMARY KEY(`local_booking_id`)
                    )
                    """.trimIndent()
                )
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_staged_bookings_draft_key` ON `staged_bookings` (`draft_key`)")
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_staged_bookings_employee_id` ON `staged_bookings` (`employee_id`)")
            }
        }

        /**
         * v2 -> v3: the booking form now captures the Operations Dashboard defect type by id (the
         * Log Book form's data). Additive and nullable - every existing staged booking, and every
         * checksheet draft, comes through untouched; an old free-text row simply has no id yet and
         * is completed by the technician before it can be sent.
         */
        val MIGRATION_2_3: Migration = object : Migration(2, 3) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE `staged_bookings` ADD COLUMN `defect_type_id` INTEGER")
            }
        }
    }
}
