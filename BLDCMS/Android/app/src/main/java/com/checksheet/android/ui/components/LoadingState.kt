package com.checksheet.android.ui.components

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import com.checksheet.android.theme.Spacing

/**
 * The app's one loading state: an optional caption plus the existing skeleton rows
 * ([ShimmerListPlaceholder]), so every list screen shows the same thing while data loads instead
 * of each inventing its own placeholder. Deliberately built on the skeleton that already exists
 * rather than a bare spinner - the eventual list layout doesn't "pop in".
 */
@Composable
fun LoadingState(
    modifier: Modifier = Modifier,
    message: String? = null,
    rows: Int = 4,
) {
    Column(
        modifier = modifier
            .fillMaxWidth()
            .semantics { contentDescription = message ?: "Loading" },
    ) {
        if (!message.isNullOrBlank()) {
            Text(
                text = message,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Spacer(modifier = Modifier.height(Spacing.sm))
        }
        ShimmerListPlaceholder(rows = rows)
    }
}
