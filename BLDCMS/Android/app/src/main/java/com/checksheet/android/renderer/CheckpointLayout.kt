package com.checksheet.android.renderer

import com.checksheet.android.data.model.TemplateField

/**
 * ONE CHECKPOINT PER VISUAL ROW.
 *
 * Every editable checkpoint gets its own row, full width, with its input stacked beneath its label
 * (see [DynamicFieldRenderer]). Checkpoints are never packed side by side, never chunked into
 * columns, and never share a line - on a narrow phone that produced cramped, hard-to-read forms
 * where three checkpoint labels competed for a third of the screen each.
 *
 * The rule is enforced by the TYPE, not by discipline: [GroupLayout.checkpoints] is a flat
 * `List<TemplateField>`, one entry per row. There is no shape here that can express "these two go
 * on the same line", so no future edit can quietly reintroduce a grid.
 *
 * PRESENTATION ONLY. Nothing here reads, reorders or filters template content: the fields, their
 * order, their types, their validation and their provenance are exactly what the backend sent.
 */
data class GroupLayout(
    /** Editable leaf checkpoints, in template order - ONE PER ROW. */
    val checkpoints: List<TemplateField>,
    /**
     * Child groups, rendered below the leaves as their own headed sections (recursively). A group
     * is a heading, never an editable row - it has no value of its own.
     */
    val subGroups: List<TemplateField>
)

/**
 * The rendering plan for one group field's children.
 *
 * Order is the template's own `displayOrder`, unchanged. Leaves are listed before sub-groups,
 * which is exactly how this component has always rendered them - this function changed how many
 * checkpoints share a row, and nothing else.
 */
fun groupLayoutFor(field: TemplateField, allFields: List<TemplateField>): GroupLayout {
    val children = allFields
        .filter { it.parentFieldId == field.id }
        .sortedBy { it.displayOrder }
    val (subGroups, checkpoints) = children.partition {
        FieldType.fromBackendValue(it.fieldType) == FieldType.GROUP
    }
    return GroupLayout(checkpoints = checkpoints, subGroups = subGroups)
}
