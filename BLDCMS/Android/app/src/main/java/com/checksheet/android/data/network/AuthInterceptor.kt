package com.checksheet.android.data.network

import com.checksheet.android.domain.repository.SessionRepository
import com.checksheet.android.util.AppLogger
import kotlinx.coroutines.flow.firstOrNull
import kotlinx.coroutines.runBlocking
import okhttp3.Interceptor
import okhttp3.Response
import javax.inject.Inject

class AuthInterceptor @Inject constructor(
    private val sessionRepository: SessionRepository
) : Interceptor {
    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request()
        // Every request (including login/OTP, which never carry a token anyway) goes through
        // this interceptor, so a local read failure here (e.g. a transient DataStore/Preferences
        // I/O hiccup) must never abort the HTTP call itself - that would surface to the user as a
        // generic, unexplained "Request failed" for what is really just "couldn't read a locally
        // cached token", with zero trace in any backend log since the request never left the
        // device. Treated identically to "no token" instead.
        val token = try {
            runBlocking { sessionRepository.getAccessToken().firstOrNull() }
        } catch (e: Exception) {
            AppLogger.e("AuthInterceptor", "Failed to read stored access token, proceeding unauthenticated", e)
            null
        }

        val authenticatedRequest = if (token.isNullOrBlank()) {
            request
        } else {
            request.newBuilder()
                .addHeader("Authorization", "Bearer $token")
                .build()
        }

        val response = chain.proceed(authenticatedRequest)

        // A 401 on a request that carried a token means that token is no longer valid (expired or
        // revoked server-side) - clear it so the app doesn't keep retrying with a dead session.
        // Login/OTP requests never carry a token, so a bad-credentials 401 there is unaffected.
        if (response.code == 401 && !token.isNullOrBlank()) {
            runBlocking { sessionRepository.clearSession() }
        }

        return response
    }
}
