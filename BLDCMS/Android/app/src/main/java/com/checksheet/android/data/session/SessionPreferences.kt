package com.checksheet.android.data.session

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class SessionPreferences @Inject constructor(
    private val dataStore: DataStore<Preferences>
) {
    private object Keys {
        val accessToken = stringPreferencesKey("access_token")
        val tokenType = stringPreferencesKey("token_type")

        // The employee_id of the technician this session belongs to. Cached here only so local
        // checksheet drafts can be scoped to their owner without a network round trip on every
        // checksheet open (see data/draft/ and CurrentEmployeeProvider). It is an identifier, not a
        // credential - no password and no JWT-derived secret is stored under this key.
        val employeeId = stringPreferencesKey("employee_id")
    }

    val accessTokenFlow: Flow<String?> = dataStore.data.map { preferences ->
        preferences[Keys.accessToken]
    }

    val tokenTypeFlow: Flow<String?> = dataStore.data.map { preferences ->
        preferences[Keys.tokenType]
    }

    suspend fun saveAccessToken(token: String) {
        dataStore.edit { preferences ->
            preferences[Keys.accessToken] = token
        }
    }

    suspend fun saveTokenType(type: String) {
        dataStore.edit { preferences ->
            preferences[Keys.tokenType] = type
        }
    }

    val employeeIdFlow: Flow<String?> = dataStore.data.map { preferences ->
        preferences[Keys.employeeId]
    }

    suspend fun saveEmployeeId(employeeId: String) {
        dataStore.edit { preferences ->
            preferences[Keys.employeeId] = employeeId
        }
    }

    /**
     * Clears the *session*. Note this deliberately does NOT touch locally saved checksheet drafts
     * (data/draft/): unfinished work stays on the device across logout, and is protected from the
     * next technician by being employee-scoped rather than by being deleted. The cached
     * [Keys.employeeId] is removed here so the next login re-resolves whose device session this is.
     */
    suspend fun clearSession() {
        dataStore.edit { preferences ->
            preferences.remove(Keys.accessToken)
            preferences.remove(Keys.tokenType)
            preferences.remove(Keys.employeeId)
        }
    }
}
