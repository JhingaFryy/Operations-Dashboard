package com.checksheet.android.ui.components

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Info
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.checksheet.android.data.model.TemplateField
import com.checksheet.android.theme.Spacing

/**
 * A single formatted range string built from a field's min/max/unit/decimal precision, or null if
 * the field carries no numeric range at all - shared by both the button's visibility check and its
 * dialog content so the two can never disagree about whether a range exists.
 */
private fun formatRange(field: TemplateField): String? {
    if (field.minValue == null && field.maxValue == null) return null
    val precision = field.decimalPrecision ?: 2
    fun fmt(v: Double) = "%.${precision}f".format(v)
    val unit = field.unit?.takeIf { it.isNotBlank() }?.let { " $it" } ?: ""
    return when {
        field.minValue != null && field.maxValue != null -> "${fmt(field.minValue)} - ${fmt(field.maxValue)}$unit"
        field.minValue != null -> "Min ${fmt(field.minValue)}$unit"
        else -> "Max ${fmt(field.maxValue!!)}$unit"
    }
}

/** Whether [field] has anything worth showing a Standard/Range info button for at all. */
fun TemplateField.hasStandardInfo(): Boolean =
    !standardValue.isNullOrBlank() || !authorityReference.isNullOrBlank() || formatRange(this) != null

/**
 * Small "i" icon button, shown only when [field] actually carries a standard value, a numeric
 * range, or an authority reference (see [hasStandardInfo]) - never rendered as empty chrome on a
 * field with nothing to show. Tapping it opens a compact dialog with whichever of Standard/Range/
 * Authority the field has, using the same "Standard"/"Authority" terminology already used on the
 * generated PDF (see backend/app/services/pdf_service.py's Checking Points table), so a technician
 * sees the identical language in the app and on the paper form it replaces.
 *
 * Generic by design - this is invoked from DynamicFieldRenderer (every scalar field, every
 * template) and GroupComponent (every group header, every template), so it covers the whole app
 * from these two call sites rather than needing to be added per field-type component.
 */
@Composable
fun StandardValueInfoButton(field: TemplateField) {
    if (!field.hasStandardInfo()) return

    var open by remember(field.id) { mutableStateOf(false) }
    val range = remember(field.id) { formatRange(field) }

    IconButton(onClick = { open = true }, modifier = Modifier.size(24.dp)) {
        Icon(
            imageVector = Icons.Filled.Info,
            contentDescription = "Show standard value/range for ${field.fieldLabel}",
            tint = MaterialTheme.colorScheme.primary,
            modifier = Modifier.size(18.dp),
        )
    }

    if (open) {
        AlertDialog(
            onDismissRequest = { open = false },
            title = { Text(field.fieldLabel) },
            text = {
                Column {
                    field.standardValue?.takeIf { it.isNotBlank() }?.let {
                        InfoRow(label = "Standard", value = it)
                    }
                    range?.let {
                        InfoRow(label = "Range", value = it)
                    }
                    field.authorityReference?.takeIf { it.isNotBlank() }?.let {
                        InfoRow(label = "Authority", value = it)
                    }
                }
            },
            confirmButton = {
                TextButton(onClick = { open = false }) { Text("Close") }
            }
        )
    }
}

@Composable
private fun InfoRow(label: String, value: String) {
    Column(modifier = Modifier.padding(bottom = Spacing.sm)) {
        Text(text = label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
        Text(text = value, style = MaterialTheme.typography.bodyMedium)
    }
}
