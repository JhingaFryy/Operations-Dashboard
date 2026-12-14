package com.checksheet.android.ui.components

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material.icons.filled.PriorityHigh
import androidx.compose.material.icons.filled.Save
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.unit.dp
import com.checksheet.android.domain.workflow.WorkItemState
import com.checksheet.android.theme.DisabledContentAlpha
import com.checksheet.android.theme.MinTouchTarget
import com.checksheet.android.theme.Spacing

/**
 * One checksheet row inside a stage: the template/equipment name, a [WorkItemStateChip] carrying
 * its state as icon + label + color, an optional "Required" marker, the rejection reason when it
 * has one, and the lock reason when it is locked.
 *
 * Presentation only. [state], [rejectionReason] and [lockedReason] all arrive already decided by
 * [com.checksheet.android.domain.workflow.buildWorkItems]; this card never derives them, and it
 * never renders a database id - ids stay in the caller's navigation arguments.
 */
@Composable
fun ChecksheetCard(
    title: String,
    state: WorkItemState,
    modifier: Modifier = Modifier,
    isRequired: Boolean = false,
    rejectionReason: String? = null,
    lockedReason: String? = null,
    /**
     * True when this device holds unsent, locally-saved entries for this checksheet by the
     * currently logged-in technician. Purely a client-side "you have unfinished typing here"
     * marker - it is NOT a backend status and never changes [state].
     */
    hasLocalDraft: Boolean = false,
    onClick: (() -> Unit)? = null,
) {
    val locked = state == WorkItemState.LOCKED
    AppCard(
        modifier = modifier.fillMaxWidth(),
        onClick = if (locked) null else onClick,
        containerColor = MaterialTheme.colorScheme.surfaceContainerLow,
    ) {
        Column(modifier = Modifier.fillMaxWidth().padding(Spacing.md)) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min = MinTouchTarget)
                    .alpha(if (locked) DisabledContentAlpha else 1f),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(text = title, style = MaterialTheme.typography.titleSmall)
                    if (isRequired) {
                        Spacer(modifier = Modifier.height(Spacing.xs))
                        RequiredMarker()
                    }
                    if (hasLocalDraft && !locked) {
                        Spacer(modifier = Modifier.height(Spacing.xs))
                        PendingLocalDraftMarker()
                    }
                }
                Spacer(modifier = Modifier.width(Spacing.sm))
                WorkItemStateChip(state = state)
                if (!locked && onClick != null) {
                    Icon(
                        imageVector = Icons.Filled.ChevronRight,
                        contentDescription = null,
                        tint = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.size(22.dp),
                    )
                }
            }

            if (state == WorkItemState.DRAFT && onClick != null) {
                Spacer(modifier = Modifier.height(Spacing.sm))
                Text(
                    text = "Continue your saved checksheet, then submit it when complete.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                OutlinedButton(
                    onClick = onClick,
                    modifier = Modifier.heightIn(min = MinTouchTarget),
                ) {
                    Text("Resume draft")
                }
            }

            if (hasLocalDraft && !locked) {
                Spacer(modifier = Modifier.height(Spacing.sm))
                Text(
                    // "Resume" names the action the existing card tap already performs - opening
                    // this same checksheet, which now restores the locally saved entries.
                    text = "Tap to resume - your entries are saved on this device only.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }

            if (state == WorkItemState.REJECTED && !rejectionReason.isNullOrBlank()) {
                Spacer(modifier = Modifier.height(Spacing.sm))
                RejectionBanner(reason = rejectionReason, onContinueCorrection = onClick)
            }

            if (locked && !lockedReason.isNullOrBlank()) {
                Spacer(modifier = Modifier.height(Spacing.sm))
                LockedNotice(reason = lockedReason)
            }
        }
    }
}

/**
 * "Pending" as an icon + word. Deliberately worded as "Pending" (never "Draft" alone) so it cannot
 * be confused with the backend's DRAFT lifecycle status shown by the [WorkItemStateChip] beside it.
 */
@Composable
private fun PendingLocalDraftMarker() {
    Surface(
        shape = MaterialTheme.shapes.extraSmall,
        color = MaterialTheme.colorScheme.secondaryContainer,
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                imageVector = Icons.Filled.Save,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.onSecondaryContainer,
                modifier = Modifier.size(12.dp),
            )
            Text(
                text = "Pending - not submitted",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSecondaryContainer,
            )
        }
    }
}

/** "Required" as an icon + word, never a bare colored dot. */
@Composable
private fun RequiredMarker() {
    Surface(
        shape = MaterialTheme.shapes.extraSmall,
        color = MaterialTheme.colorScheme.tertiaryContainer,
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                imageVector = Icons.Filled.PriorityHigh,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.onTertiaryContainer,
                modifier = Modifier.size(12.dp),
            )
            Text(
                text = "Required",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onTertiaryContainer,
            )
        }
    }
}
