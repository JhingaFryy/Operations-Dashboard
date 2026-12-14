package com.checksheet.android.data.api

import com.checksheet.android.data.model.ChangePasswordRequest
import com.checksheet.android.data.model.ChangePasswordResponse
import com.checksheet.android.data.model.LoginRequest
import com.checksheet.android.data.model.LogoutResponse
import com.checksheet.android.data.model.OpenApiDocument
import com.checksheet.android.data.model.ServerStatusResponse
import com.checksheet.android.data.model.TokenResponse
import com.checksheet.android.data.model.UserProfileResponse
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST

interface AuthApi {
    /** Plain employee ID + password login (backend/app/api/auth.py POST /auth/login,
     * app.services.auth_service.dashboard_login) - authenticates and returns a JWT directly, no
     * OTP step. This is the same endpoint the Dashboard's own login form uses; nothing
     * OTP-specific is invoked from the Android login path any more. */
    @POST("/auth/login")
    suspend fun login(@Body request: LoginRequest): TokenResponse

    @GET("/auth/me")
    suspend fun getUserProfile(): UserProfileResponse

    @POST("/auth/logout")
    suspend fun logout(): LogoutResponse

    /** Self-service password change for the currently authenticated user - see
     * ChangePasswordRequest for why no user identifier is ever sent. On success, the backend
     * revokes every session for this account (including the one making this call), so the caller
     * must treat a successful response as an implicit logout. */
    @POST("/auth/change-password")
    suspend fun changePassword(@Body request: ChangePasswordRequest): ChangePasswordResponse

    /** Root endpoint - no auth required, used only as a lightweight reachability check from the
     * Settings screen's "Test Connection" button. */
    @GET("/")
    suspend fun getServerStatus(): ServerStatusResponse

    /** FastAPI's auto-generated schema document - read only for its `info.version` field, to show
     * a best-effort "Backend Version" on the Settings screen. */
    @GET("/openapi.json")
    suspend fun getOpenApiDocument(): OpenApiDocument
}
