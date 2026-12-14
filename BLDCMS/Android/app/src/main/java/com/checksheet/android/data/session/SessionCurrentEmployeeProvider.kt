package com.checksheet.android.data.session

import com.checksheet.android.domain.draft.CurrentEmployeeProvider
import com.checksheet.android.domain.repository.AuthRepository
import kotlinx.coroutines.flow.first
import retrofit2.HttpException
import java.io.IOException
import javax.inject.Inject
import javax.inject.Singleton

/**
 * Reads the cached employee id from [SessionPreferences]; if it isn't cached yet (first checksheet
 * opened after a fresh login), fetches it once from the already-existing
 * `GET /auth/me`-style profile endpoint via [AuthRepository.getUserProfile] and caches it.
 *
 * Returns null rather than a placeholder when it cannot be resolved - callers must then skip local
 * draft persistence entirely instead of writing an unscoped row.
 */
@Singleton
class SessionCurrentEmployeeProvider @Inject constructor(
    private val sessionPreferences: SessionPreferences,
    private val authRepository: AuthRepository
) : CurrentEmployeeProvider {

    override suspend fun currentEmployeeId(): String? {
        val cached = sessionPreferences.employeeIdFlow.first()
        if (!cached.isNullOrBlank()) return cached

        return try {
            val employeeId = authRepository.getUserProfile().employeeId
            if (employeeId.isBlank()) {
                null
            } else {
                sessionPreferences.saveEmployeeId(employeeId)
                employeeId
            }
        } catch (e: HttpException) {
            null
        } catch (e: IOException) {
            null
        } catch (e: Exception) {
            null
        }
    }
}
