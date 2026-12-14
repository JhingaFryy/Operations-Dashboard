package com.checksheet.android.ui.components

import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.Visibility
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.unit.dp
import com.checksheet.android.theme.Spacing

/**
 * The app's one "you cannot act on this right now" treatment, shared by locked stage cards, locked
 * checksheet cards, and read-only checksheet forms: a low-key tonal strip carrying a lock (or
 * read-only) icon plus the *reason in words*. Never destructive/alarmist styling - being locked is
 * a normal, expected state in the Minor Schedule workflow, not an error.
 *
 * [reason] is passed straight through from whatever the caller's state already contains (e.g.
 * `MinorScheduleWorkItem.lockedReason`, produced by
 * [com.checksheet.android.domain.workflow.computeTestAfterAvailability]) - this composable never
 * derives, rewords, or defaults it.
 */
@Composable
fun LockedNotice(
    reason: String,
    modifier: Modifier = Modifier,
    icon: ImageVector = Icons.Filled.Lock,
) {
    Surface(
        modifier = modifier.fillMaxWidth(),
        shape = MaterialTheme.shapes.small,
        color = MaterialTheme.colorScheme.surfaceContainerHigh,
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = Spacing.sm, vertical = Spacing.sm),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                imageVector = icon,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.size(18.dp),
            )
            Spacer(modifier = Modifier.width(Spacing.sm))
            Text(
                text = reason,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

/**
 * The read-only variant of [LockedNotice], used at the top of a SUBMITTED/UNDER_REVIEW/APPROVED
 * checksheet so the form reads as intentionally locked rather than broken.
 */
@Composable
fun ReadOnlyNotice(reason: String, modifier: Modifier = Modifier) {
    LockedNotice(reason = reason, modifier = modifier, icon = Icons.Filled.Visibility)
}
