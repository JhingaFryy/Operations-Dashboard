package com.checksheet.android.ui.profile

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.checksheet.android.data.model.ChangePasswordRequest
import com.checksheet.android.domain.repository.AuthRepository
import com.checksheet.android.util.mapApiError
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import javax.inject.Inject

private const val MIN_PASSWORD_LENGTH = 6

/**
 * Self-service "change my own password" - calls the existing authenticated user's own
 * AuthRepository.changePassword(), never a different account (there is no user_id field on
 * ChangePasswordRequest at all - see that class's own doc comment).
 *
 * On success, the backend has already revoked every session for this account, including the one
 * that made this very request - state.success signals the screen to log the user out locally
 * and return to the login screen, matching what actually happened server-side.
 */
@HiltViewModel
class ChangePasswordViewModel @Inject constructor(
    private val authRepository: AuthRepository
) : ViewModel() {

    private val _uiState = MutableStateFlow(ChangePasswordUiState())
    val uiState: StateFlow<ChangePasswordUiState> = _uiState.asStateFlow()

    fun onCurrentPasswordChanged(value: String) {
        _uiState.value = _uiState.value.copy(currentPassword = value, errorMessage = null)
    }

    fun onNewPasswordChanged(value: String) {
        _uiState.value = _uiState.value.copy(newPassword = value, errorMessage = null)
    }

    fun onConfirmPasswordChanged(value: String) {
        _uiState.value = _uiState.value.copy(confirmPassword = value, errorMessage = null)
    }

    /** Resets all fields/flags - called when the dialog is dismissed or reopened. */
    fun reset() {
        _uiState.value = ChangePasswordUiState()
    }

    fun submit() {
        val state = _uiState.value
        if (state.isSubmitting) return

        if (state.currentPassword.isEmpty() || state.newPassword.isEmpty() || state.confirmPassword.isEmpty()) {
            _uiState.value = state.copy(errorMessage = "All fields are required.")
            return
        }
        if (state.newPassword.length < MIN_PASSWORD_LENGTH) {
            _uiState.value = state.copy(
                errorMessage = "New password does not satisfy the password policy (minimum $MIN_PASSWORD_LENGTH characters)."
            )
            return
        }
        if (state.newPassword != state.confirmPassword) {
            _uiState.value = state.copy(errorMessage = "New passwords do not match.")
            return
        }
        if (state.newPassword == state.currentPassword) {
            _uiState.value = state.copy(errorMessage = "New password must be different from the current password.")
            return
        }

        viewModelScope.launch {
            _uiState.value = _uiState.value.copy(isSubmitting = true, errorMessage = null)
            try {
                authRepository.changePassword(
                    ChangePasswordRequest(
                        current_password = state.currentPassword,
                        new_password = state.newPassword,
                        confirm_new_password = state.confirmPassword
                    )
                )
                // Clear the fields immediately - never keep a just-submitted password sitting in
                // Compose state longer than necessary.
                _uiState.value = ChangePasswordUiState(isSubmitting = false, success = true)
            } catch (e: Exception) {
                _uiState.value = _uiState.value.copy(
                    isSubmitting = false,
                    errorMessage = mapApiError(
                        e,
                        // The only server-side check that can still fail here (empty/mismatch/
                        // same-as-current/too-short are all already caught above, before any
                        // network call) is an incorrect current password.
                        overrides = mapOf(400 to "Current password is incorrect."),
                        defaultMessage = "Unable to change password. Please try again."
                    )
                )
            }
        }
    }
}
