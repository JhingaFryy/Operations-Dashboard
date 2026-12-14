package com.checksheet.android.ui.schedule

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material.icons.filled.DirectionsRailway
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.checksheet.android.data.model.ActiveShedVisit
import com.checksheet.android.theme.MinTouchTarget
import com.checksheet.android.theme.Spacing
import com.checksheet.android.ui.components.AppCard
import com.checksheet.android.ui.components.AppTopBar
import com.checksheet.android.ui.components.EmptyState
import com.checksheet.android.ui.components.ErrorState
import com.checksheet.android.ui.components.LoadingState

/**
 * Active Shed Locomotives: the single entry point into the checksheet work queue
 * ([com.checksheet.android.ui.minorschedule.MinorScheduleWorkspaceScreen]). Lists every active shed
 * visit GET /shed-visits/active actually returns, for every schedule family/section - no free-form
 * loco number entry, no fallback to the master locomotive list, no manual work-type/schedule
 * picker. Which checksheets (if any) a selected visit's work queue produces is decided entirely by
 * the server once a visit is picked - this screen never pre-filters visits by section or schedule
 * family (task brief items 4/16 - Android must not reconstruct section authorization).
 *
 * Loading / Empty / Error are three visually distinct states drawn from the shared state
 * components, matching the three branches of [ScheduleSelectionUiState] - "there are genuinely no
 * active locomotives" can never look like "the request failed" (task brief item 6).
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ScheduleSelectionScreen(
    viewModel: ScheduleSelectionViewModel = hiltViewModel(),
    onNavigateBack: () -> Unit = {},
    onOpenMinorSchedule: (MinorScheduleNavArgs) -> Unit = {},
    onOpenMajorSchedule: (MajorScheduleNavArgs) -> Unit = {}
) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val navigationEvent by viewModel.navigationEvent.collectAsStateWithLifecycle()
    val majorNavigationEvent by viewModel.majorNavigationEvent.collectAsStateWithLifecycle()
    val selectionError by viewModel.selectionError.collectAsStateWithLifecycle()
    val snackbarHostState = remember { SnackbarHostState() }

    LaunchedEffect(navigationEvent) {
        navigationEvent?.let {
            onOpenMinorSchedule(it)
            viewModel.consumeNavigationEvent()
        }
    }

    LaunchedEffect(majorNavigationEvent) {
        majorNavigationEvent?.let {
            onOpenMajorSchedule(it)
            viewModel.consumeMajorNavigationEvent()
        }
    }

    LaunchedEffect(selectionError) {
        selectionError?.let { message ->
            snackbarHostState.showSnackbar(message)
            viewModel.consumeSelectionError()
        }
    }

    Scaffold(
        topBar = {
            AppTopBar(
                title = "Active Shed Locomotives",
                subtitle = "Select a locomotive to see your checksheet work",
                onNavigateBack = onNavigateBack,
            )
        },
        snackbarHost = { SnackbarHost(snackbarHostState) }
    ) { innerPadding ->
        when (val current = state) {
            is ScheduleSelectionUiState.Loading -> LoadingState(
                modifier = Modifier.padding(innerPadding).padding(Spacing.md),
                message = "Loading locomotives currently in shed…",
                rows = 4,
            )

            is ScheduleSelectionUiState.Error -> ErrorState(
                message = current.message,
                onRetry = viewModel::retry,
                modifier = Modifier.fillMaxSize().padding(innerPadding)
            )

            is ScheduleSelectionUiState.Loaded -> {
                if (current.visits.isEmpty()) {
                    EmptyState(
                        message = "No locomotives are currently in shed.",
                        icon = Icons.Filled.DirectionsRailway,
                        modifier = Modifier.fillMaxSize().padding(innerPadding)
                    )
                } else {
                    LazyColumn(
                        modifier = Modifier.fillMaxSize().padding(innerPadding),
                        contentPadding = PaddingValues(Spacing.md),
                        verticalArrangement = Arrangement.spacedBy(Spacing.md)
                    ) {
                        items(current.visits, key = { it.shedVisitId }) { visit ->
                            ActiveShedVisitCard(
                                visit = visit,
                                onClick = { viewModel.onVisitSelected(visit) }
                            )
                        }
                    }
                }
            }
        }
    }
}

/**
 * One active shed visit. The loco number is the strongest element on the card; type, technology,
 * schedule variant, visit status and arrival read as labelled secondary facts beneath it. No raw
 * database identifier is ever rendered - `shedVisitId` is only ever a list key / navigation
 * argument.
 *
 * Every visit is selectable regardless of technology/schedule variant completeness: whether a
 * visit's schedule has any checksheet work configured is decided server-side by GET
 * /shed-visits/{id}/checksheet-work, not by this card pre-filtering on locally-visible fields (task
 * brief item 11 - MAJOR/TI/GC must be rendered honestly by the work-queue screen, never silently
 * hidden here).
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ActiveShedVisitCard(visit: ActiveShedVisit, onClick: () -> Unit) {
    AppCard(
        onClick = onClick,
        modifier = Modifier.fillMaxWidth(),
        containerColor = MaterialTheme.colorScheme.surfaceContainer,
    ) {
        Column(modifier = Modifier.fillMaxWidth().padding(Spacing.md)) {
            Row(
                modifier = Modifier.fillMaxWidth().heightIn(min = MinTouchTarget),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Icon(
                    imageVector = Icons.Filled.DirectionsRailway,
                    contentDescription = null,
                    tint = MaterialTheme.colorScheme.primary,
                    modifier = Modifier.size(26.dp),
                )
                Spacer(modifier = Modifier.width(Spacing.sm))
                Text(
                    text = visit.locoNumber,
                    style = MaterialTheme.typography.headlineSmall,
                    modifier = Modifier.weight(1f),
                )
                Icon(
                    imageVector = Icons.Filled.ChevronRight,
                    contentDescription = null,
                    tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.size(22.dp),
                )
            }

            Spacer(modifier = Modifier.height(Spacing.sm))

            FlowRow(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(Spacing.sm),
                verticalArrangement = Arrangement.spacedBy(Spacing.sm),
            ) {
                visit.scheduleVariant?.let { VisitFact(label = "Variant", value = it) }
                VisitFact(label = "Type", value = visit.locomotiveType ?: "Unknown")
                VisitFact(label = "Technology", value = visit.technology ?: "Unknown")
                VisitFact(label = "Visit", value = visit.status)
                visit.arrivalAt?.let { VisitFact(label = "Arrived", value = it) }
            }
        }
    }
}

@Composable
private fun VisitFact(label: String, value: String) {
    Surface(
        shape = MaterialTheme.shapes.small,
        color = MaterialTheme.colorScheme.surfaceContainerHigh,
    ) {
        Column(modifier = Modifier.padding(horizontal = Spacing.sm, vertical = 6.dp)) {
            Text(
                text = label,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Text(text = value, style = MaterialTheme.typography.titleSmall)
        }
    }
}
