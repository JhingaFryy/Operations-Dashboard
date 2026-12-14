package com.checksheet.android.ui.checksheet

import com.checksheet.android.data.model.TemplateField

/** One server-labelled block of instance metadata fields (e.g. "PT Details": PT S.N., PT Mfg.). */
data class MetadataGroup(val title: String, val fields: List<TemplateField>)

/**
 * A checksheet page split for rendering: instance metadata (identification values such as a pantograph
 * serial number) first, grouped by the server's `source_group_label` in display order, then the page's
 * checking points. Only top-level fields are included - grouped children render inside their parent.
 * Purely presentational: validation still runs over every template field unchanged.
 */
data class ChecksheetPageSections(
    val metadataGroups: List<MetadataGroup>,
    val checkpoints: List<TemplateField>,
) {
    /** LazyColumn items the metadata blocks occupy (one header per group plus one per field). */
    val metadataItemCount: Int get() = metadataGroups.sumOf { it.fields.size + 1 }
}

/** Title used when the server sends a metadata field without a group label. */
const val DEFAULT_METADATA_GROUP_TITLE = "Details"

fun checksheetPageSections(fields: List<TemplateField>?, page: Int): ChecksheetPageSections {
    val topLevel = fields.orEmpty()
        .filter { it.pageNumber == page && it.parentFieldId == null }
        .sortedBy { it.displayOrder }
    val (metadata, checkpoints) = topLevel.partition { it.instanceMetadata }
    val groups = mutableListOf<MetadataGroup>()
    for (field in metadata) {
        val title = field.sourceGroupLabel?.takeIf { it.isNotBlank() } ?: DEFAULT_METADATA_GROUP_TITLE
        val last = groups.lastOrNull()
        if (last != null && last.title == title) {
            groups[groups.lastIndex] = last.copy(fields = last.fields + field)
        } else {
            groups += MetadataGroup(title, listOf(field))
        }
    }
    return ChecksheetPageSections(groups, checkpoints)
}
