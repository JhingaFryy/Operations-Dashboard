package com.checksheet.android.ui.profile

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.Visibility
import androidx.compose.material.icons.filled.VisibilityOff
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.checksheet.android.theme.Spacing
import com.checksheet.android.ui.components.cinematic.railwayTextFieldColors

/**
 * Self-service Change Password dialog, reached from the Profile screen. A successful change
 * revokes every session for this account server-side (see ChangePasswordViewModel) - [onChanged]
 * is called once that happens so the caller can log the user out locally and return to Login,
 * matching what the server already did.
 */
@Composable
fun ChangePasswordDialog(
    onDismiss: () -> Unit,
    onChanged: () -> Unit,
    viewModel: ChangePasswordViewModel = hiltViewModel()
) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    var currentVisible by remember { mutableStateOf(false) }
    var newVisible by remember { mutableStateOf(false) }
    var confirmVisible by remember { mutableStateOf(false) }

    LaunchedEffect(state.success) {
        if (state.success) onChanged()
    }

    AlertDialog(
        onDismissRequest = {
            if (!state.isSubmitting) {
                viewModel.reset()
                onDismiss()
            }
        },
        title = { Text("Change Password") },
        text = {
            Column {
                if (state.errorMessage != null) {
                    Text(
                        text = state.errorMessage ?: "",
                        color = MaterialTheme.colorScheme.error,
                        style = MaterialTheme.typography.bodySmall,
                        modifier = Modifier.padding(bottom = Spacing.sm)
                    )
                }

                PasswordField(
                    label = "Current Password",
                    value = state.currentPassword,
                    onValueChange = viewModel::onCurrentPasswordChanged,
                    visible = currentVisible,
                    onToggleVisible = { currentVisible = !currentVisible },
                    enabled = !state.isSubmitting
                )
                PasswordField(
                    label = "New Password",
                    value = state.newPassword,
                    onValueChange = viewModel::onNewPasswordChanged,
                    visible = newVisible,
                    onToggleVisible = { newVisible = !newVisible },
                    enabled = !state.isSubmitting,
                    modifier = Modifier.padding(top = Spacing.sm)
                )
                PasswordField(
                    label = "Confirm New Password",
                    value = state.confirmPassword,
                    onValueChange = viewModel::onConfirmPasswordChanged,
                    visible = confirmVisible,
                    onToggleVisible = { confirmVisible = !confirmVisible },
                    enabled = !state.isSubmitting,
                    modifier = Modifier.padding(top = Spacing.sm)
                )
            }
        },
        confirmButton = {
            TextButton(onClick = viewModel::submit, enabled = !state.isSubmitting) {
                if (state.isSubmitting) {
                    CircularProgressIndicator(modifier = Modifier.size(18.dp), strokeWidth = 2.dp)
                } else {
                    Text("Change Password")
                }
            }
        },
        dismissButton = {
            TextButton(
                onClick = {
                    if (!state.isSubmitting) {
                        viewModel.reset()
                        onDismiss()
                    }
                },
                enabled = !state.isSubmitting
            ) {
                Text("Cancel")
            }
        }
    )
}

@Composable
private fun PasswordField(
    label: String,
    value: String,
    onValueChange: (String) -> Unit,
    visible: Boolean,
    onToggleVisible: () -> Unit,
    enabled: Boolean,
    modifier: Modifier = Modifier
) {
    OutlinedTextField(
        value = value,
        onValueChange = onValueChange,
        label = { Text(label) },
        leadingIcon = { Icon(Icons.Filled.Lock, contentDescription = null) },
        singleLine = true,
        enabled = enabled,
        shape = MaterialTheme.shapes.small,
        colors = railwayTextFieldColors(),
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
        visualTransformation = if (visible) VisualTransformation.None else PasswordVisualTransformation(),
        trailingIcon = {
            IconButton(onClick = onToggleVisible) {
                Icon(
                    imageVector = if (visible) Icons.Filled.VisibilityOff else Icons.Filled.Visibility,
                    contentDescription = if (visible) "Hide password" else "Show password"
                )
            }
        },
        modifier = modifier.fillMaxWidth()
    )
}
