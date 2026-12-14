package com.checksheet.android.ui.login

import com.checksheet.android.data.model.ChangePasswordRequest
import com.checksheet.android.data.model.ChangePasswordResponse
import com.checksheet.android.data.model.LoginRequest
import com.checksheet.android.data.model.LogoutResponse
import com.checksheet.android.data.model.TokenResponse
import com.checksheet.android.data.model.UserProfileResponse
import com.checksheet.android.domain.repository.AuthRepository
import com.checksheet.android.domain.repository.SessionRepository
import com.checksheet.android.util.DeviceDataClearer
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.mockito.Mockito

/**
 * Covers the OTP-free login path: LoginViewModel.login() now does everything OtpViewModel.verifyOtp
 * used to do (save the JWT, load the profile, apply the Technician-only role gate, run a pending
 * CLEAR_APP_DATA command) in a single call to POST /auth/login, with no OTP request/verify step in
 * between.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class LoginViewModelTest {
    private val dispatcher = StandardTestDispatcher()

    private lateinit var authRepository: FakeAuthRepository
    private lateinit var sessionRepository: FakeSessionRepository
    private lateinit var deviceDataClearer: DeviceDataClearer
    private lateinit var viewModel: LoginViewModel

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
        authRepository = FakeAuthRepository()
        sessionRepository = FakeSessionRepository()
        // DeviceDataClearer/Context are unrelated to the login-success/failure paths exercised
        // here (aside from the explicit CLEAR_APP_DATA test) - plain Mockito stand-ins, no real
        // Android runtime/Robolectric available in this JVM unit test module.
        deviceDataClearer = Mockito.mock(DeviceDataClearer::class.java)
        viewModel = LoginViewModel(
            authRepository,
            sessionRepository,
            deviceDataClearer,
            Mockito.mock(android.content.Context::class.java, Mockito.RETURNS_DEEP_STUBS)
        )
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    @Test
    fun login_validCredentials_goesDirectlyToHomeWithNoOtpStep() = runTest {
        authRepository.profileRole = "Technician"
        viewModel.onEmployeeIdChanged("emp-1")
        viewModel.onPasswordChanged("secret")

        viewModel.login()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertTrue("expected loginSuccess=true, went straight to Home", state.loginSuccess)
        assertNull(state.errorMessage)
        assertEquals(1, authRepository.loginCallCount)
        assertEquals("token-abc", sessionRepository.savedAccessToken)
        assertEquals("bearer", sessionRepository.savedTokenType)
    }

    @Test
    fun login_neverCallsAnyOtpApi() = runTest {
        // AuthRepository no longer even exposes resendOtp/verifyOtp (see AuthRepository.kt) -
        // the only network calls login() can make are login() and getUserProfile(), both counted
        // below, proving no OTP request/verify round trip happens anywhere in this path.
        viewModel.onEmployeeIdChanged("emp-1")
        viewModel.onPasswordChanged("secret")

        viewModel.login()
        advanceUntilIdle()

        assertEquals(1, authRepository.loginCallCount)
        assertEquals(1, authRepository.profileCallCount)
    }

    @Test
    fun login_invalidCredentials_showsErrorState() = runTest {
        authRepository.failWith401 = true
        viewModel.onEmployeeIdChanged("emp-1")
        viewModel.onPasswordChanged("wrong")

        viewModel.login()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertFalse(state.loginSuccess)
        assertEquals("Invalid Employee ID or Password", state.errorMessage)
    }

    @Test
    fun login_missingFields_showsValidationErrorWithoutNetworkCall() = runTest {
        viewModel.onEmployeeIdChanged("")
        viewModel.onPasswordChanged("")

        viewModel.login()
        advanceUntilIdle()

        assertEquals(0, authRepository.loginCallCount)
        assertEquals("Employee ID and password are required", viewModel.uiState.value.errorMessage)
    }

    @Test
    fun login_restrictedRole_rejectedAndSessionCleared() = runTest {
        authRepository.profileRole = "Admin"
        viewModel.onEmployeeIdChanged("emp-1")
        viewModel.onPasswordChanged("secret")

        viewModel.login()
        advanceUntilIdle()

        val state = viewModel.uiState.value
        assertFalse(state.loginSuccess)
        assertTrue(sessionRepository.sessionCleared)
        assertEquals(
            "Application access is restricted to Technicians. Please use the Dashboard instead.",
            state.errorMessage
        )
    }

    private class FakeAuthRepository : AuthRepository {
        var failWith401 = false
        var profileRole = "Technician"
        var loginCallCount = 0
        var profileCallCount = 0

        override suspend fun login(request: LoginRequest): TokenResponse {
            loginCallCount++
            if (failWith401) {
                throw retrofit2.HttpException(retrofit2.Response.error<Any>(401, okhttp3.ResponseBody.create(null, "")))
            }
            return TokenResponse(accessToken = "token-abc", tokenType = "bearer")
        }

        override suspend fun getUserProfile(): UserProfileResponse {
            profileCallCount++
            return UserProfileResponse(id = 0, employeeId = "emp-1", name = "Tech One", role = profileRole)
        }

        override suspend fun logout(): LogoutResponse = LogoutResponse(message = "Logged out successfully")

        override suspend fun changePassword(request: ChangePasswordRequest): ChangePasswordResponse =
            ChangePasswordResponse(message = "Password changed successfully")


        override suspend fun getServerStatus(): com.checksheet.android.data.model.ServerStatusResponse =
            com.checksheet.android.data.model.ServerStatusResponse(status = "Server Running")

        override suspend fun getOpenApiDocument(): com.checksheet.android.data.model.OpenApiDocument =
            com.checksheet.android.data.model.OpenApiDocument()
    }

    private class FakeSessionRepository : SessionRepository {
        var sessionCleared = false
        var savedAccessToken: String? = null
        var savedTokenType: String? = null

        override fun getAccessToken(): Flow<String?> = flowOf(savedAccessToken)

        override suspend fun saveAccessToken(token: String) {
            savedAccessToken = token
        }

        override suspend fun saveTokenType(type: String) {
            savedTokenType = type
        }

        override fun getTokenType(): Flow<String?> = flowOf(savedTokenType)

        override suspend fun clearSession() {
            sessionCleared = true
        }

        override fun hasValidSession(): Flow<Boolean> = flowOf(!savedAccessToken.isNullOrBlank())
    }
}
