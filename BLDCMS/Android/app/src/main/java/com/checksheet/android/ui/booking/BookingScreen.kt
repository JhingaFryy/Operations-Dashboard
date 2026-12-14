package com.checksheet.android.ui.booking

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import com.checksheet.android.data.model.BookingEquipmentNode
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.checksheet.android.domain.booking.StagedBooking
import com.checksheet.android.domain.booking.StagedBookingSyncState
import com.checksheet.android.theme.Spacing
import com.checksheet.android.ui.components.AppCard
import com.checksheet.android.ui.components.AppTopBar
import com.checksheet.android.ui.components.FormSection
import com.checksheet.android.ui.components.PrimaryActionButton
import com.checksheet.android.ui.components.SecondaryActionButton

/**
 * Bookings, opened from a Test Before / Test After checksheet only (ChecksheetScreen's
 * `state.isBookingEligible` gate - Minor Inspection and Major checksheets never link here).
 *
 * Shows the read-only checksheet context, the bookings staged against this checksheet's draft, an
 * Add action, and per unsent booking Edit / Remove. The editor captures the Operations Dashboard Log
 * Book booking data: Loco Master equipment (cascading dropdowns), defect type, remarks. Bookings
 * stay on the device and are sent when the checksheet is submitted. A SENT booking has no actions.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun BookingScreen(
    viewModel: BookingViewModel = hiltViewModel(),
    onNavigateBack: () -> Unit = {}
) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val snackbarHostState = remember { SnackbarHostState() }

    LaunchedEffect(state.message) {
        val message = state.message
        if (message != null) {
            snackbarHostState.showSnackbar(message)
            viewModel.onMessageShown()
        }
    }

    Scaffold(
        topBar = {
            AppTopBar(
                title = "Bookings (${state.stagedCount})",
                subtitle = listOfNotNull(state.locomotiveNumber, state.scheduleVariant)
                    .joinToString(" · ")
                    .takeIf { it.isNotBlank() },
                onNavigateBack = onNavigateBack,
            )
        },
        snackbarHost = { SnackbarHost(snackbarHostState) },
        bottomBar = {
            Surface(shadowElevation = 4.dp) {
                Row(
                    modifier = Modifier.fillMaxWidth().padding(Spacing.md),
                    horizontalArrangement = Arrangement.spacedBy(Spacing.sm)
                ) {
                    if (state.isEditorOpen) {
                        SecondaryActionButton(
                            text = "Cancel",
                            onClick = viewModel::closeEditor,
                            modifier = Modifier.weight(1f)
                        )
                        PrimaryActionButton(
                            // "Save on this device" - deliberately not "Submit"/"Send": this
                            // action reaches no server and the label must not imply that it does.
                            text = if (state.editingLocalBookingId != null) "Save Changes" else "Save on Device",
                            onClick = viewModel::saveStagedBooking,
                            loading = state.isSaving,
                            enabled = state.canSaveEditor,
                            modifier = Modifier.weight(1f)
                        )
                    } else {
                        SecondaryActionButton(
                            text = "Back to Checksheet",
                            onClick = onNavigateBack,
                            modifier = Modifier.weight(1f)
                        )
                        PrimaryActionButton(
                            text = "Add New Booking",
                            onClick = viewModel::openNewBookingEditor,
                            enabled = state.canStage,
                            modifier = Modifier.weight(1f)
                        )
                    }
                }
            }
        }
    ) { innerPadding ->
        LazyColumn(
            modifier = Modifier.fillMaxSize().padding(innerPadding),
            contentPadding = PaddingValues(Spacing.md),
            verticalArrangement = Arrangement.spacedBy(Spacing.md)
        ) {
            item(key = "context") {
                AppCard(modifier = Modifier.fillMaxWidth()) {
                    Column(modifier = Modifier.fillMaxWidth().padding(Spacing.md)) {
                        FormSection(
                            title = "Booking context",
                            caption = "Taken from the checksheet you came from - not entered by hand.",
                        )
                        Spacer(modifier = Modifier.height(Spacing.sm))
                        ContextRow("Locomotive", state.locomotiveNumber ?: state.locomotiveId?.toString())
                        ContextRow("Shed visit", state.shedVisitId?.toString())
                        ContextRow("Schedule", state.scheduleVariant)
                        ContextRow("Checksheet type", state.checksheetType)
                        // Derived automatically from the checksheet type - never picked here.
                        ContextRow("Booking source", state.bookingSource)
                    }
                }
            }

            if (state.isEditorOpen) {
                item(key = "editor") {
                    BookingEditor(state = state, viewModel = viewModel)
                }
            }

            item(key = "list-header") {
                FormSection(
                    title = "Staged bookings (${state.stagedCount})",
                    caption = if (state.stagedBookings.isEmpty()) {
                        "No bookings recorded for this checksheet yet."
                    } else {
                        "Kept on this device until the checksheet is submitted."
                    },
                )
            }

            items(state.stagedBookings, key = { it.localBookingId }) { booking ->
                StagedBookingCard(
                    booking = booking,
                    onEdit = { viewModel.editBooking(booking.localBookingId) },
                    onRemove = { viewModel.removeBooking(booking.localBookingId) },
                )
            }
        }
    }
}

@Composable
private fun StagedBookingCard(
    booking: StagedBooking,
    onEdit: () -> Unit,
    onRemove: () -> Unit,
) {
    AppCard(modifier = Modifier.fillMaxWidth()) {
        Column(modifier = Modifier.fillMaxWidth().padding(Spacing.md)) {
            Text(
                text = booking.equipmentDisplayName ?: "Equipment not chosen yet",
                style = MaterialTheme.typography.titleSmall,
            )
            Text(
                text = booking.defectType.ifBlank { "Defect type not chosen yet" },
                style = MaterialTheme.typography.labelLarge,
            )
            Spacer(modifier = Modifier.height(2.dp))
            Text(text = booking.remarks, style = MaterialTheme.typography.bodyMedium)
            Spacer(modifier = Modifier.height(Spacing.sm))
            Text(
                // The LOCAL sync state, labelled as such. Never displayed as, or alongside,
                // Operations Dashboard's OPEN/IN_PROGRESS/ATTENDED/REOPENED booking status.
                text = when (booking.syncState) {
                    StagedBookingSyncState.STAGED -> "Saved on this device - not sent yet"
                    StagedBookingSyncState.SENDING -> "Sending..."
                    StagedBookingSyncState.SENT -> "Sent to Operations Dashboard"
                    StagedBookingSyncState.FAILED -> "Not sent - still saved on this device"
                },
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            booking.lastSyncMessage?.let {
                Text(
                    text = it,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }

            // A SENT booking has been acknowledged by the backend and there is no post-send edit
            // path in any available contract, so it is deliberately rendered with no actions at all
            // rather than with disabled ones.
            if (booking.syncState.isEditable) {
                Row(horizontalArrangement = Arrangement.spacedBy(Spacing.sm)) {
                    TextButton(onClick = onEdit) { Text("Edit") }
                    TextButton(onClick = onRemove) { Text("Remove") }
                }
            }
        }
    }
}

@Composable
private fun ContextRow(label: String, value: String?) {
    Row(modifier = Modifier.fillMaxWidth().padding(vertical = 2.dp)) {
        Text(
            text = label,
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.weight(1f),
        )
        Text(
            text = value ?: "-",
            style = MaterialTheme.typography.bodyMedium,
            modifier = Modifier.weight(1f),
        )
    }
}


@Composable
private fun BookingEditor(state: BookingUiState, viewModel: BookingViewModel) {
    AppCard(modifier = Modifier.fillMaxWidth()) {
        Column(modifier = Modifier.fillMaxWidth().padding(Spacing.md)) {
            FormSection(
                title = if (state.editingLocalBookingId != null) "Edit booking" else "New booking",
                caption = "Saved on this device with the checksheet. Sent when the checksheet is submitted.",
            )
            // One line per failed list: a defect-type failure never hides equipment that did load, or
            // the other way round, and each says which list failed and why.
            listOfNotNull(state.defectTypesError, state.equipmentSearchError).forEach { error ->
                Spacer(modifier = Modifier.height(Spacing.xs))
                Text(error, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
            }

            // ---- Equipment (Loco Master), as cascading dropdowns ----
            Spacer(modifier = Modifier.height(Spacing.sm))
            Text("Equipment", style = MaterialTheme.typography.titleSmall)
            // Display-only breadcrumb. What is sent is the Loco Master node id of the deepest
            // selection below, never this text.
            Text(
                text = state.selectedEquipmentLabel ?: "Not selected - search below",
                style = MaterialTheme.typography.bodyMedium,
                color = if (state.selectedEquipmentLabel == null) {
                    MaterialTheme.colorScheme.onSurfaceVariant
                } else {
                    MaterialTheme.colorScheme.primary
                },
            )
            // One dropdown per level. A further level appears only when the node chosen above it
            // has children, so the form goes exactly as deep as the hierarchy does - and no
            // technology or family control is offered at all: the locomotive decides that.
            OutlinedTextField(
                value = state.equipmentQuery,
                onValueChange = viewModel::onEquipmentQueryChanged,
                label = { Text("Search equipment or subequipment") },
                supportingText = { Text("Enter at least 2 characters, then select a result.") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            if (state.equipmentSearching) {
                CircularProgressIndicator(modifier = Modifier.padding(Spacing.xs))
            }
            state.equipmentResults.forEach { node ->
                TextButton(onClick = { viewModel.onEquipmentSearchSelected(node) },
                    modifier = Modifier.fillMaxWidth()) {
                    Text(node.path.joinToString(" › ") { it.name }.ifBlank { node.name })
                }
            }
            if (state.equipmentQuery.trim().length >= 2 && !state.equipmentSearching &&
                state.equipmentSearchError == null && state.equipmentResults.isEmpty()) {
                Text("No matching equipment found.")
            }
            if (state.equipmentSearchError != null) {
                TextButton(onClick = { viewModel.onEquipmentQueryChanged(state.equipmentQuery) }) { Text("Retry search") }
            }

            // ---- Defect type ----
            Spacer(modifier = Modifier.height(Spacing.md))
            Text("Defect type", style = MaterialTheme.typography.titleSmall)
            var defectMenuOpen by remember { mutableStateOf(false) }
            Box {
                OutlinedButton(
                    onClick = { defectMenuOpen = true },
                    enabled = !state.defectTypesLoading && state.defectTypes.isNotEmpty(),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text(
                        when {
                            state.defectTypesLoading -> "Loading defect types..."
                            state.selectedDefectTypeName != null -> state.selectedDefectTypeName
                            else -> "Select defect type"
                        }
                    )
                }
                DropdownMenu(expanded = defectMenuOpen, onDismissRequest = { defectMenuOpen = false }) {
                    state.defectTypes.forEach { type ->
                        DropdownMenuItem(
                            text = { Text(type.name) },
                            onClick = {
                                viewModel.onDefectTypeSelected(type.id)
                                defectMenuOpen = false
                            },
                        )
                    }
                }
            }

            // ---- Remarks ----
            Spacer(modifier = Modifier.height(Spacing.md))
            OutlinedTextField(
                value = state.description,
                onValueChange = viewModel::onDescriptionChanged,
                label = { Text("Remarks") },
                placeholder = { Text("Describe the defect...") },
                minLines = 3,
                modifier = Modifier.fillMaxWidth(),
            )
        }
    }
}

@Composable
private fun EquipmentLevelDropdown(
    label: String,
    level: EquipmentLevel,
    onSelect: (BookingEquipmentNode) -> Unit,
) {
    var expanded by remember { mutableStateOf(false) }
    Spacer(modifier = Modifier.height(Spacing.xs))
    Text(label, style = MaterialTheme.typography.labelMedium)
    Box {
        OutlinedButton(
            onClick = { expanded = true },
            enabled = level.options.isNotEmpty(),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Text(level.selected?.name ?: if (level.options.isEmpty()) "No equipment listed" else "Select")
        }
        DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
            level.options.forEach { node ->
                DropdownMenuItem(
                    text = { Text(node.name) },
                    onClick = {
                        onSelect(node)
                        expanded = false
                    },
                )
            }
        }
    }
}
