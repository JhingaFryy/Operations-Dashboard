package com.checksheet.android.ui.components

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.EditNote
import androidx.compose.material.icons.filled.ReportProblem
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.checksheet.android.theme.Spacing

/**
 * The rejection presentation used everywhere a REJECTED checksheet surfaces: a prominent but
 * non-alarmist tonal banner (tertiary "needs attention", not the destructive error red) carrying
 * the reviewer's reason verbatim, plus an optional "Continue Correction" action.
 *
 * The wording is deliberate: correcting a rejected checksheet REOPENS THE SAME checksheet - the
 * app has never created a new one - so the action must never read as "create"/"new"/"resubmit as
 * a fresh sheet". [onContinueCorrection] is whatever open action the caller already had; this
 * banner performs no work of its own.
 */
@Composable
fun RejectionBanner(
    reason: String,
    modifier: Modifier = Modifier,
    onContinueCorrection: (() -> Unit)? = null,
) {
    Surface(
        modifier = modifier.fillMaxWidth(),
        shape = MaterialTheme.shapes.medium,
        color = MaterialTheme.colorScheme.tertiaryContainer,
        contentColor = MaterialTheme.colorScheme.onTertiaryContainer,
    ) {
        Column(modifier = Modifier.fillMaxWidth().padding(Spacing.md)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    imageVector = Icons.Filled.ReportProblem,
                    contentDescription = null,
                    modifier = Modifier.size(20.dp),
                )
                Spacer(modifier = Modifier.width(Spacing.sm))
                Text(
                    text = "Returned for correction",
                    style = MaterialTheme.typography.titleSmall,
                )
            }
            Spacer(modifier = Modifier.height(Spacing.sm))
            Text(
                text = "Reason given by the reviewer",
                style = MaterialTheme.typography.labelMedium,
            )
            Text(
                text = reason,
                style = MaterialTheme.typography.bodyMedium,
            )
            if (onContinueCorrection != null) {
                Spacer(modifier = Modifier.height(Spacing.sm))
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.End,
                ) {
                    TextButton(onClick = onContinueCorrection) {
                        Icon(
                            imageVector = Icons.Filled.EditNote,
                            contentDescription = null,
                            modifier = Modifier.size(18.dp),
                        )
                        Spacer(modifier = Modifier.width(6.dp))
                        Text("Continue Correction")
                    }
                }
            }
        }
    }
}
