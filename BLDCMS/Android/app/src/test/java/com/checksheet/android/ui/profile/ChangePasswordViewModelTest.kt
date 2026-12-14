package com.checksheet.android.ui.profile

import com.checksheet.android.data.model.ChangePasswordRequest
import com.checksheet.android.data.model.ChangePasswordResponse
import com.checksheet.android.data.model.LoginRequest
import com.checksheet.android.data.model.LogoutResponse
import com.checksheet.android.data.model.TokenResponse
import com.checksheet.android.data.model.UserProfileResponse
import com.checksheet.android.domain.repository.AuthRepository
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/**
 * Change Password wires up POST /auth/change-password (backend/app/api/auth.py,
 * app.services.auth_service.change_own_password) - request field names, client-side validation
 * (required + must-match, mirroring only rules the backend itself already enforces: min length 6
 * and new != current), and the fact that a successful change never leaves the just-submitted
 * password sitting in ViewModel state.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class ChangePasswordViewModelTest {
    private val dispatcher = StandardTestDispatcher()

    private lateinit var authRepository: FakeAuthRepository
    private lateinit var viewModel: ChangePasswordViewModel

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
        authRepository = FakeAuthRepository()
        viewModel = ChangePasswordViewModel(authRepository)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    @Test
    fun submit_mismatchedNewAndConfirm_rejectedWithoutNetworkCall() = runTest {
        viewModel.onCurrentPasswordChanged("current123")
        viewModel.onNewPasswordChanged("newpass1")
        viewModel.onConfirmPasswordChanged("newpass2")

        viewModel.submit()
        advanceUntilIdle()

        assertEquals(0, authRepository.changePasswordCallCount)
        assertEquals("New passwords do not match.", viewModel.uiState.value.errorMessage)
        assertFalse(viewModel.uiState.value.success)
    }

    @Test
    fun submit_missingField_rejectedWithoutNetworkCall() = runTest {
        viewModel.onCurrentPasswordChanged("current123")
        viewModel.onNewPasswordChanged("")
        viewModel.onConfirmPasswordChanged("")

        viewModel.submit()
        advanceUntilIdle()

        assertEquals(0, authRepository.changePasswordCallCount)
        assertEquals("All fields are required.", viewModel.uiState.value.errorMessage)
    }

    @Test
    fun submit_valid_sendsExactBackendContractFieldNames() = runTest {
        viewModel.onCurrentPasswordChanged("current123")
        viewModel.onNewPasswordChanged("newpass1")
        viewModel.onConfirmPasswordChanged("newpass1")

        viewModel.submit()
        advanceUntilIdle()

        val sent = authRepository.lastRequest
        requireNotNull(sent)
        assertEquals("current123", sent.current_password)
        assertEquals("newpass1", sent.new_password)
        assertEquals("newpass1", sent.confirm_new_password)
    }

    @Test
    fun submit_success_reportsSuccessAndClearsPasswordFieldsFromState() = runTest {
        viewModel.onCurrentPasswordChanged("current123")
        viewModel.onNewPasswordChanged("newpass1")
        viewModel.onConfirmPasswordChanged("newpass1")

        viewModel.submit()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertTrue(state.success)
        // Backend revokes every session for this account on a successful change (see
        // change_own_password's docstring) - the caller (ProfileScreen) reacts to state.success by
        // calling ProfileViewModel.logout(), which clears SessionPreferences and routes to Login;
        // this ViewModel's own responsibility ends at not retaining the submitted passwords.
        assertEquals("", state.currentPassword)
        assertEquals("", state.newPassword)
        assertEquals("", state.confirmPassword)
    }

    @Test
    fun submit_incorrectCurrentPassword_showsBackendError() = runTest {
        authRepository.failWith400 = true
        viewModel.onCurrentPasswordChanged("wrongpassword")
        viewModel.onNewPasswordChanged("newpass1")
        viewModel.onConfirmPasswordChanged("newpass1")

        viewModel.submit()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertFalse(state.success)
        assertEquals("Current password is incorrect.", state.errorMessage)
    }

    private class FakeAuthRepository : AuthRepository {
        var failWith400 = false
        var changePasswordCallCount = 0
        var lastRequest: ChangePasswordRequest? = null

        override suspend fun login(request: LoginRequest): TokenResponse =
            TokenResponse(accessToken = "token", tokenType = "bearer")

        override suspend fun getUserProfile(): UserProfileResponse =
            UserProfileResponse(id = 0, employeeId = "emp-1", name = "Tech One", role = "Technician")

        override suspend fun logout(): LogoutResponse = LogoutResponse(message = "Logged out successfully")

        override suspend fun changePassword(request: ChangePasswordRequest): ChangePasswordResponse {
            changePasswordCallCount++
            lastRequest = request
            if (failWith400) {
                throw retrofit2.HttpException(retrofit2.Response.error<Any>(400, okhttp3.ResponseBody.create(null, "")))
            }
            return ChangePasswordResponse(message = "Password changed successfully. Please log in again.")
        }


        override suspend fun getServerStatus(): com.checksheet.android.data.model.ServerStatusResponse =
            com.checksheet.android.data.model.ServerStatusResponse(status = "Server Running")

        override suspend fun getOpenApiDocument(): com.checksheet.android.data.model.OpenApiDocument =
            com.checksheet.android.data.model.OpenApiDocument()
    }
}
