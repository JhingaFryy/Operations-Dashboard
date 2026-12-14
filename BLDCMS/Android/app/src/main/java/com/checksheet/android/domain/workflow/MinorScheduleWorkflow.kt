package com.checksheet.android.domain.workflow

import com.checksheet.android.data.model.ChecksheetFieldValueDetail
import com.checksheet.android.data.model.ChecksheetSummary
import com.checksheet.android.data.model.ResolvedApplicableTemplate
import com.checksheet.android.data.model.TemplateField

/**
 * Minor Schedule (IA / IB / IC) workflow constants and pure decision logic.
 *
 * Every string constant below is copied verbatim from the backend's own controlled vocabulary
 * (app/schemas/checksheet_header.py: VALID_SCHEDULE_FAMILIES, VALID_SCHEDULE_VARIANTS,
 * VALID_WORKFLOW_STAGE_TYPES) - nothing here is invented. IA0/IC0/IOH/TOH (major schedule /
 * out-of-course variants) are deliberately not represented: this module only ever deals with
 * MINOR + {IA, IB, IC}.
 */
object ScheduleFamily {
    const val MINOR = "MINOR"

    /**
     * MAJOR (IOH/TOH). Added once the backend's schedule_matrix gained MAJOR/{IOH,TOH} as valid
     * pairs (backend/app/domain/schedule_matrix.py) - see com.checksheet.android.domain.workflow.
     * MajorScheduleWorkflow / com.checksheet.android.ui.majorschedule for the MAJOR-specific
     * rendering this constant discriminates into. Distinct from [MajorMaintenanceType] (a Major
     * EQUIPMENT work type on one piece of equipment within an IOH/TOH visit) - see the GC-collision
     * note on that object.
     */
    const val MAJOR = "MAJOR"
}

object ScheduleVariant {
    const val IA = "IA"
    const val IB = "IB"
    const val IC = "IC"

    /** The backend's VALID_SCHEDULE_VARIANTS - used to validate/display, never to invent a variant. */
    val ALL = setOf(IA, IB, IC)
}

/**
 * Backend-authoritative section identity for the Minor Schedule workflow's owning section
 * ("SHIFT" - sections.id=18 in the seeded DB, sections.code='SHIFT'). Backend stays the real
 * authority (every TB/TA-mutating call is still 403-gated server-side regardless of anything
 * checked here) - this is client-side *presentation* gating only, so a non-SHIFT technician sees
 * an honest "not available to your section" message instead of a broken/crashing action.
 *
 * [UserProfileResponse] currently exposes `section_id` (a raw numeric id, unsafe to hardcode per
 * the task brief) and `section_name` (a display string that happens to equal the section's stable
 * `code` column for every row today, verified against the `sections` table, but the two are
 * separate unique columns with no schema guarantee they always match). Using section_name here is
 * therefore a deliberate, minimal, *temporary* stand-in - not a new invented vocabulary. The
 * cleaner long-term fix is a backend-returned capability/flag (e.g. `can_access_minor_schedule`)
 * or an explicit `section_code` field on the profile response; until either exists, comparing
 * section_name against this constant is the least-fragile option that avoids hardcoding id=18.
 */
object SectionCode {
    const val SHIFT = "SHIFT"
}

object WorkflowStageType {
    const val TEST_BEFORE = "TEST_BEFORE"
    const val SCHEDULE_INSPECTION = "SCHEDULE_INSPECTION"
    const val TEST_AFTER = "TEST_AFTER"

    /** The backend's VALID_WORKFLOW_STAGE_TYPES, in workflow order. */
    val ALL = listOf(TEST_BEFORE, SCHEDULE_INSPECTION, TEST_AFTER)
}

/**
 * The backend's ChecksheetStatus enum (app/schemas/checksheet_header.py) - duplicated here as
 * plain string constants (matching the raw `status` string the API already sends/accepts) rather
 * than as a new serialized enum type, so existing DTOs (ChecksheetSummary.status,
 * ChecksheetDetail.status, etc.) don't need to change shape.
 */
object ChecksheetStatus {
    const val DRAFT = "DRAFT"
    const val SUBMITTED = "SUBMITTED"
    const val UNDER_REVIEW = "UNDER_REVIEW"
    const val APPROVED = "APPROVED"
    const val REJECTED = "REJECTED"

    /**
     * "Operationally satisfied" per the task brief: SUBMITTED, UNDER_REVIEW, or APPROVED all
     * count - DRAFT and REJECTED do not. This is the exact rule used both for read-only rendering
     * and for the Test After unlock decision below; it is intentionally the only place this set
     * is spelled out so the two can never drift apart.
     */
    val OPERATIONALLY_SATISFIED: Set<String> = setOf(SUBMITTED, UNDER_REVIEW, APPROVED)

    /** DRAFT and REJECTED are editable on the backend; everything else is immutable. */
    val EDITABLE: Set<String> = setOf(DRAFT, REJECTED)

    fun isEditable(status: String?): Boolean = status in EDITABLE

    fun isReadOnly(status: String?): Boolean = status != null && status !in EDITABLE

    fun isOperationallySatisfied(status: String?): Boolean = status in OPERATIONALLY_SATISFIED
}

/**
 * Operations Dashboard's `booking_source` vocabulary, restricted to the three values a Minor
 * Schedule checksheet can legitimately produce. Copied verbatim from Operations Dashboard's own
 * booking_creation_service (LOG_BOOK/TEST_BEFORE/SCHEDULE_INSPECTION/TEST_AFTER/MANUAL) - LOG_BOOK
 * (Shed In) and MANUAL are deliberately absent because no checksheet screen can ever be one of them.
 *
 * Additive only: nothing below changes any existing Minor Schedule rule. These are pure functions
 * over the constants already declared in this file.
 */
object BookingSource {
    const val TEST_BEFORE = "TEST_BEFORE"
    const val TEST_AFTER = "TEST_AFTER"
    // Deliberately ABSENT: SCHEDULE_INSPECTION. Minor Inspection checksheets never raise bookings
    // (booking ownership), and LOG_BOOK belongs to the Operations Dashboard.

    // Deliberately ABSENT: TRIP_INSPECTION and GENERAL_CHECKING. Operations Dashboard's
    // booking_source vocabulary is LOG_BOOK / TEST_BEFORE / SCHEDULE_INSPECTION / TEST_AFTER /
    // MANUAL (app/schemas/booking_pool.py:18), and its DB CHECK constraint additionally allows only
    // SPECIAL_CHECKING (app/db/models.py:225-229). Neither TI nor GC exists there, and neither
    // exists as a BL-DCMS checksheet type either - see
    // com.checksheet.android.domain.booking (BookingAvailability.kt). No local-only value
    // is invented for them: a booking carrying one could never be accepted by any backend.
}

/**
 * The checksheet/performa types on which an "Add Booking" affordance may be offered.
 *
 * The brief's intended set is TEST_BEFORE (TB), TEST_AFTER (TA), TRIP_INSPECTION (TI) and
 * GENERAL_CHECKING (GC). Only the first two are representable:
 *
 *  * TB and TA are real, authoritative BL-DCMS workflow-stage values
 *    (backend/app/schemas/checksheet_header.py:22) with real Operations Dashboard booking sources.
 *  * TI and GC do **not** exist anywhere in the BL-DCMS backend domain model, and do not exist as
 *    Operations Dashboard booking sources. They are therefore not in this set, and no placeholder
 *    value stands in for them. See
 *    com.checksheet.android.domain.booking (BookingAvailability.kt).
 *
 * SCHEDULE_INSPECTION is deliberately EXCLUDED. It is the Minor workflow's own "Inspection" stage
 * and is **not** TRIP_INSPECTION - the two are different concepts that merely read alike, and
 * treating SI as if it were TI would put an Add Booking button on exactly the IA/IB/IC inspection
 * checksheets the brief says must not have one.
 */
val BOOKING_ELIGIBLE_CHECKSHEET_TYPES: Set<String> =
    setOf(WorkflowStageType.TEST_BEFORE, WorkflowStageType.TEST_AFTER)

/**
 * Whether an "Add Booking" affordance may be offered on a checksheet screen.
 *
 * Derived exclusively from authoritative checksheet-type metadata already flowing into
 * ChecksheetViewModel: [workflowStageType] is the backend's own `workflow_stage_type` value, taken
 * verbatim from the nav route the Minor Schedule workspace built out of backend applicability data.
 * Never from template name text, and never from a substring match.
 *
 * False for every checksheet the brief excludes:
 *  * Minor SCHEDULE_INSPECTION (the IA/IB/IC inspection checksheets) - not in
 *    [BOOKING_ELIGIBLE_CHECKSHEET_TYPES].
 *  * IOH / TOH and every other Major checksheet - they carry no scheduleFamily and no
 *    workflowStageType at all, so they fail both halves of this check.
 */
fun isBookingEligible(scheduleFamily: String?, workflowStageType: String?): Boolean =
    scheduleFamily == ScheduleFamily.MINOR && workflowStageType in BOOKING_ELIGIBLE_CHECKSHEET_TYPES

/**
 * The Operations Dashboard `booking_source` implied by the workflow stage the technician is
 * currently working in. The technician never picks this. Null for any stage outside the Minor
 * Schedule workflow (including a null stage, i.e. a Major checksheet).
 */
fun bookingSourceFor(workflowStageType: String?): String? = when (workflowStageType) {
    WorkflowStageType.TEST_BEFORE -> BookingSource.TEST_BEFORE
    WorkflowStageType.TEST_AFTER -> BookingSource.TEST_AFTER
    // SCHEDULE_INSPECTION and everything else: no checksheet-derived booking exists.
    else -> null
}

/** Result of asking "can the technician open this Test After checksheet right now?" */
sealed class TestAfterAvailability {
    object Unlocked : TestAfterAvailability()

    /**
     * [reason] is user-facing copy. Per the task brief, TA-locked messaging must never mention
     * digital signature/DSC as the unlock requirement - only that Test Before must be submitted.
     */
    data class Locked(val reason: String) : TestAfterAvailability()
}

/**
 * LEGACY - superseded by the server-authoritative work queue (GET
 * /shed-visits/{id}/checksheet-work, see com.checksheet.android.data.model.CheckAvailability and
 * com.checksheet.android.ui.minorschedule.MinorScheduleViewModel). Production Test After
 * availability now comes verbatim from `CheckAvailability.available` /
 * `CheckAvailability.lockedReason` on that response - the backend's rule also spans every OTHER
 * section's required Minor Inspection checksheets, which this client-only function (fed by a
 * single Test Before status) cannot see and therefore cannot reproduce correctly. This function is
 * retained ONLY because [MinorScheduleWorkflowTest] still exercises it directly and the task brief
 * requires never weakening a test to delete dead code - it must not be called from any production
 * code path.
 *
 * Original doc (task brief item 5): unlocked once the corresponding Test Before checksheet is at
 * least SUBMITTED (SUBMITTED/UNDER_REVIEW/APPROVED all count - APPROVED/digital signature is NOT
 * required). If Test Before does not exist yet, or exists only as DRAFT, or has regressed to
 * REJECTED, Test After is locked.
 */
fun computeTestAfterAvailability(tbStatus: String?): TestAfterAvailability =
    if (ChecksheetStatus.isOperationallySatisfied(tbStatus)) {
        TestAfterAvailability.Unlocked
    } else {
        TestAfterAvailability.Locked(reason = "Available after Test Before is submitted")
    }

/**
 * Task brief items 3/9: "if a DRAFT or REJECTED checksheet already exists for the applicable
 * visit/stage/template, reopen that same instance rather than creating a new one." [candidates]
 * should already be scoped to the same locomotive + shed visit + workflow stage (via
 * ChecksheetRepository.getChecksheets' shedVisitId/workflowStageType filters) - this function only
 * narrows further to the specific template and picks the reusable (editable) row, if any.
 *
 * The backend's own visit/stage/template combination is expected to be unique in practice (one
 * checksheet per applicability item per visit), so at most one editable candidate should ever be
 * found; if more than one somehow is, the most recently modified/created one is preferred so the
 * technician always reopens their latest work rather than an older duplicate. This is
 * read-only client-side selection over backend-returned data - it never creates, merges, or
 * deletes anything itself.
 */
fun selectReusableChecksheet(candidates: List<ChecksheetSummary>, templateId: Int): ChecksheetSummary? =
    candidates
        .asSequence()
        .filter { it.templateId == templateId }
        .filter { ChecksheetStatus.isEditable(it.status) }
        .sortedWith(
            compareByDescending<ChecksheetSummary> { it.createdAt ?: "" }
        )
        .firstOrNull()

/** One row of the Test Before / Test After comparison table (task brief item 6). */
data class TbTaComparisonRow(
    val fieldKey: String,
    val checkpointLabel: String,
    /** Read-only reference value from the Test Before checksheet; null if TB has no value/field. */
    val testBeforeValue: String?,
    /** The Test After checksheet's own (independently editable elsewhere) current value. */
    val testAfterValue: String?
)

/**
 * Adapts a Test After screen's *live* in-memory form state (field id -> currently-typed value)
 * into the same [ChecksheetFieldValueDetail] shape [buildTbTaComparisonRows] expects, using the
 * already-loaded template's field metadata for label/key/order. This is what lets the comparison
 * table always reflect what the technician is typing right now, without this module needing its
 * own parallel copy of the Test After values.
 */
fun toComparisonValues(fields: List<TemplateField>, values: Map<Int, String>): List<ChecksheetFieldValueDetail> =
    fields.map { field ->
        ChecksheetFieldValueDetail(
            fieldId = field.id,
            fieldLabel = field.fieldLabel,
            fieldKey = field.fieldKey,
            fieldType = field.fieldType,
            displayOrder = field.displayOrder,
            required = field.required,
            fieldValue = values[field.id]
        )
    }

/**
 * Builds the Checkpoint | TB value (read-only) | TA value rows for the comparison view. Matching
 * is by field_key (the template field's stable identifier, shared by both checksheets whenever
 * they use the same template - which they always do here, since Test Before and Test After for a
 * given equipment resolve to applicability rows sharing the same section/equipment/technology).
 * This function only *reads* both lists and produces display rows - it never copies a Test Before
 * value into the Test After side or mutates either list, per the task brief's "never
 * prefill/copy/overwrite" instruction. The Test After values shown here come from whatever
 * [testAfterValues] the caller passed in (the live, independently-editable form state or the
 * freshly-fetched detail), not from [testBeforeValues].
 */
fun buildTbTaComparisonRows(
    testBeforeValues: List<ChecksheetFieldValueDetail>,
    testAfterValues: List<ChecksheetFieldValueDetail>
): List<TbTaComparisonRow> {
    val tbByKey = testBeforeValues.associateBy { it.fieldKey }
    val taByKey = testAfterValues.associateBy { it.fieldKey }
    val orderedKeys = LinkedHashSet<String>().apply {
        addAll(testAfterValues.sortedBy { it.displayOrder }.map { it.fieldKey })
        addAll(testBeforeValues.sortedBy { it.displayOrder }.map { it.fieldKey })
    }
    return orderedKeys.map { key ->
        val ta = taByKey[key]
        val tb = tbByKey[key]
        TbTaComparisonRow(
            fieldKey = key,
            checkpointLabel = ta?.fieldLabel ?: tb?.fieldLabel ?: key,
            testBeforeValue = tb?.fieldValue,
            testAfterValue = ta?.fieldValue
        )
    }
}

/**
 * Task brief item 10: the workspace's own state vocabulary for one applicable checksheet -
 * "Available, Draft, Submitted, Under Review, Rejected, Approved, Locked". Distinct from
 * [ChecksheetStatus] (the backend's raw status strings) because AVAILABLE (no checksheet exists
 * yet) and LOCKED (Test After gated on Test Before) have no backend status of their own.
 */
enum class WorkItemState {
    AVAILABLE, DRAFT, SUBMITTED, UNDER_REVIEW, REJECTED, APPROVED, LOCKED
}

/**
 * User-facing reason used when an applicability row the backend returned carries no section_id
 * (the resolver's `section_id` is `Optional[int]` - see ResolvedApplicableTemplate). Such a row
 * cannot be opened, because the checksheet route requires a section id as a path segment and the
 * create/update contract (ChecksheetHeaderCreateRequest.section_id) requires a real one. The work
 * item is still *shown* (so an incomplete backend configuration is visible rather than silently
 * swallowed) but is rendered in the existing [WorkItemState.LOCKED] state with this distinct
 * reason. No section id is ever inferred, defaulted or fabricated here.
 *
 * LOCKED is deliberately reused rather than a new enum constant being added: LOCKED already means
 * exactly "present, listed, not openable right now, with a reason string explaining why", the
 * screen's tap-gating (`state == LOCKED` -> no onClick) and the stage roll-up already handle it,
 * and a new state would have forced changes in four presentation files for no behavioural gain.
 */
const val MISSING_SECTION_REASON: String =
    "Unavailable - this checksheet is not mapped to a section. Contact your supervisor."

/**
 * Maps a backend checksheet status string (or null, meaning no checksheet exists yet) to the
 * workspace's own [WorkItemState] vocabulary. Public because the server-driven work queue mapping
 * (com.checksheet.android.ui.minorschedule.MinorScheduleViewModel, which maps
 * com.checksheet.android.data.model.CheckAvailability/InspectionWorkItem.existingStatus onto
 * [MinorScheduleWorkItem]) reuses this exact rule rather than duplicating it - "LOCKED" itself is
 * never derived here, since only the caller knows whether a stage is server-locked.
 */
fun deriveWorkItemState(status: String?): WorkItemState = when (status) {
    ChecksheetStatus.DRAFT -> WorkItemState.DRAFT
    ChecksheetStatus.SUBMITTED -> WorkItemState.SUBMITTED
    ChecksheetStatus.UNDER_REVIEW -> WorkItemState.UNDER_REVIEW
    ChecksheetStatus.REJECTED -> WorkItemState.REJECTED
    ChecksheetStatus.APPROVED -> WorkItemState.APPROVED
    else -> WorkItemState.AVAILABLE
}

/**
 * One applicable checksheet in the Minor Schedule workspace (task brief item 2/10): a single
 * (technology, MINOR, scheduleVariant, workflowStageType) applicability row, crossed with whatever
 * checksheet (if any) already exists for it on this shed visit.
 */
data class MinorScheduleWorkItem(
    val applicabilityId: Int,
    val templateId: Int,
    val templateName: String,
    /**
     * Null when the resolver returned an applicability row with no section_id. Mirrors the
     * backend contract (Optional[int]); a null here always means [state] is
     * [WorkItemState.LOCKED] with [lockedReason] == [MISSING_SECTION_REASON], so no caller can
     * navigate into a checksheet route with a missing section path segment.
     */
    val sectionId: Int?,
    val equipmentId: Int?,
    val isRequired: Boolean,
    val workflowStageType: String,
    val state: WorkItemState,
    /** Null until a checksheet has actually been created on the backend for this item. */
    val existingChecksheetId: Int? = null,
    val rejectionReason: String? = null,
    /** User-facing copy for [WorkItemState.LOCKED] - never mentions digital signature. */
    val lockedReason: String? = null,
    /**
     * Minor Inspection directory equipment (the PHYSICAL slot, e.g. Pantograph PT-1). Server-provided;
     * null for Test Before / Test After and anything outside the directory.
     */
    val minorInspectionEquipmentId: Int? = null,
    /** The slot's own label ("Pantograph PT-1"), without any performa suffix. */
    val slotLabel: String? = null,
    /**
     * Set only when the slot has alternative performas (e.g. the pantograph type). Items sharing a
     * [minorInspectionEquipmentId] and carrying a variant are ONE requirement; see
     * [groupInspectionItems].
     */
    val performaVariant: String? = null
)

/**
 * LEGACY - superseded by the server-authoritative work queue. [MinorScheduleViewModel] no longer
 * calls this: it maps GET /shed-visits/{id}/checksheet-work's own CheckAvailability/
 * InspectionWorkItem rows directly onto [MinorScheduleWorkItem] (reusing [deriveWorkItemState]),
 * since the backend now performs applicability resolution, section-ownership scoping, and Test
 * After gating itself. Retained only because [MinorScheduleWorkflowTest] still exercises it and the
 * task brief requires never weakening a test to delete dead code.
 *
 * Combines one stage's applicability resolution with the checksheets that already exist for this
 * locomotive + shed visit + stage (task brief items 3/7/9) into the list of [MinorScheduleWorkItem]
 * the workspace screen renders for that stage. Pure/deterministic given its inputs - all network
 * calls happen in the caller, never here, so this is unit-testable without any repository/fake server.
 *
 * [tbStatusForItem] is consulted only for TEST_AFTER items (ignored otherwise) - it should resolve
 * a matching Test Before checksheet's status by (sectionId, equipmentId), since Test Before and
 * Test After for the same equipment are not guaranteed to share the same template_id, only the
 * same section/equipment/technology context that applicability resolution is keyed on.
 */
fun buildWorkItems(
    applicableTemplates: List<ResolvedApplicableTemplate>,
    existingChecksheets: List<ChecksheetSummary>,
    workflowStageType: String,
    tbStatusForItem: (sectionId: Int?, equipmentId: Int?) -> String? = { _, _ -> null }
): List<MinorScheduleWorkItem> =
    applicableTemplates.map { applicability ->
        val existing = existingChecksheets
            .filter { it.templateId == applicability.templateId }
            .maxByOrNull { it.createdAt ?: "" }

        // Defensive, additive guard (no workflow rule changed): an applicability row without a
        // section_id cannot produce an openable checksheet, so it is surfaced honestly as LOCKED
        // with MISSING_SECTION_REASON instead of crashing or inventing a section id. This is
        // checked before the Test After gate so a section-less TA row never reaches the TB lookup.
        if (applicability.sectionId == null) {
            return@map MinorScheduleWorkItem(
                applicabilityId = applicability.applicabilityId,
                templateId = applicability.templateId,
                templateName = applicability.templateName ?: applicability.templateCode ?: "Checksheet",
                sectionId = null,
                equipmentId = applicability.equipmentId,
                isRequired = applicability.isRequired,
                workflowStageType = workflowStageType,
                state = WorkItemState.LOCKED,
                existingChecksheetId = existing?.id,
                rejectionReason = existing?.rejectionReason,
                lockedReason = MISSING_SECTION_REASON
            )
        }

        if (workflowStageType == WorkflowStageType.TEST_AFTER) {
            val tbStatus = tbStatusForItem(applicability.sectionId, applicability.equipmentId)
            val availability = computeTestAfterAvailability(tbStatus)
            if (availability is TestAfterAvailability.Locked) {
                return@map MinorScheduleWorkItem(
                    applicabilityId = applicability.applicabilityId,
                    templateId = applicability.templateId,
                    templateName = applicability.templateName ?: applicability.templateCode ?: "Checksheet",
                    sectionId = applicability.sectionId,
                    equipmentId = applicability.equipmentId,
                    isRequired = applicability.isRequired,
                    workflowStageType = workflowStageType,
                    state = WorkItemState.LOCKED,
                    existingChecksheetId = existing?.id,
                    rejectionReason = existing?.rejectionReason,
                    lockedReason = availability.reason
                )
            }
        }

        MinorScheduleWorkItem(
            applicabilityId = applicability.applicabilityId,
            templateId = applicability.templateId,
            templateName = applicability.templateName ?: applicability.templateCode ?: "Checksheet",
            sectionId = applicability.sectionId,
            equipmentId = applicability.equipmentId,
            isRequired = applicability.isRequired,
            workflowStageType = workflowStageType,
            state = deriveWorkItemState(existing?.status),
            existingChecksheetId = existing?.id,
            rejectionReason = existing?.rejectionReason,
            lockedReason = null
        )
    }
