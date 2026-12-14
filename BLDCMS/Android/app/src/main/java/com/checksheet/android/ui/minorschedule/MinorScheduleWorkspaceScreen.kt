package com.checksheet.android.ui.minorschedule

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Block
import androidx.compose.material.icons.filled.Build
import androidx.compose.material.icons.filled.FactCheck
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.Speed
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ListItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.checksheet.android.domain.workflow.InspectionEntry
import com.checksheet.android.domain.workflow.MinorScheduleWorkItem
import com.checksheet.android.domain.workflow.SlotSelection
import com.checksheet.android.domain.workflow.WorkItemState
import com.checksheet.android.domain.workflow.WorkflowStageType
import com.checksheet.android.domain.workflow.typeSelectorTitle
import com.checksheet.android.theme.Spacing
import com.checksheet.android.ui.components.AppTopBar
import com.checksheet.android.ui.components.ChecksheetCard
import com.checksheet.android.ui.components.EmptyState
import com.checksheet.android.ui.components.ErrorState
import com.checksheet.android.ui.components.LoadingState
import com.checksheet.android.ui.components.LocoContextCard
import com.checksheet.android.ui.components.StageCard

/**
 * Checksheet work queue for one locomotive's active shed visit: a persistent locomotive context
 * header, then whichever of Test Before / Schedule Inspection / Test After the server actually
 * returned for this technician (see [MinorScheduleViewModel]). Tapping an item navigates to
 * [onOpenChecksheet] with everything the reused checksheet-fill screen
 * (com.checksheet.android.ui.checksheet.ChecksheetScreen) needs to either reopen an existing
 * DRAFT/REJECTED row, view a read-only SUBMITTED/UNDER_REVIEW/APPROVED one, or create a new one.
 *
 * This file is presentation only. Availability, locking and per-item state all come from GET
 * /shed-visits/{id}/checksheet-work via [MinorScheduleViewModel] - in particular the Test After
 * lock reason is rendered verbatim from `MinorScheduleWorkItem.lockedReason`, never re-worded or
 * recomputed here. Five states are kept visually distinct, never collapsed into one generic error:
 * loading, network/HTTP failure, not-authorized (403), not-configured-yet, and configured-but-no-
 * work-assigned.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MinorScheduleWorkspaceScreen(
    viewModel: MinorScheduleViewModel = hiltViewModel(),
    onNavigateBack: () -> Unit = {},
    onOpenChecksheet: (MinorScheduleWorkItem) -> Unit = {}
) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()

    // Checksheet work is SHARED: once any technician submits a requirement for this shed visit it
    // stops being work for everyone, and a rejected one comes back. This screen is long-lived (it
    // stays in the back stack while a checksheet is filled), so it re-asks the server every time
    // it is resumed - returning from a submitted checksheet, or from anywhere else - instead of
    // rendering whatever the list looked like when it was first opened. The server is the only
    // authority for what is still actionable; nothing is filtered locally.
    LifecycleResumeEffect(Unit) {
        viewModel.refresh()
        onPauseOrDispose { }
    }

    Scaffold(
        topBar = {
            AppTopBar(
                title = "Checksheet Work",
                subtitle = listOfNotNull(state.locomotiveNumber, state.scheduleVariant)
                    .joinToString(" · ")
                    .takeIf { it.isNotBlank() },
                onNavigateBack = onNavigateBack,
            )
        }
    ) { innerPadding ->
        when {
            state.isLoading -> LoadingState(
                modifier = Modifier.padding(innerPadding).padding(Spacing.md),
                message = "Loading this locomotive's checksheet work…",
                rows = 4,
            )

            // Network/HTTP failure reaching the endpoint - distinct from every state below.
            state.errorMessage != null -> ErrorState(
                message = state.errorMessage ?: "Unable to load checksheet work.",
                onRetry = viewModel::retry,
                modifier = Modifier.fillMaxSize().padding(innerPadding)
            )

            // HTTP 403 - the backend, not this screen, decided the technician isn't authorized.
            state.forbiddenMessage != null -> EmptyState(
                message = state.forbiddenMessage ?: "You are not authorized to fill checksheets for this work.",
                icon = Icons.Filled.Block,
                modifier = Modifier.fillMaxSize().padding(innerPadding)
            )

            // configured=false - an honest "not configured yet" signal, never an empty work list.
            !state.configured -> EmptyState(
                message = state.notConfiguredMessage
                    ?: "Checksheets for this schedule are not configured yet.",
                icon = Icons.Filled.Info,
                modifier = Modifier.fillMaxSize().padding(innerPadding)
            )

            // configured=true, request succeeded, but nothing was returned for this technician's
            // own section on this visit.
            state.hasNoAssignedWork -> EmptyState(
                message = "No checksheets are assigned to your section for this locomotive.",
                icon = Icons.Filled.Info,
                modifier = Modifier.fillMaxSize().padding(innerPadding)
            )

            else -> LazyColumn(
                modifier = Modifier.fillMaxSize().padding(innerPadding),
                contentPadding = PaddingValues(Spacing.md),
                verticalArrangement = Arrangement.spacedBy(Spacing.md)
            ) {
                item(key = "loco-context") {
                    LocoContextCard(
                        locomotiveNumber = state.locomotiveNumber,
                        locomotiveType = state.locomotiveType,
                        scheduleVariant = state.scheduleVariant,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }

                stageItem(
                    stageKey = WorkflowStageType.TEST_BEFORE,
                    title = "Test Before",
                    icon = Icons.Filled.Speed,
                    items = state.itemsFor(WorkflowStageType.TEST_BEFORE),
                    onOpenChecksheet = onOpenChecksheet,
                    hasLocalDraft = { state.hasLocalDraft(WorkflowStageType.TEST_BEFORE, it) },
                )
                inspectionStageItem(
                    entries = state.inspectionEntries,
                    onOpenChecksheet = onOpenChecksheet,
                    onSelectType = viewModel::openTypeSelector,
                    onDiscardAndChangeType = viewModel::requestDiscardAndChangeType,
                    hasLocalDraft = { state.hasLocalDraft(WorkflowStageType.SCHEDULE_INSPECTION, it) },
                )
                stageItem(
                    stageKey = WorkflowStageType.TEST_AFTER,
                    title = "Test After",
                    icon = Icons.Filled.FactCheck,
                    items = state.itemsFor(WorkflowStageType.TEST_AFTER),
                    onOpenChecksheet = onOpenChecksheet,
                    hasLocalDraft = { state.hasLocalDraft(WorkflowStageType.TEST_AFTER, it) },
                )
            }
        }

        state.performaSlot(state.typeSelectorSlotId)?.let { slot ->
            TypeSelectorDialog(
                slot = slot,
                onSelect = { option ->
                    viewModel.dismissTypeSelector()
                    onOpenChecksheet(option)
                },
                onDismiss = viewModel::dismissTypeSelector,
            )
        }
        state.performaSlot(state.discardConfirmSlotId)?.let { slot ->
            DiscardDraftAndChangeTypeDialog(
                slot = slot,
                onConfirm = viewModel::confirmDiscardAndChangeType,
                onDismiss = viewModel::cancelDiscardAndChangeType,
            )
        }
    }
}

/**
 * The Schedule Inspection stage. Ordinary items render exactly as before; the alternative performas
 * of one physical slot (the seven pantograph types of "Pantograph PT-1") render as ONE card:
 *  - nothing started      -> "Pantograph PT-1 · Select Pantograph Type", tap opens the type selector;
 *  - local draft (unsent) -> "Pantograph PT-1 · <type>", tap resumes it; "Discard draft and change
 *                            type" is the only way to pick another type;
 *  - server checksheet    -> "Pantograph PT-1 · <type>", tap opens it; the type is fixed.
 */
private fun LazyListScope.inspectionStageItem(
    entries: List<InspectionEntry>,
    onOpenChecksheet: (MinorScheduleWorkItem) -> Unit,
    onSelectType: (slotId: Int) -> Unit,
    onDiscardAndChangeType: (slotId: Int) -> Unit,
    hasLocalDraft: (templateId: Int) -> Boolean,
) {
    item(key = "${WorkflowStageType.SCHEDULE_INSPECTION}-stage") {
        val states = entries.map {
            when (it) {
                is InspectionEntry.Single -> it.item.state
                is InspectionEntry.PerformaSlot -> it.state
            }
        }
        val allLocked = states.isNotEmpty() && states.all { it == WorkItemState.LOCKED }
        StageCard(
            title = "Schedule Inspection",
            icon = Icons.Filled.Build,
            itemStates = states,
            lockedReason = if (allLocked) {
                entries.filterIsInstance<InspectionEntry.Single>().firstNotNullOfOrNull { it.item.lockedReason }
            } else null,
            modifier = Modifier.fillMaxWidth(),
        ) {
            entries.forEach { entry ->
                when (entry) {
                    is InspectionEntry.Single -> ChecksheetCard(
                        title = entry.item.templateName,
                        state = entry.item.state,
                        isRequired = entry.item.isRequired,
                        rejectionReason = entry.item.rejectionReason,
                        lockedReason = if (allLocked) null else entry.item.lockedReason,
                        hasLocalDraft = hasLocalDraft(entry.item.templateId),
                        onClick = if (entry.item.state == WorkItemState.LOCKED) null else {
                            { onOpenChecksheet(entry.item) }
                        },
                        modifier = Modifier.fillMaxWidth(),
                    )

                    is InspectionEntry.PerformaSlot -> {
                        val chosen = entry.selectedItem
                        ChecksheetCard(
                            title = "${entry.label} · " +
                                (chosen?.performaVariant ?: typeSelectorTitle(entry.label)),
                            state = entry.state,
                            isRequired = entry.options.first().isRequired,
                            hasLocalDraft = entry.selection is SlotSelection.LocalDraft,
                            onClick = when {
                                entry.state == WorkItemState.LOCKED -> null
                                chosen != null -> { { onOpenChecksheet(chosen) } }
                                else -> { { onSelectType(entry.slotId) } }
                            },
                            modifier = Modifier.fillMaxWidth(),
                        )
                        if (entry.canChangeType) {
                            TextButton(onClick = { onDiscardAndChangeType(entry.slotId) }) {
                                Text("Discard draft and change type")
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun TypeSelectorDialog(
    slot: InspectionEntry.PerformaSlot,
    onSelect: (MinorScheduleWorkItem) -> Unit,
    onDismiss: () -> Unit,
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(typeSelectorTitle(slot.label)) },
        text = {
            Column(modifier = Modifier.verticalScroll(rememberScrollState())) {
                Text(slot.label)
                slot.options.forEach { option ->
                    ListItem(
                        headlineContent = { Text(option.performaVariant ?: option.templateName) },
                        modifier = Modifier.fillMaxWidth().clickable { onSelect(option) },
                    )
                }
            }
        },
        confirmButton = {},
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}

@Composable
private fun DiscardDraftAndChangeTypeDialog(
    slot: InspectionEntry.PerformaSlot,
    onConfirm: () -> Unit,
    onDismiss: () -> Unit,
) {
    val current = slot.selectedItem?.performaVariant ?: "the current type"
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Discard draft and change type?") },
        text = {
            Text(
                "The answers saved on this device for ${slot.label} ($current) will be deleted. " +
                    "This cannot be undone. You will then choose the pantograph type again."
            )
        },
        confirmButton = { TextButton(onClick = onConfirm) { Text("Discard draft") } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Keep draft") } },
    )
}

private fun LazyListScope.stageItem(
    stageKey: String,
    title: String,
    icon: ImageVector,
    items: List<MinorScheduleWorkItem>,
    onOpenChecksheet: (MinorScheduleWorkItem) -> Unit,
    hasLocalDraft: (templateId: Int) -> Boolean = { false },
) {
    item(key = "$stageKey-stage") {
        val allLocked = items.isNotEmpty() && items.all { it.state == WorkItemState.LOCKED }
        StageCard(
            title = title,
            icon = icon,
            itemStates = items.map { it.state },
            // Purely presentational roll-up: when every item in this stage is locked they all
            // carry the same reason, so it reads once at the top of the stage instead of being
            // repeated on every row. The reason string itself is the ViewModel's, unchanged.
            lockedReason = if (allLocked) items.firstNotNullOfOrNull { it.lockedReason } else null,
            modifier = Modifier.fillMaxWidth(),
        ) {
            items.forEach { workItem ->
                ChecksheetCard(
                    title = workItem.templateName,
                    state = workItem.state,
                    isRequired = workItem.isRequired,
                    rejectionReason = workItem.rejectionReason,
                    // Already shown once at stage level when the whole stage is locked.
                    lockedReason = if (allLocked) null else workItem.lockedReason,
                    hasLocalDraft = hasLocalDraft(workItem.templateId),
                    onClick = if (workItem.state == WorkItemState.LOCKED) {
                        null
                    } else {
                        { onOpenChecksheet(workItem) }
                    },
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }
    }
}
