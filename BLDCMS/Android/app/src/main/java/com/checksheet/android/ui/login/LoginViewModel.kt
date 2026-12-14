package com.checksheet.android.ui.login

import android.content.Context
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.checksheet.android.data.model.LoginRequest
import com.checksheet.android.domain.repository.AuthRepository
import com.checksheet.android.domain.repository.SessionRepository
import com.checksheet.android.util.AppLogger
import com.checksheet.android.util.DeviceDataClearer
import com.checksheet.android.util.DeviceInfoProvider
import com.checksheet.android.util.mapApiError
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import retrofit2.HttpException
import java.io.IOException
import javax.inject.Inject

data class LoginUiState(
    val employeeId: String = "",
    val password: String = "",
    val isLoading: Boolean = false,
    val errorMessage: String? = null,
    val loginSuccess: Boolean = false
)

/**
 * Plain employee ID + password login - authenticates directly against POST /auth/login
 * (backend/app/api/auth.py, app.services.auth_service.dashboard_login) and, on success, stores
 * the JWT and loads the user's profile before signaling [LoginUiState.loginSuccess]. There is no
 * OTP step anywhere in this flow: the backend contract this app now uses issues a token
 * immediately from a valid employee ID/password pair, exactly like the Dashboard's own login.
 */
@HiltViewModel
class LoginViewModel @Inject constructor(
    private val authRepository: AuthRepository,
    private val sessionRepository: SessionRepository,
    private val deviceDataClearer: DeviceDataClearer,
    @ApplicationContext private val appContext: Context
) : ViewModel() {

    private val _uiState = MutableStateFlow(LoginUiState())
    val uiState: StateFlow<LoginUiState> = _uiState.asStateFlow()

    fun onEmployeeIdChanged(value: String) {
        _uiState.value = _uiState.value.copy(employeeId = value, errorMessage = null)
    }

    fun onPasswordChanged(value: String) {
        _uiState.value = _uiState.value.copy(password = value, errorMessage = null)
    }

    fun login() {
        if (_uiState.value.isLoading) return

        val employeeId = _uiState.value.employeeId.trim()
        val password = _uiState.value.password

        if (employeeId.isEmpty() || password.isEmpty()) {
            _uiState.value = _uiState.value.copy(errorMessage = "Employee ID and password are required")
            return
        }

        viewModelScope.launch {
            _uiState.value = _uiState.value.copy(isLoading = true, errorMessage = null)
            AppLogger.d("LoginViewModel", "POST /auth/login Employee ID: $employeeId")

            try {
                val token = authRepository.login(
                    LoginRequest(
                        employeeId = employeeId,
                        password = password,
                        deviceType = "ANDROID",
                        deviceId = DeviceInfoProvider.deviceId(appContext),
                        manufacturer = DeviceInfoProvider.manufacturer(),
                        deviceModel = DeviceInfoProvider.deviceModel(),
                        osVersion = DeviceInfoProvider.osVersion(),
                        appVersion = DeviceInfoProvider.appVersion(appContext),
                        batteryLevel = DeviceInfoProvider.batteryLevel(appContext),
                        networkType = DeviceInfoProvider.networkType(appContext),
                        storageFreeMb = DeviceInfoProvider.storageFreeMb(appContext),
                        storageTotalMb = DeviceInfoProvider.storageTotalMb(appContext)
                    )
                )

                sessionRepository.saveAccessToken(token.accessToken)
                sessionRepository.saveTokenType(token.tokenType)
                AppLogger.d("LoginViewModel", "JWT saved to session repository")

                val profile = authRepository.getUserProfile()

                // Module 44: a System Administration CLI operator queued a disclosed app-data
                // clear for this device (e.g. reported lost/stolen) - execute it now, before this
                // login is allowed to proceed, and stay on Login rather than routing to Home. See
                // util/DeviceDataClearer.kt for exactly what is (and is never) touched.
                if (profile.pendingAdminCommand == "CLEAR_APP_DATA") {
                    AppLogger.d("LoginViewModel", "Executing pending admin command: CLEAR_APP_DATA")
                    deviceDataClearer.clearAll(appContext)
                    _uiState.value = _uiState.value.copy(
                        isLoading = false,
                        loginSuccess = false,
                        errorMessage = "Your organization's IT administrator has cleared this device's " +
                            "app data for security reasons. Please log in again."
                    )
                    return@launch
                }

                if (profile.role == "Admin" || profile.role == "Supervisor") {
                    // This app is Technician-only - Admins and Supervisors use the Dashboard. No
                    // session is kept for them here.
                    AppLogger.d("LoginViewModel", "Login rejected - restricted role ${profile.role}")
                    sessionRepository.clearSession()
                    _uiState.value = _uiState.value.copy(
                        isLoading = false,
                        loginSuccess = false,
                        errorMessage = "Application access is restricted to Technicians. Please use the Dashboard instead."
                    )
                    return@launch
                }

                _uiState.value = _uiState.value.copy(
                    isLoading = false,
                    loginSuccess = true,
                    errorMessage = null
                )
            } catch (e: HttpException) {
                val message = mapApiError(
                    e,
                    overrides = mapOf(
                        401 to "Invalid Employee ID or Password",
                        429 to "Too many attempts. Please wait before trying again.",
                        500 to "Server error. Please try again later."
                    )
                )
                AppLogger.e("LoginViewModel", "HTTP ${e.code()} ${e.message()}")
                _uiState.value = _uiState.value.copy(isLoading = false, errorMessage = message)
            } catch (e: IOException) {
                AppLogger.e("LoginViewModel", "IOException ${e.message}")
                _uiState.value = _uiState.value.copy(isLoading = false, errorMessage = "Cannot connect to server.")
            } catch (e: Exception) {
                // Anything that isn't a clean HTTP error response or a connectivity failure -
                // most commonly a response body that failed to parse. mapApiError distinguishes
                // that specific case (SerializationException -> "Unexpected response from the
                // server.") rather than leaving every other unrelated exception type opaque.
                AppLogger.e("LoginViewModel", "Unexpected exception: ${e::class.simpleName} - ${e.message}", e)
                _uiState.value = _uiState.value.copy(
                    isLoading = false,
                    errorMessage = mapApiError(e, defaultMessage = "Request failed. Please try again.")
                )
            }
        }
    }
}
