package com.checksheet.android.data.model

import kotlinx.serialization.Serializable

/**
 * No user_id/employee_id here by design - the backend identifies the account to change purely
 * from the authenticated caller's own access token (see backend/app/api/auth.py's
 * POST /auth/change-password), never from a client-supplied identifier.
 */
@Serializable
data class ChangePasswordRequest(
    val current_password: String,
    val new_password: String,
    val confirm_new_password: String
)
