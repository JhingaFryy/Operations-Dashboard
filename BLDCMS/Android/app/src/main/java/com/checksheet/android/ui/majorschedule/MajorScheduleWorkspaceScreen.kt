package com.checksheet.android.ui.majorschedule

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Block
import androidx.compose.material.icons.filled.Build
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Scaffold
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.checksheet.android.data.model.MajorEquipmentChoiceItem
import com.checksheet.android.data.model.MajorEquipmentTemplateItem
import com.checksheet.android.domain.workflow.WorkItemState
import com.checksheet.android.domain.workflow.deriveWorkItemState
import com.checksheet.android.theme.Spacing
import com.checksheet.android.ui.components.AppTopBar
import com.checksheet.android.ui.components.ChecksheetCard
import com.checksheet.android.ui.components.EmptyState
import com.checksheet.android.ui.components.ErrorState
import com.checksheet.android.ui.components.LoadingState
import com.checksheet.android.ui.components.LocoContextCard
import com.checksheet.android.ui.components.StageCard

/**
 * One Major (IOH/TOH) work item the technician tapped, carrying everything
 * [com.checksheet.android.MainActivity]'s nav graph needs to open the reused dynamic
 * ChecksheetScreen for it - see task brief item 9. [sectionId]/[scheduleVariant] are echoed from
 * [MajorScheduleUiState] (the response carries exactly one technician section and one
 * schedule_variant for the whole visit; the per-item DTOs themselves have no section_id) so
 * MainActivity's nav-graph callback - which has no access to this screen's ViewModel state - can
 * build the checksheet route from this single object. `shedVisitId` is NOT included here for the
 * same reason Minor's own callback omits it: MainActivity already has it as a path argument on the
 * "major-schedule/{locomotiveId}/{shedVisitId}" route it is inside.
 */
data class MajorWorkQueueSelection(
    val templateId: Int,
    val equipmentId: Int?,
    val maintenanceType: String?,
    val sectionId: Int?,
    val scheduleVariant: String?,
    val existingChecksheetId: Int? = null
)

/**
 * MAJOR (IOH/TOH) checksheet work queue for one locomotive's active shed visit: a persistent
 * locomotive context header, then whichever of Pattern A (equipment items), Pattern B (a single
 * direct checksheet) or Pattern C (equipment with a maintenance-type choice) the server actually
 * returned - see [MajorScheduleViewModel]. This is a SEPARATE screen from
 * [com.checksheet.android.ui.minorschedule.MinorScheduleWorkspaceScreen] (task brief item 2: MAJOR
 * is never routed through the Minor workflow and never given fake TB/SI/TA stages), but reuses the
 * same presentation components (LocoContextCard/StageCard/ChecksheetCard/Loading/Error/Empty
 * states) rather than inventing new ones.
 *
 * All decisions - which equipment/templates apply, whether the section has any Major capability at
 * all - come from the server; this file is presentation only, and no equipment is ever queried or
 * filtered locally (task brief item 4).
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MajorScheduleWorkspaceScreen(
    viewModel: MajorScheduleViewModel = hiltViewModel(),
    onNavigateBack: () -> Unit = {},
    onOpenChecksheet: (MajorWorkQueueSelection) -> Unit = {}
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
                rows = 3,
            )

            // Network/HTTP failure reaching the endpoint - distinct from every state below.
            state.errorMessage != null -> ErrorState(
                message = state.errorMessage ?: "Unable to load checksheet work.",
                onRetry = viewModel::retry,
                modifier = Modifier.fillMaxSize().padding(innerPadding)
            )

            // HTTP 403 - the backend, not this screen, decided the technician isn't authorized.
            // Never inferred or expanded to show another section's work (task brief item 13).
            state.forbiddenMessage != null -> EmptyState(
                message = state.forbiddenMessage ?: "You are not authorized to fill this checksheet.",
                icon = Icons.Filled.Block,
                modifier = Modifier.fillMaxSize().padding(innerPadding)
            )

            // configured=false - covers both "no checksheet domain model for this schedule at all"
            // and major_status=NO_CAPABILITY (the backend's own docstring folds NO_CAPABILITY into
            // `configured=false` - see ChecksheetWorkResponse). An honest "not configured/not
            // supported here" signal, never an empty work list read as success.
            !state.configured -> EmptyState(
                message = state.message ?: "Checksheets for this schedule are not configured yet.",
                icon = Icons.Filled.Info,
                modifier = Modifier.fillMaxSize().padding(innerPadding)
            )

            // major_status=AMBIGUOUS_CONFIGURATION - a data problem, deliberately never silently
            // resolved. Distinct icon/tone from the plain "not configured" state above.
            state.isAmbiguous -> EmptyState(
                message = state.message ?: "This section's Major checksheet configuration is ambiguous. Contact your supervisor.",
                icon = Icons.Filled.Warning,
                modifier = Modifier.fillMaxSize().padding(innerPadding)
            )

            // major_status=NOT_CONFIGURED - the section has a Major capability model, but nothing
            // resolves for this locomotive's technology today.
            state.isNotConfiguredForTechnology -> EmptyState(
                message = state.message ?: "No Major checksheet work is configured for this locomotive's technology.",
                icon = Icons.Filled.Info,
                modifier = Modifier.fillMaxSize().padding(innerPadding)
            )

            // Defensive only (see MajorScheduleUiState.isUnexpectedlyEmpty's own doc): configured,
            // not NOT_CONFIGURED/AMBIGUOUS, yet nothing to render. Never a blank list read as
            // success.
            state.isUnexpectedlyEmpty -> EmptyState(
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
                        scheduleFamilyLabel = "Major Schedule",
                        modifier = Modifier.fillMaxWidth(),
                    )
                }

                // Pattern B: shown immediately, no equipment page, no equipment chooser - see task
                // brief item 5. Rendered as a single standalone card rather than wrapped in a
                // StageCard grouping, so it can never read like "pick one of several".
                state.directItem?.let { direct ->
                    item(key = "direct-${direct.templateId}") {
                        ChecksheetCard(
                            title = direct.templateName,
                            state = deriveWorkItemState(direct.existingStatus),
                            hasLocalDraft = state.hasLocalDraft(direct.templateId, null, null),
                            onClick = {
                                onOpenChecksheet(
                                    MajorWorkQueueSelection(
                                        templateId = direct.templateId,
                                        equipmentId = null,
                                        maintenanceType = null,
                                        sectionId = state.sectionId,
                                        scheduleVariant = state.scheduleVariant,
                                        existingChecksheetId = direct.existingChecksheetId
                                    )
                                )
                            },
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                }

                // Pattern A: only backend-returned equipment items are ever rendered - no local
                // section filtering, no querying "all equipment" and filtering client-side (task
                // brief item 4).
                if (state.equipmentItems.isNotEmpty()) {
                    item(key = "pattern-a-stage") {
                        StageCard(
                            title = "Equipment Checksheets",
                            icon = Icons.Filled.Build,
                            itemStates = state.equipmentItems.map { WorkItemState.AVAILABLE },
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            state.equipmentItems.forEach { item -> EquipmentTemplateRow(item, state, onOpenChecksheet) }
                        }
                    }
                }

                // Pattern C: equipment + its explicit maintenance-type choices - never collapsed to
                // one, never hardcoded to a particular equipment/template id (task brief item 6).
                items(state.choiceItems, key = { "pattern-c-${it.equipmentId}" }) { choiceItem ->
                    EquipmentChoiceStage(choiceItem, state, onOpenChecksheet)
                }
            }
        }
    }
}

@Composable
private fun EquipmentTemplateRow(
    item: MajorEquipmentTemplateItem,
    state: MajorScheduleUiState,
    onOpenChecksheet: (MajorWorkQueueSelection) -> Unit,
) {
    // Equipment name is shown only when the backend actually provided one - never "Equipment: null".
    val title = item.equipmentName?.let { "$it — ${item.templateName}" } ?: item.templateName
    ChecksheetCard(
        title = title,
        state = deriveWorkItemState(item.existingStatus),
        hasLocalDraft = state.hasLocalDraft(item.templateId, item.equipmentId, item.maintenanceType),
        onClick = {
            onOpenChecksheet(
                MajorWorkQueueSelection(
                    templateId = item.templateId,
                    equipmentId = item.equipmentId,
                    maintenanceType = item.maintenanceType,
                    sectionId = state.sectionId,
                    scheduleVariant = state.scheduleVariant,
                                        existingChecksheetId = item.existingChecksheetId
                )
            )
        },
        modifier = Modifier.fillMaxWidth(),
    )
}

@Composable
private fun EquipmentChoiceStage(
    choiceItem: MajorEquipmentChoiceItem,
    state: MajorScheduleUiState,
    onOpenChecksheet: (MajorWorkQueueSelection) -> Unit,
) {
    StageCard(
        title = choiceItem.equipmentName ?: "Equipment",
        icon = Icons.Filled.Build,
        itemStates = choiceItem.choices.map { deriveWorkItemState(it.existingStatus) },
        modifier = Modifier.fillMaxWidth(),
    ) {
        choiceItem.choices.forEach { choice ->
            // The label is driven entirely by the response's own template_name/maintenance_type -
            // never a hardcoded "Overhauling"/"GC" string keyed off an equipment or template id
            // (task brief item 6).
            val title = choice.maintenanceType?.let { "${choice.templateName} ($it)" } ?: choice.templateName
            ChecksheetCard(
                title = title,
                state = deriveWorkItemState(choice.existingStatus),
                hasLocalDraft = state.hasLocalDraft(choice.templateId, choiceItem.equipmentId, choice.maintenanceType),
                onClick = {
                    onOpenChecksheet(
                        MajorWorkQueueSelection(
                            templateId = choice.templateId,
                            equipmentId = choiceItem.equipmentId,
                            maintenanceType = choice.maintenanceType,
                            sectionId = state.sectionId,
                            scheduleVariant = state.scheduleVariant,
                                        existingChecksheetId = choice.existingChecksheetId
                        )
                    )
                },
                modifier = Modifier.fillMaxWidth(),
            )
        }
    }
}
