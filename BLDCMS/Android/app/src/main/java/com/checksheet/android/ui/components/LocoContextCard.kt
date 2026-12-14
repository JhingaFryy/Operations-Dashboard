package com.checksheet.android.ui.components

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.DirectionsRailway
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.checksheet.android.theme.Spacing

/**
 * The persistent locomotive context header for the Minor Schedule workspace: loco number as the
 * strongest element, with type / schedule variant / visit state as labelled secondary facts
 * beneath it. Every value is passed in from state the workspace ViewModel already produced (which
 * itself comes from the selected active shed visit) - nothing is looked up, defaulted, or
 * fabricated here, and no database ids are rendered.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun LocoContextCard(
    locomotiveNumber: String?,
    modifier: Modifier = Modifier,
    locomotiveType: String? = null,
    scheduleVariant: String? = null,
    visitState: String? = null,
    scheduleFamilyLabel: String = "Minor Schedule",
) {
    AppCard(
        modifier = modifier.fillMaxWidth(),
        containerColor = MaterialTheme.colorScheme.surfaceContainer,
    ) {
        Column(modifier = Modifier.fillMaxWidth().padding(Spacing.md)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    imageVector = Icons.Filled.DirectionsRailway,
                    contentDescription = null,
                    tint = MaterialTheme.colorScheme.primary,
                    modifier = Modifier.size(28.dp),
                )
                Spacer(modifier = Modifier.width(Spacing.sm))
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = "Locomotive",
                        style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Text(
                        text = locomotiveNumber?.takeIf { it.isNotBlank() } ?: "Unknown",
                        style = MaterialTheme.typography.headlineSmall,
                    )
                }
            }

            Spacer(modifier = Modifier.height(Spacing.sm))

            FlowRow(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(Spacing.sm),
                verticalArrangement = Arrangement.spacedBy(Spacing.sm),
            ) {
                ContextFact(label = "Schedule", value = scheduleFamilyLabel)
                if (!scheduleVariant.isNullOrBlank()) {
                    ContextFact(label = "Variant", value = scheduleVariant)
                }
                if (!locomotiveType.isNullOrBlank()) {
                    ContextFact(label = "Type", value = locomotiveType)
                }
                if (!visitState.isNullOrBlank()) {
                    ContextFact(label = "Visit", value = visitState)
                }
            }
        }
    }
}

@Composable
private fun ContextFact(label: String, value: String) {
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
