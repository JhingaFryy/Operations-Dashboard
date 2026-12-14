package com.checksheet.android.ui.components

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.unit.dp
import com.checksheet.android.domain.workflow.WorkItemState
import com.checksheet.android.theme.Spacing

/**
 * One work area of the Minor Schedule workspace (Test Before / Schedule Inspection / Test After):
 * a titled card holding that stage's checksheet cards, with a plain-words progress summary, and -
 * when the whole stage is locked - the lock reason spelled out via [LockedNotice].
 *
 * All decisions arrive pre-made: [itemStates] are the states
 * [com.checksheet.android.domain.workflow.buildWorkItems] already produced, and [lockedReason] is
 * the caller's existing `MinorScheduleWorkItem.lockedReason` string. The summary below merely
 * counts those states for display; it applies no availability rule of its own.
 */
@Composable
fun StageCard(
    title: String,
    icon: ImageVector,
    itemStates: List<WorkItemState>,
    modifier: Modifier = Modifier,
    lockedReason: String? = null,
    emptyMessage: String = "No applicable checksheets configured.",
    content: @Composable ColumnScope.() -> Unit,
) {
    AppCard(
        modifier = modifier.fillMaxWidth(),
        containerColor = MaterialTheme.colorScheme.surfaceContainer,
    ) {
        Column(modifier = Modifier.fillMaxWidth().padding(Spacing.md)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    imageVector = icon,
                    contentDescription = null,
                    tint = MaterialTheme.colorScheme.primary,
                    modifier = Modifier.size(22.dp),
                )
                Spacer(modifier = Modifier.width(Spacing.sm))
                Column(modifier = Modifier.weight(1f)) {
                    Text(text = title, style = MaterialTheme.typography.titleMedium)
                    Text(
                        text = stageSummary(itemStates),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }

            if (lockedReason != null) {
                Spacer(modifier = Modifier.height(Spacing.sm))
                LockedNotice(reason = lockedReason)
            }

            Spacer(modifier = Modifier.height(Spacing.md))

            if (itemStates.isEmpty()) {
                Text(
                    text = emptyMessage,
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            } else {
                Column(
                    modifier = Modifier.fillMaxWidth(),
                    verticalArrangement = Arrangement.spacedBy(Spacing.sm),
                    content = content,
                )
            }
        }
    }
}

/**
 * A plain-language count of what is in this stage, e.g. "4 checksheets · 1 draft · 2 submitted".
 * Display-only aggregation of states the caller already holds - no state is derived or reclassified.
 */
private fun stageSummary(states: List<WorkItemState>): String {
    if (states.isEmpty()) return "Nothing to do here"
    val total = "${states.size} " + if (states.size == 1) "checksheet" else "checksheets"
    val breakdown = listOfNotNull(
        states.count { it == WorkItemState.DRAFT }.takeIf { it > 0 }?.let { "$it draft" },
        states.count { it == WorkItemState.SUBMITTED }.takeIf { it > 0 }?.let { "$it submitted" },
        states.count { it == WorkItemState.UNDER_REVIEW }.takeIf { it > 0 }?.let { "$it under review" },
        states.count { it == WorkItemState.REJECTED }.takeIf { it > 0 }?.let { "$it returned for correction" },
        states.count { it == WorkItemState.APPROVED }.takeIf { it > 0 }?.let { "$it approved" },
        states.count { it == WorkItemState.LOCKED }.takeIf { it > 0 }?.let { "$it locked" },
        states.count { it == WorkItemState.AVAILABLE }.takeIf { it > 0 }?.let { "$it not started" },
    )
    return (listOf(total) + breakdown).joinToString(" · ")
}
