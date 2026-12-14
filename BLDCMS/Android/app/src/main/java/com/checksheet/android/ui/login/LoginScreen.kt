package com.checksheet.android.ui.login

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Badge
import androidx.compose.material.icons.filled.ErrorOutline
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.Visibility
import androidx.compose.material.icons.filled.VisibilityOff
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.checksheet.android.theme.MinTouchTarget
import com.checksheet.android.theme.Spacing
import com.checksheet.android.ui.components.PrimaryActionButton
import com.checksheet.android.ui.components.ResponsiveContainer
import com.checksheet.android.ui.components.cinematic.GlowBackground
import com.checksheet.android.ui.components.cinematic.LogoReveal
import com.checksheet.android.ui.components.cinematic.railwayTextFieldColors

/**
 * Employee ID + password sign-in. The authentication contract is unchanged: [LoginViewModel.login]
 * calls POST /auth/login directly and there is no OTP step anywhere in this flow.
 *
 * The redesign is presentational only - a calmer, tool-like layout (no gradient-filled button, no
 * staged entrance animation), a password visibility toggle, a Login button that shows a spinner
 * and disables itself while the request is in flight, and the ViewModel's already-mapped error
 * message rendered as an inline banner rather than a raw exception string.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun LoginScreen(
    viewModel: LoginViewModel = hiltViewModel(),
    onLoginSuccess: () -> Unit
) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    var passwordVisible by rememberSaveable { mutableStateOf(false) }

    Box(modifier = Modifier.fillMaxSize()) {
        GlowBackground(modifier = Modifier.fillMaxSize())

        Scaffold(containerColor = androidx.compose.ui.graphics.Color.Transparent) { innerPadding ->
            ResponsiveContainer(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(innerPadding)
                    .verticalScroll(rememberScrollState())
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(Spacing.lg),
                    verticalArrangement = Arrangement.Center,
                    horizontalAlignment = Alignment.CenterHorizontally
                ) {
                    LoginBrandHeader()

                    Spacer(modifier = Modifier.height(Spacing.xl))

                    Surface(
                        modifier = Modifier.fillMaxWidth(),
                        shape = MaterialTheme.shapes.large,
                        color = MaterialTheme.colorScheme.surfaceContainer,
                        tonalElevation = 1.dp,
                    ) {
                        Column(modifier = Modifier.padding(Spacing.lg)) {
                            Text(
                                text = "Sign in",
                                style = MaterialTheme.typography.titleLarge,
                            )
                            Text(
                                text = "Use your railway employee ID and password.",
                                style = MaterialTheme.typography.bodyMedium,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )

                            Spacer(modifier = Modifier.height(Spacing.lg))

                            OutlinedTextField(
                                value = state.employeeId,
                                onValueChange = viewModel::onEmployeeIdChanged,
                                label = { Text("Employee ID") },
                                leadingIcon = { Icon(Icons.Filled.Badge, contentDescription = null) },
                                singleLine = true,
                                enabled = !state.isLoading,
                                isError = state.errorMessage != null,
                                shape = MaterialTheme.shapes.small,
                                colors = railwayTextFieldColors(),
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(bottom = Spacing.md)
                            )

                            OutlinedTextField(
                                value = state.password,
                                onValueChange = viewModel::onPasswordChanged,
                                label = { Text("Password") },
                                leadingIcon = { Icon(Icons.Filled.Lock, contentDescription = null) },
                                singleLine = true,
                                enabled = !state.isLoading,
                                isError = state.errorMessage != null,
                                shape = MaterialTheme.shapes.small,
                                colors = railwayTextFieldColors(),
                                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                                visualTransformation = if (passwordVisible) VisualTransformation.None else PasswordVisualTransformation(),
                                trailingIcon = {
                                    IconButton(
                                        onClick = { passwordVisible = !passwordVisible },
                                        modifier = Modifier.size(MinTouchTarget),
                                    ) {
                                        Icon(
                                            imageVector = if (passwordVisible) Icons.Filled.VisibilityOff else Icons.Filled.Visibility,
                                            contentDescription = if (passwordVisible) "Hide password" else "Show password"
                                        )
                                    }
                                },
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(bottom = Spacing.lg)
                            )

                            PrimaryActionButton(
                                text = if (state.isLoading) "Signing in…" else "Login",
                                onClick = { viewModel.login() },
                                enabled = !state.isLoading,
                                loading = state.isLoading,
                                modifier = Modifier.fillMaxWidth(),
                            )
                        }
                    }

                    AnimatedVisibility(visible = state.errorMessage != null, enter = fadeIn(), exit = fadeOut()) {
                        LoginErrorBanner(message = state.errorMessage ?: "")
                    }
                }
            }
        }
    }

    LaunchedEffect(state.loginSuccess) {
        if (state.loginSuccess) {
            onLoginSuccess()
        }
    }
}

@Composable
private fun LoginBrandHeader() {
    LogoReveal(
        logoSize = 92.dp,
        playShineSweep = false,
        playPulse = false,
    )
    Spacer(modifier = Modifier.height(Spacing.sm))
    Text(
        text = "BL-DCMS",
        style = MaterialTheme.typography.headlineMedium,
        fontWeight = FontWeight.Bold,
        textAlign = TextAlign.Center,
    )
    Text(
        text = "Railway Digital Checksheet Management System",
        style = MaterialTheme.typography.bodyMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        textAlign = TextAlign.Center,
        modifier = Modifier.padding(top = Spacing.xs)
    )
}

@Composable
private fun LoginErrorBanner(message: String) {
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .padding(top = Spacing.md),
        shape = MaterialTheme.shapes.medium,
        color = MaterialTheme.colorScheme.errorContainer,
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(Spacing.md),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                imageVector = Icons.Filled.ErrorOutline,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.onErrorContainer,
                modifier = Modifier.size(20.dp),
            )
            Spacer(modifier = Modifier.width(Spacing.sm))
            Text(
                text = message,
                color = MaterialTheme.colorScheme.onErrorContainer,
                style = MaterialTheme.typography.bodyMedium,
            )
        }
    }
}
