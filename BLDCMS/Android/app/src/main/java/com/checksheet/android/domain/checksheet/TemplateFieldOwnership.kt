package com.checksheet.android.domain.checksheet

import com.checksheet.android.data.model.ChecksheetTemplate

/**
 * A checksheet renders ONLY the fields of the template it was opened for.
 *
 * Production defect (Major TOH): the template endpoint used to prepend a "section common page" -
 * in practice another checksheet of the same section (a Minor Inspection template in M1-HR/M2-HR) -
 * so page 1 showed an unrelated checksheet and the real one started on page 2. The backend no longer
 * composes, and this app no longer asks it to; this is the client-side guarantee that a response
 * carrying any other template's fields can never reach the form, the pager or a submission.
 *
 * - Fields whose `template_id` is not [expectedTemplateId] are dropped, together with any child whose
 *   parent was dropped.
 * - Page numbers are made dense (1..n) in their original order, so a response whose own pages were
 *   shifted past a prepended page still opens on its own first page.
 *
 * Returns null when the response is not the requested template at all - the caller must treat that
 * as a load failure, never render it.
 */
fun ChecksheetTemplate.restrictedToOwnFields(expectedTemplateId: Int): ChecksheetTemplate? {
    if (id != expectedTemplateId) return null
    val own = fields.filter { it.templateId == expectedTemplateId }
    val ownIds = own.map { it.id }.toSet()
    val kept = own.filter { it.parentFieldId == null || it.parentFieldId in ownIds }
    val pageRank = kept.map { it.pageNumber }.distinct().sorted()
        .withIndex().associate { (index, page) -> page to index + 1 }
    val normalized = kept.map { field ->
        val page = pageRank.getValue(field.pageNumber)
        if (page == field.pageNumber) field else field.copy(pageNumber = page)
    }
    return if (normalized == fields) this else copy(fields = normalized)
}
