package com.checksheet.android.domain.draft

/**
 * Resolves the employee_id of the technician currently authenticated on this device.
 *
 * MANDATORY for local drafts: a factory-floor Android device is realistically shared, and
 * SessionPreferences.clearSession() (logout, or a 401) simply clears the session so a *different*
 * technician can log in on the same hardware. Local unfinished work is therefore kept across logout
 * but scoped by this identifier, so technician B can never see or resume technician A's unsent
 * checksheet.
 *
 * An interface so ViewModel-level tests can supply a fixed employee id without DataStore or the
 * network.
 */
interface CurrentEmployeeProvider {
    /** Null when it cannot be determined (no session, or the profile lookup failed) - callers must
     * then simply not read or write any local draft, rather than falling back to an unscoped one. */
    suspend fun currentEmployeeId(): String?
}
