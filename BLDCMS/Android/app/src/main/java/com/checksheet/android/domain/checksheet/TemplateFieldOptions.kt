package com.checksheet.android.domain.checksheet

import com.checksheet.android.data.model.ChecksheetTemplate
import com.checksheet.android.data.model.TemplateField

/**
 * Which answers a dropdown may offer for the locomotive being worked on.
 *
 * A row that is printed for every locomotive but genuinely applies only to some of them (M7-HR
 * 3_PHASE points 18-18.3: the brake cylinder actuator, real work only on a WAP-5) is rendered to
 * everyone and carries "N/A" so the others can complete it honestly. For a model the row really
 * applies to, the backend refuses "N/A" - so the option is not offered here either, and the
 * technician is not walked into a rejected submission.
 *
 * The server remains authoritative: this only avoids offering an answer that would be refused. When
 * the locomotive's model is not known to the screen, every printed option is offered and the backend
 * decides.
 */
object TemplateFieldOptions {

    const val NOT_APPLICABLE = "N/A"

    /** The backend's canonical model key: upper case, no hyphens. "WAP-7" and "WAP7" are one model. */
    fun canonicalLocoModel(locoModel: String?): String? =
        locoModel?.trim()?.uppercase()?.replace("-", "")?.takeIf { it.isNotEmpty() }

    /** The printed options of a dropdown field, in order, as the backend stores them. */
    fun printedOptions(field: TemplateField): List<String> =
        field.options?.split(",")?.map { it.trim() }?.filter { it.isNotEmpty() } ?: emptyList()

    /**
     * The options to offer for this locomotive. Identical to [printedOptions] for every
     * unrestricted field, which is every field outside that one M7-HR subsection.
     */
    fun optionsFor(field: TemplateField, locoModel: String?): List<String> {
        val restrictedTo = field.requiredForLocoModels
        val options = printedOptions(field)
        if (restrictedTo.isNullOrEmpty()) return options
        val model = canonicalLocoModel(locoModel) ?: return options
        return if (model in restrictedTo) options.filterNot { it.equals(NOT_APPLICABLE, ignoreCase = true) }
        else options
    }

    /** Whether "N/A" may be used to answer this field for this locomotive. */
    fun isNotApplicableAllowed(field: TemplateField, locoModel: String?): Boolean {
        val restrictedTo = field.requiredForLocoModels
        if (restrictedTo.isNullOrEmpty()) return true
        val model = canonicalLocoModel(locoModel) ?: return true
        return model !in restrictedTo
    }
}

/**
 * The template as it should be answered for ONE locomotive.
 *
 * Applied once, where the template is loaded, rather than threaded through the renderer: every
 * consumer - the dropdown, form validation, the page splitter - then reads the same already-scoped
 * option list, and no component needs to know that model rules exist.
 *
 * Generic by construction: it reads only [TemplateField.requiredForLocoModels], so a field carrying
 * no restriction (which is every field outside that one M7-HR subsection) is returned untouched and
 * the template is returned as-is when nothing changes. It never hides a field, never reorders and
 * never alters any other property.
 */
fun ChecksheetTemplate.withOptionsFor(locoModel: String?): ChecksheetTemplate {
    val scoped = fields.map { field ->
        if (field.requiredForLocoModels.isNullOrEmpty()) {
            field
        } else {
            val allowed = TemplateFieldOptions.optionsFor(field, locoModel)
            val rendered = allowed.joinToString(", ")
            if (allowed.isEmpty() || rendered == field.options) field else field.copy(options = rendered)
        }
    }
    return if (scoped == fields) this else copy(fields = scoped)
}
