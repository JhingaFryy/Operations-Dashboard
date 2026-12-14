package com.checksheet.android.ui.components

import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Cancel
import androidx.compose.material.icons.filled.EditNote
import androidx.compose.material.icons.filled.HelpOutline
import androidx.compose.material.icons.filled.HourglassEmpty
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.RadioButtonUnchecked
import androidx.compose.material.icons.filled.Visibility
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.checksheet.android.domain.workflow.ChecksheetStatus
import com.checksheet.android.domain.workflow.WorkItemState
import com.checksheet.android.theme.RailwayTheme

/**
 * Minor Schedule workflow status chips.
 *
 * Every chip carries an ICON + a TEXT LABEL as well as its color, so status meaning is never
 * conveyed by color alone (colour-blind / bright-shed-floor readability). The vocabulary is
 * exactly the existing one - [WorkItemState] (AVAILABLE/DRAFT/SUBMITTED/UNDER_REVIEW/REJECTED/
 * APPROVED/LOCKED) and the backend's raw [ChecksheetStatus] strings - nothing new is invented and
 * no status is derived here; callers pass in state their ViewModel already produced.
 *
 * Kept separate from [StatusChip] (which speaks the History module's
 * [com.checksheet.android.ui.history.ChecksheetLifecycleStatus] vocabulary, where APPROVED is
 * relabelled "Signed") so neither vocabulary leaks into the other.
 */
private data class ChipContent(
    val label: String,
    val icon: ImageVector,
    val container: Color,
    val onContainer: Color,
)

@Composable
private fun StatusChipSurface(content: ChipContent, modifier: Modifier = Modifier) {
    Surface(
        modifier = modifier.semantics { contentDescription = "Status: ${content.label}" },
        shape = MaterialTheme.shapes.extraLarge,
        color = content.container,
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                imageVector = content.icon,
                contentDescription = null,
                tint = content.onContainer,
                modifier = Modifier.size(16.dp),
            )
            Spacer(modifier = Modifier.width(6.dp))
            Text(
                text = content.label,
                color = content.onContainer,
                style = MaterialTheme.typography.labelLarge,
            )
        }
    }
}

/** Chip for one Minor Schedule work item's [WorkItemState] (icon + label + color). */
@Composable
fun WorkItemStateChip(state: WorkItemState, modifier: Modifier = Modifier) {
    StatusChipSurface(content = workItemChipContent(state), modifier = modifier)
}

/**
 * Chip for a checksheet's raw backend status string (DRAFT/SUBMITTED/UNDER_REVIEW/REJECTED/
 * APPROVED). Unknown values render as themselves with a neutral treatment rather than crashing,
 * matching the rest of the app's "never crash on an unexpected status" convention.
 */
@Composable
fun ChecksheetStatusChip(rawStatus: String, modifier: Modifier = Modifier) {
    StatusChipSurface(content = checksheetStatusChipContent(rawStatus), modifier = modifier)
}

@Composable
private fun workItemChipContent(state: WorkItemState): ChipContent {
    val colors = MaterialTheme.colorScheme
    val extended = RailwayTheme.extendedColors
    return when (state) {
        WorkItemState.AVAILABLE -> ChipContent(
            "Available", Icons.Filled.RadioButtonUnchecked, colors.surfaceContainerHigh, colors.onSurfaceVariant
        )
        WorkItemState.DRAFT -> ChipContent(
            "Draft", Icons.Filled.EditNote, colors.secondaryContainer, colors.onSecondaryContainer
        )
        WorkItemState.SUBMITTED -> ChipContent(
            "Submitted", Icons.Filled.HourglassEmpty, colors.primaryContainer, colors.onPrimaryContainer
        )
        WorkItemState.UNDER_REVIEW -> ChipContent(
            "Under Review", Icons.Filled.Visibility, extended.warningContainer, extended.onWarningContainer
        )
        WorkItemState.REJECTED -> ChipContent(
            "Rejected", Icons.Filled.Cancel, colors.errorContainer, colors.onErrorContainer
        )
        WorkItemState.APPROVED -> ChipContent(
            "Approved", Icons.Filled.CheckCircle, extended.successContainer, extended.onSuccessContainer
        )
        WorkItemState.LOCKED -> ChipContent(
            "Locked", Icons.Filled.Lock, colors.surfaceContainerHigh, colors.onSurfaceVariant
        )
    }
}

@Composable
private fun checksheetStatusChipContent(rawStatus: String): ChipContent {
    val colors = MaterialTheme.colorScheme
    val extended = RailwayTheme.extendedColors
    return when (rawStatus) {
        ChecksheetStatus.DRAFT -> ChipContent(
            "Draft", Icons.Filled.EditNote, colors.secondaryContainer, colors.onSecondaryContainer
        )
        ChecksheetStatus.SUBMITTED -> ChipContent(
            "Submitted", Icons.Filled.HourglassEmpty, colors.primaryContainer, colors.onPrimaryContainer
        )
        ChecksheetStatus.UNDER_REVIEW -> ChipContent(
            "Under Review", Icons.Filled.Visibility, extended.warningContainer, extended.onWarningContainer
        )
        ChecksheetStatus.APPROVED -> ChipContent(
            "Approved", Icons.Filled.CheckCircle, extended.successContainer, extended.onSuccessContainer
        )
        ChecksheetStatus.REJECTED -> ChipContent(
            "Rejected", Icons.Filled.Cancel, colors.errorContainer, colors.onErrorContainer
        )
        else -> ChipContent(
            rawStatus, Icons.Filled.HelpOutline, colors.surfaceContainerHigh, colors.onSurfaceVariant
        )
    }
}
