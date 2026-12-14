package com.checksheet.android.domain.workflow

/**
 * MAJOR (IOH/TOH) work-queue vocabulary. `major_status` string constants copied verbatim from the
 * backend's own controlled vocabulary (backend/app/schemas/checksheet_work.py:
 * ChecksheetWorkResponse.major_status docstring) - nothing here is invented, and this is the sole,
 * authoritative discriminator for Major rendering. Android must never infer Major mode or
 * capability from schedule text, template_id presence, equipment nullability, or template names -
 * only from this field (see com.checksheet.android.ui.majorschedule.MajorScheduleViewModel).
 */
object MajorStatus {
    /** major_equipment_items and/or major_choice_items non-empty, OR major_direct_item set. */
    const val OK = "OK"

    /** Section has a Major capability model but nothing resolves for this locomotive's technology
     * today - all three item fields empty/null. `configured` stays true. */
    const val NOT_CONFIGURED = "NOT_CONFIGURED"

    /** Pattern B found more than one matching active template - a data problem, never silently
     * resolved by picking one. All three item fields empty/null. */
    const val AMBIGUOUS_CONFIGURATION = "AMBIGUOUS_CONFIGURATION"

    /** Section has zero mapped equipment and zero equipment-less templates (e.g. PRE-MONSOON,
     * MILL-WRIGHT, MACHINE SHOP, CMS Lab). `configured` is also false for this case. */
    const val NO_CAPABILITY = "NO_CAPABILITY"
}

/**
 * `MajorMaintenanceTypeChoice.maintenance_type` values seen in practice (today, system-wide, only
 * on equipment 26's two templates) - NOT an exhaustive/closed enum. Rendering must never assume
 * only these two values exist (the backend's own schema keeps this field nullable defensively for
 * exactly that reason); these constants exist only so Android code never hardcodes the literal
 * strings "GC"/"OVERHAUL" in more than one place, and are never used to hardcode which equipment or
 * template ids carry them.
 *
 * Deliberately NOT unified with [ScheduleFamily]/[ScheduleVariant] or any future standalone GC shed
 * schedule vocabulary (task brief's GC-collision requirement): `maintenance_type='GC'` here
 * identifies a Major EQUIPMENT work type on one piece of equipment within an IOH/TOH visit
 * (schedule_family=MAJOR + this field), a completely different concept from a possible future
 * standalone GC shed schedule (which would be its own schedule_family/schedule_variant). No shared
 * enum or state links the two.
 */
object MajorMaintenanceType {
    const val GC = "GC"
    const val OVERHAUL = "OVERHAUL"
}
