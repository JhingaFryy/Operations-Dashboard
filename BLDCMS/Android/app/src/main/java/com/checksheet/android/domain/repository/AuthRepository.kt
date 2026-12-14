package com.checksheet.android.domain.repository

import com.checksheet.android.data.model.ChangePasswordRequest
import com.checksheet.android.data.model.ChangePasswordResponse
import com.checksheet.android.data.model.LoginRequest
import com.checksheet.android.data.model.LogoutResponse
import com.checksheet.android.data.model.OpenApiDocument
import com.checksheet.android.data.model.ServerStatusResponse
import com.checksheet.android.data.model.TokenResponse
import com.checksheet.android.data.model.UserProfileResponse

interface AuthRepository {
    /** Plain employee ID + password login - see AuthApi.login. Returns the JWT directly, no OTP. */
    suspend fun login(request: LoginRequest): TokenResponse

    suspend fun getUserProfile(): UserProfileResponse

    suspend fun logout(): LogoutResponse

    suspend fun changePassword(request: ChangePasswordRequest): ChangePasswordResponse

    /** Lightweight, unauthenticated reachability check for Settings > Test Connection. */
    suspend fun getServerStatus(): ServerStatusResponse

    /** Raw passthrough - the caller decides how to handle a missing/failed version lookup. */
    suspend fun getOpenApiDocument(): OpenApiDocument
}
