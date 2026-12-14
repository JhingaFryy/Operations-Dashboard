package com.checksheet.android.data.session

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import javax.inject.Inject
import javax.inject.Singleton

/** Reuses the same injected DataStore<Preferences> singleton as SessionPreferences (see
 * di/AppModule.kt) - a distinct wrapper class purely to keep app-preference keys separate from
 * session/auth keys, not a second DataStore instance. */
@Singleton
class SettingsPreferences @Inject constructor(
    private val dataStore: DataStore<Preferences>
) {
    private object Keys {
        val themeMode = stringPreferencesKey("theme_mode")
    }

    val themeModeFlow: Flow<String?> = dataStore.data.map { preferences ->
        preferences[Keys.themeMode]
    }

    suspend fun saveThemeMode(mode: String) {
        dataStore.edit { preferences ->
            preferences[Keys.themeMode] = mode
        }
    }

    /** Used by DeviceDataClearer when a CLI-issued CLEAR_APP_DATA command runs - clears every
     * app-preference key this class owns, including any left behind by a removed feature (the
     * former device-management notice flag on a device that upgraded from an older build). */
    suspend fun clearAll() {
        dataStore.edit { preferences -> preferences.clear() }
    }
}
