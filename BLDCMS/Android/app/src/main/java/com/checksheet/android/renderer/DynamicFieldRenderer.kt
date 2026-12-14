package com.checksheet.android.renderer

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.checksheet.android.data.model.TemplateField
import com.checksheet.android.theme.Spacing
import com.checksheet.android.ui.components.StandardValueInfoButton

/**
 * Renders one template field: label + required indicator, the delegated input component
 * (resolved via [FieldRendererRegistry] - never a when() block here), then the validation message.
 *
 * ALWAYS VERTICAL, ALWAYS FULL WIDTH. The label takes the whole row and wraps; the input sits
 * underneath it, never beside it. This is what makes one-checkpoint-per-row readable on a narrow
 * phone, and it is the only layout this renderer has - callers cannot ask for a horizontal one.
 */
@Composable
fun DynamicFieldRenderer(
    field: TemplateField,
    value: String,
    onValueChange: (String) -> Unit,
    errorMessage: String?
) {
    val fieldType = FieldType.fromBackendValue(field.fieldType)
    val component = FieldRendererRegistry.resolve(fieldType)

    Column(modifier = Modifier.fillMaxWidth()) {
        Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = field.fieldLabel,
                style = MaterialTheme.typography.titleSmall,
                // A checkpoint's own text is never clipped and never truncated: it takes the width
                // it needs and wraps onto as many lines as it takes, while the required marker and
                // the standard-value button keep their own space beside it. `fill = false` so a
                // short label still sits snugly against them.
                modifier = Modifier.weight(1f, fill = false)
            )
            if (field.required) {
                Text(
                    text = " *",
                    style = MaterialTheme.typography.titleSmall,
                    color = MaterialTheme.colorScheme.error
                )
            }
            StandardValueInfoButton(field)
        }

        field.helpText?.takeIf { it.isNotBlank() }?.let { helpText ->
            Text(
                text = helpText,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
        }

        Spacer(modifier = Modifier.height(Spacing.xs))
        component(field, value, onValueChange, errorMessage)

        AnimatedVisibility(visible = errorMessage != null, enter = fadeIn(), exit = fadeOut()) {
            Text(
                text = errorMessage.orEmpty(),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.error,
                modifier = Modifier.padding(top = 2.dp)
            )
        }
    }
}
