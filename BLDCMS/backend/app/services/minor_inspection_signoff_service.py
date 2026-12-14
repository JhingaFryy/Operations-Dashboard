"""Section-level Minor Inspection sign-off: readiness, pinning and the signing transaction.

THE RULE THIS MODULE OWNS. A Supervisor may sign their section's Minor Inspection for one shed
visit only when every REQUIRED equipment checksheet of that section, as recorded in the visit's
FROZEN work package, exists and is APPROVED. Approval of an individual Minor checksheet is a
review decision, not a signature (see checksheet_service.change_checksheet_status); the signature
happens once, here, over a single combined document.

FROZEN, NOT LIVE. "Required" always comes from the visit's frozen work package
(frozen_work_package.fetch), never from whatever templates happen to be active now. A template
seeded after this visit was frozen must not retroactively block a section that was already
complete, and a template deactivated since must not silently drop out of a section that still owes
it. When Operations Dashboard cannot answer, readiness FAILS CLOSED with an explicit reason - it
never guesses a requirement set, and it never falls back to live applicability for a visit that
has a package.

WHY READINESS IS RE-EVALUATED AT SIGNING TIME. Everything computed for the UI is advisory: between
rendering a Sign button and the sign request arriving, a technician can resubmit, a second
Supervisor can reject, or a checksheet can be edited. The signing transaction therefore recomputes
the whole rule from scratch under a row lock and pins the exact checksheet ids it verified, so the
signed PDF can never cover a different set than the one that satisfied the rule.
"""

import logging
from dataclasses import dataclass, field

from fastapi import HTTPException, status
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session, joinedload

from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.minor_inspection import MinorInspectionEquipment
from app.models.minor_inspection_signoff import (
    MODE_PER_CHECKSHEET_DSC,
    MODE_SECTION_SIGNOFF,
    STATUS_SIGNED,
    MinorInspectionSectionSignoff,
    ShedVisitChecksheetSignoffMode,
)
from app.models.user import User
from app.schemas.checksheet_header import ChecksheetStatus
from app.services import frozen_work_package
from app.services.operations_dashboard_client import OperationsDashboardIntegrationError

logger = logging.getLogger(__name__)

SCHEDULE_INSPECTION = "SCHEDULE_INSPECTION"

# Why a section is not signable. Returned to the UI verbatim so a Supervisor is told what is
# outstanding rather than just being shown a disabled button.
READY = "READY"
NOT_SECTION_SIGNOFF_VISIT = "NOT_SECTION_SIGNOFF_VISIT"
WORK_PACKAGE_UNAVAILABLE = "WORK_PACKAGE_UNAVAILABLE"
NOT_FROZEN = "NOT_FROZEN"
NO_REQUIREMENTS = "NO_REQUIREMENTS"
MISSING_CHECKSHEETS = "MISSING_CHECKSHEETS"
NOT_ALL_APPROVED = "NOT_ALL_APPROVED"
ALREADY_SIGNED = "ALREADY_SIGNED"
#: PPIO Phase 2C: a sign-off carried forward from an earlier scope no longer covers exactly the current
#: scope's evidence. Never reported as signed, and the section cannot be re-signed over it (fail closed).
SIGNOFF_SCOPE_MISMATCH = "SIGNOFF_SCOPE_MISMATCH"

_REASON_TEXT = {
    NOT_SECTION_SIGNOFF_VISIT: (
        "This visit predates the section sign-off workflow. Its Minor checksheets are approved "
        "and signed individually, exactly as before."
    ),
    WORK_PACKAGE_UNAVAILABLE: (
        "Operations Dashboard could not be reached, so this visit's frozen work package is "
        "unknown. Signing is blocked until it can be confirmed."
    ),
    NOT_FROZEN: "This visit has no frozen work package yet.",
    NO_REQUIREMENTS: "This section has no required inspection checksheets for this visit.",
    MISSING_CHECKSHEETS: "Some required checksheets for this section have not been started yet.",
    NOT_ALL_APPROVED: "Every required checksheet must be approved before the section can be signed.",
    ALREADY_SIGNED: "This section has already been signed.",
    SIGNOFF_SCOPE_MISMATCH: (
        "This section's sign-off was carried forward from an earlier schedule scope but no longer covers "
        "exactly the current scope's checksheets. It is not counted as signed; PPIO / engineering must "
        "review the revision before the section can be completed."
    ),
}


@dataclass(frozen=True)
class RequirementState:
    """One frozen requirement of this section, and the checksheet (if any) that satisfies it."""

    minor_inspection_equipment_id: int | None
    template_id: int
    equipment_name: str
    display_order: int
    checksheet_id: int | None
    checksheet_status: str | None
    rejection_reason: str | None
    requirement_id: int | None = None

    @property
    def satisfied(self) -> bool:
        return self.checksheet_status == ChecksheetStatus.APPROVED.value


@dataclass(frozen=True)
class SectionReadiness:
    shed_visit_id: int
    section_id: int
    reason: str
    requirements: tuple[RequirementState, ...] = field(default_factory=tuple)
    signoff: MinorInspectionSectionSignoff | None = None
    #: Equipment this section owes that is Under AMC - excluded from readiness and from the pinned
    #: checksheets, but NAMED in the signed document rather than silently absent. Carried on the
    #: readiness result because this is where the frozen package was already read; re-deriving it at
    #: render time could disagree with what readiness decided.
    amc_equipment: tuple[str, ...] = field(default_factory=tuple)

    #: PPIO Phase 2C: the current sign-off attests an EARLIER scope version and was carried forward
    #: because that scope is equivalent (verified against its pins on every evaluation).
    signoff_carried_forward: bool = False
    #: Requirements an Admin made OPTIONAL for this visit that this section owns. Shown in the section's
    #: list (with any checksheet already recorded) but never counted, pinned or blocking readiness.
    optional: tuple[RequirementState, ...] = field(default_factory=tuple)

    @property
    def ready(self) -> bool:
        return self.reason == READY

    @property
    def signed(self) -> bool:
        return (self.signoff is not None and self.signoff.status == STATUS_SIGNED
                and self.reason != SIGNOFF_SCOPE_MISMATCH)

    @property
    def total(self) -> int:
        return len(self.requirements)

    @property
    def approved(self) -> int:
        return sum(1 for r in self.requirements if r.satisfied)

    @property
    def reason_text(self) -> str | None:
        return _REASON_TEXT.get(self.reason)


# ======================================================================== cutover mode ==


def is_section_signoff_visit(db: Session, shed_visit_id: int | None) -> bool:
    """Whether this visit is governed by the section sign-off workflow.

    A visit with no marker row is an OLD visit and keeps per-checksheet DSC approval. This is the
    single gate that keeps historical visits - including any whose Minor checksheets were already
    individually signed - working exactly as they did before migration 076.
    """
    if shed_visit_id is None:
        return False
    row = db.get(ShedVisitChecksheetSignoffMode, shed_visit_id)
    return row is not None and row.mode == MODE_SECTION_SIGNOFF


def visit_has_minor_checksheets(db: Session, shed_visit_id: int) -> bool:
    """Whether this visit already holds ANY Minor Inspection equipment checksheet.

    Identified exactly as the schema defines it - minor_inspection_equipment_id IS NOT NULL, which
    chk_checksheet_minor_inspection_identity already ties to MINOR + SCHEDULE_INSPECTION - never by
    template or section name.
    """
    return (
        db.query(ChecksheetHeader)
        .filter(
            ChecksheetHeader.superseded_at.is_(None), ChecksheetHeader.shed_visit_id == shed_visit_id,
            ChecksheetHeader.minor_inspection_equipment_id.isnot(None),
        )
        .first()
        is not None
    )


def assign_signoff_mode(db: Session, shed_visit_id: int) -> str:
    """Decide ONCE which workflow governs a visit, and record it. Returns the mode in force.

    FAIL CLOSED, AND IN ONE PLACE. The production audit found many visits that are PARTLY
    individually signed - e.g. visit 25 (IC, M2-HR) with 17 required checksheets of which 9 already
    carry their own DSC. Such a visit must finish the way it started, because half its section is
    already signed under the old rules and the other half cannot be retro-fitted into one combined
    document. So the rule is: a visit that already holds ANY Minor Inspection checksheet is
    PER_CHECKSHEET_DSC, full stop.

    That check lives HERE rather than in the caller, so there is no way to opt a visit into the new
    workflow by calling the wrong function. An existing row is never rewritten in either direction -
    a mode is assigned once and is then immutable (the database enforces that too; see
    trg_signoff_mode_immutable in migrations/076).
    """
    existing = db.get(ShedVisitChecksheetSignoffMode, shed_visit_id)
    if existing is not None:
        return existing.mode

    if visit_has_minor_checksheets(db, shed_visit_id):
        # Pre-cutover visit. Recorded EXPLICITLY rather than left unmarked, so the distinction is
        # visible in the data instead of being inferred from an absent row.
        db.add(ShedVisitChecksheetSignoffMode(
            shed_visit_id=shed_visit_id, mode=MODE_PER_CHECKSHEET_DSC,
        ))
        return MODE_PER_CHECKSHEET_DSC

    db.add(ShedVisitChecksheetSignoffMode(
        shed_visit_id=shed_visit_id, mode=MODE_SECTION_SIGNOFF,
    ))
    return MODE_SECTION_SIGNOFF


# ===================================================================== frozen scoping ==


def _requirement_section_id(
    db: Session, requirement, instance: ChecksheetHeader | None = None
) -> int | None:
    """Which section owes a frozen requirement.

    SNAPSHOT FIRST, LIVE ONLY AS A FALLBACK. If the visit already holds a checksheet for this
    requirement, that row's own section_id is the answer - it is a NOT NULL column written when
    the checksheet was created, so it records who owned the work at the time and nothing can
    move it afterwards.

    WHY THAT MATTERS. This used to read minor_inspection_equipment.section_id live, on the
    assumption that equipment never changes section. The Minor Inspection Equipment admin page
    makes that assumption false: moving one equipment would have re-sectioned every already
    frozen visit that still owed it - shifting requirements between sections, changing how many
    sections a visit needs signed, and leaving an already SIGNED section no longer covering what
    it signed. Operations Dashboard never had this problem because its frozen requirements carry
    section_id_snapshot / section_name_snapshot; this brings BL into line with that, using the
    column the schema already has rather than adding one.

    The live equipment section is still used where there is genuinely nothing to snapshot - a
    requirement the technician has not started yet - which is correct: an unstarted requirement
    SHOULD follow the current configuration, and that is exactly the "future work" the admin
    page is meant to affect.
    """
    if instance is not None:
        return instance.section_id
    if requirement.workflow_stage_type is None and requirement.section_id is not None:
        return requirement.section_id
    if requirement.minor_inspection_equipment_id is not None:
        equipment = db.get(MinorInspectionEquipment, requirement.minor_inspection_equipment_id)
        return equipment.section_id if equipment is not None else None
    template = db.get(ChecksheetTemplate, requirement.template_id)
    return template.section_id if template is not None else None


def _requirement_display(db: Session, requirement) -> tuple[str, int]:
    """(name, display_order) for a requirement, following the directory's own printed ordering -
    never alphabetical, and never the order rows happen to come back in."""
    if requirement.minor_inspection_equipment_id is not None:
        equipment = db.get(MinorInspectionEquipment, requirement.minor_inspection_equipment_id)
        if equipment is not None:
            return equipment.display_label, equipment.display_order
    template = db.get(ChecksheetTemplate, requirement.template_id)
    name = template.template_name if template is not None else f"Template {requirement.template_id}"
    # Section-wide requirements sort after the numbered equipment directory rather than colliding
    # with display_order 1.
    return name, 10_000 + requirement.template_id


def _instances_for_visit(db: Session, shed_visit_id: int, *, include_technician=False) -> list[ChecksheetHeader]:
    """Every Minor Inspection instance of the visit, across ALL sections.

    Deliberately not filtered by section: the instance is what DECIDES the requirement's
    section (see _requirement_section_id), so filtering by section first would assume the
    answer and would hide a checksheet whose equipment has since been moved.
    """
    return (
        db.query(ChecksheetHeader)
        .options(*([joinedload(ChecksheetHeader.technician)] if include_technician else []))
        .filter(
            ChecksheetHeader.superseded_at.is_(None), ChecksheetHeader.shed_visit_id == shed_visit_id,
            or_(ChecksheetHeader.workflow_stage_type == SCHEDULE_INSPECTION,
                and_(ChecksheetHeader.schedule_family == 'MAJOR', ChecksheetHeader.workflow_stage_type.is_(None))),
        )
        .all()
    )


def _match_instance(
    requirement, instances: list[ChecksheetHeader]
) -> ChecksheetHeader | None:
    """The checksheet satisfying one frozen requirement.

    Matched on the SAME identity the frozen package pins: the Minor Inspection equipment id where
    there is one (which is what uq_checksheet_minor_inspection_instance makes unique per visit and
    stage), otherwise the template id. Never on equipment name or template name.

    PPIO Phase 2C: on a revised scope a form counts only if it was recorded under a schedule this
    requirement's explicit lineage passed through (requirement.accepts - inert when unrevised).
    """
    accepts = getattr(requirement, "accepts", None)
    if accepts is not None:
        instances = [h for h in instances if accepts(h)]
    if requirement.workflow_stage_type is None:
        matches = [h for h in instances if h.schedule_family == 'MAJOR'
                   and h.workflow_stage_type is None and h.template_id == requirement.template_id
                   and h.section_id == requirement.section_id
                   and h.equipment_id == requirement.equipment_id
                   and (h.maintenance_type or None) == (requirement.maintenance_type or None)]
        return matches[0] if len(matches) == 1 else None
    if requirement.minor_inspection_equipment_id is not None:
        return next(
            (
                h for h in instances
                if h.minor_inspection_equipment_id == requirement.minor_inspection_equipment_id
            ),
            None,
        )
    return next(
        (
            h for h in instances
            if h.minor_inspection_equipment_id is None and h.template_id == requirement.template_id
        ),
        None,
    )


# ========================================================================== readiness ==


_NO_SIGNOFF_ROWS = object()


def evaluate_section(
    db: Session, shed_visit_id: int, section_id: int, package=None, *, instances=None,
    match_cache: dict | None = None, signoff_rows=_NO_SIGNOFF_ROWS,
) -> SectionReadiness:
    """Whether one section of one visit may be signed, and what is outstanding if not.

    `package` lets the signing transaction and a multi-section read model reuse one already-fetched
    frozen package instead of calling Operations Dashboard once per section.
    """
    # Read-model batching (review page): `signoff_rows` is the visit's sign-off rows already read in
    # THIS request, and `match_cache` memoises requirement -> (instance, owning section) for one
    # visit's package and instances. Both live only for the request; signing never passes them.
    if signoff_rows is not _NO_SIGNOFF_ROWS:
        signoff = next((r for r in signoff_rows if r.section_id == section_id and r.superseded_at is None), None)
    else:
        signoff = (
            db.query(MinorInspectionSectionSignoff)
            .filter(
                MinorInspectionSectionSignoff.shed_visit_id == shed_visit_id,
                MinorInspectionSectionSignoff.section_id == section_id,
                MinorInspectionSectionSignoff.superseded_at.is_(None),  # migration 094: current scope only
            )
            .first()
        )

    def matched(requirement):
        if match_cache is None:
            instance = _match_instance(requirement, instances)
            return instance, _requirement_section_id(db, requirement, instance)
        key = id(requirement)
        if key not in match_cache:
            instance = _match_instance(requirement, instances)
            match_cache[key] = (requirement, instance, _requirement_section_id(db, requirement, instance))
        return match_cache[key][1], match_cache[key][2]

    amc_names: list[str] = []
    optional_states: list[RequirementState] = []

    def result(reason: str, requirements=()) -> SectionReadiness:
        return SectionReadiness(
            shed_visit_id=shed_visit_id, section_id=section_id, reason=reason,
            requirements=tuple(requirements), signoff=signoff,
            amc_equipment=tuple(sorted(amc_names)),
            optional=tuple(sorted(optional_states, key=lambda r: (r.display_order, r.equipment_name))),
        )

    if not is_section_signoff_visit(db, shed_visit_id):
        return result(NOT_SECTION_SIGNOFF_VISIT)

    if package is None:
        try:
            package = frozen_work_package.fetch(shed_visit_id)
        except OperationsDashboardIntegrationError:
            # Fail closed and say so. Guessing the requirement set here would risk signing a
            # section that is not actually complete.
            logger.warning(
                "Frozen work package unavailable for shed_visit_id=%s - section %s readiness "
                "blocked.", shed_visit_id, section_id,
            )
            return result(WORK_PACKAGE_UNAVAILABLE)

    if not package.frozen:
        return result(NOT_FROZEN)

    if instances is None:
        instances = _instances_for_visit(db, shed_visit_id)

    requirements: list[RequirementState] = []
    for requirement in package.active(None if package.schedule_family == 'MAJOR' else SCHEDULE_INSPECTION):
        if requirement.under_amc:
            # Recorded for the document before being skipped, and only when it belongs to THIS
            # section - the same ownership test the workshop requirements below go through.
            instance, owner = matched(requirement)
            if owner == section_id:
                amc_names.append(_requirement_display(db, requirement)[0])
            # UNDER AMC: an outside Firm maintains this equipment under contract on this visit, so
            # no workshop technician owes a checksheet for it and it cannot be APPROVED by one.
            # Excluded from readiness entirely - a section of five requirements with one under AMC
            # becomes READY_TO_SIGN once the other four are approved.
            #
            # Excluded rather than treated as satisfied: it is not counted toward approved_count, it
            # never appears as a pinned checksheet, and the signed document says so explicitly
            # (see pdf_service). The Supervisor is not signing for the Firm's work.
            continue
        if not requirement.is_required:
            # Optional for this visit (an Admin marked it so in Pending Checksheets). It is real
            # work and still appears in the section's list, but it never blocks signing.
            instance, owner = matched(requirement)
            if owner == section_id:
                name, order = _requirement_display(db, requirement)
                optional_states.append(RequirementState(
                    minor_inspection_equipment_id=requirement.minor_inspection_equipment_id,
                    template_id=requirement.template_id, equipment_name=name, display_order=order,
                    checksheet_id=instance.id if instance else None,
                    checksheet_status=instance.status if instance else None,
                    rejection_reason=instance.rejection_reason if instance else None,
                    requirement_id=requirement.requirement_id))
            continue
        # Match FIRST, then ask which section owns it - the instance is the snapshot.
        instance, owner = matched(requirement)
        if owner != section_id:
            continue
        name, order = _requirement_display(db, requirement)
        status_value = instance.status if instance else None
        if (instance is not None and status_value == ChecksheetStatus.APPROVED.value
                and getattr(requirement, "evidence_not_before", None) is not None
                and not requirement.accepts(instance, for_satisfaction=True)):
            status_value = "SUBMITTED_BEFORE_REVISION"  # PPIO Phase 2C: never satisfies a re-done requirement
        requirements.append(
            RequirementState(
                minor_inspection_equipment_id=requirement.minor_inspection_equipment_id,
                template_id=requirement.template_id,
                equipment_name=name,
                display_order=order,
                checksheet_id=instance.id if instance else None,
                checksheet_status=status_value,
                rejection_reason=instance.rejection_reason if instance else None,
                requirement_id=requirement.requirement_id,
            )
        )

    requirements.sort(key=lambda r: (r.display_order, r.equipment_name))

    if signoff is not None and signoff.status == STATUS_SIGNED:
        carried = (getattr(package, "scope_revised", False) and package.package_version is not None
                   and (signoff.scope_version or 1) < package.package_version)
        if carried and not _carried_signoff_still_covers(db, signoff, requirements):
            logger.warning("SIGNOFF_SCOPE_MISMATCH visit=%s section=%s signoff=%s scope=%s package_version=%s",
                           shed_visit_id, section_id, signoff.id, signoff.scope_version, package.package_version)
            return result(SIGNOFF_SCOPE_MISMATCH, requirements)
        out = result(ALREADY_SIGNED, requirements)
        if carried:
            from dataclasses import replace
            out = replace(out, signoff_carried_forward=True)
        return out
    if not requirements:
        return result(NO_REQUIREMENTS, requirements)
    if any(r.checksheet_id is None for r in requirements):
        return result(MISSING_CHECKSHEETS, requirements)
    if not all(r.satisfied for r in requirements):
        return result(NOT_ALL_APPROVED, requirements)
    return result(READY, requirements)


def _carried_signoff_still_covers(db: Session, signoff: MinorInspectionSectionSignoff, requirements) -> bool:
    """A sign-off from an earlier scope version is valid for the current scope only when the exact
    checksheets it pinned are EXACTLY the current required evidence of the section (every one still
    current - superseded forms never reach `requirements` - and none added, removed or replaced)."""
    from app.models.minor_inspection_signoff import MinorInspectionSectionSignoffChecksheet

    pinned = {r.checksheet_header_id for r in db.query(MinorInspectionSectionSignoffChecksheet.checksheet_header_id)
              .filter(MinorInspectionSectionSignoffChecksheet.signoff_id == signoff.id).all()}
    current = {r.checksheet_id for r in requirements}
    return bool(pinned) and None not in current and pinned == current


def sections_for_visit(db: Session, shed_visit_id: int, package=None, *, instances=None) -> list[int]:
    """Every section that owes at least one REQUIRED Minor Inspection checksheet for this visit,
    from the frozen package. Returns [] when the package cannot be resolved - the caller decides
    whether that is an error or an empty view.

    Section ownership comes from the visit's own checksheets where they exist, exactly as in
    evaluate_section - so moving an equipment between sections cannot silently add or remove a
    section from a visit that is already under way.
    """
    if package is None:
        try:
            package = frozen_work_package.fetch(shed_visit_id)
        except OperationsDashboardIntegrationError:
            return []
    if not package.frozen:
        return []

    if instances is None:
        instances = _instances_for_visit(db, shed_visit_id)
    section_ids: list[int] = []
    for requirement in package.active(None if package.schedule_family == 'MAJOR' else SCHEDULE_INSPECTION):
        if not requirement.is_required or requirement.under_amc:
            continue
        section_id = _requirement_section_id(
            db, requirement, _match_instance(requirement, instances)
        )
        if section_id is not None and section_id not in section_ids:
            section_ids.append(section_id)
    return section_ids


# ================================================================== signed immutability ==


def signed_signoff_for_checksheet(
    db: Session, checksheet_id: int
) -> MinorInspectionSectionSignoff | None:
    """The SIGNED section sign-off that pins this checksheet, if any.

    Once a section is signed its constituent checksheets are immutable: they cannot be edited,
    rejected or resubmitted, because the signature is a cryptographic commitment to their exact
    content. Callers use this to refuse such an attempt rather than silently invalidating a
    signature.
    """
    from app.models.minor_inspection_signoff import MinorInspectionSectionSignoffChecksheet

    return (
        db.query(MinorInspectionSectionSignoff)
        .join(
            MinorInspectionSectionSignoffChecksheet,
            MinorInspectionSectionSignoffChecksheet.signoff_id == MinorInspectionSectionSignoff.id,
        )
        .filter(
            MinorInspectionSectionSignoffChecksheet.checksheet_header_id == checksheet_id,
            MinorInspectionSectionSignoff.status == STATUS_SIGNED,
        )
        .first()
    )


def ensure_checksheet_not_signed_off(db: Session, checksheet_id: int) -> None:
    """Raises 409 if this checksheet is already covered by a signed section sign-off."""
    signoff = signed_signoff_for_checksheet(db, checksheet_id)
    if signoff is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"This checksheet is part of the signed inspection for section "
                f"{signoff.section_name_snapshot} and can no longer be changed."
            ),
        )


def authorize_section(current_user: User, section_id: int) -> None:
    """A Supervisor may act only on their OWN section. Derived from the authenticated user row,
    never from anything the browser sent."""
    if current_user.role == "Admin":
        return
    if current_user.role != "Supervisor":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only supervisors can review or sign Minor Inspection sections.",
        )
    if current_user.section_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account has no assigned section. Contact an administrator.",
        )
    if current_user.section_id != section_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")


def load_pinned_checksheets(
    db: Session, signoff: MinorInspectionSectionSignoff
) -> list[ChecksheetHeader]:
    """The exact checksheets a sign-off covers, in the order they were signed in - read from the
    pinning table, never re-derived from a live section query."""
    from app.models.checksheet_value import ChecksheetValue
    from app.models.minor_inspection_signoff import MinorInspectionSectionSignoffChecksheet

    rows = (
        db.query(MinorInspectionSectionSignoffChecksheet)
        .filter(MinorInspectionSectionSignoffChecksheet.signoff_id == signoff.id)
        .order_by(MinorInspectionSectionSignoffChecksheet.display_order)
        .all()
    )
    if not rows:
        return []
    by_id = {
        h.id: h
        for h in db.query(ChecksheetHeader)
        .options(
            joinedload(ChecksheetHeader.template),
            joinedload(ChecksheetHeader.minor_inspection_equipment),
            joinedload(ChecksheetHeader.technician),
            joinedload(ChecksheetHeader.values).joinedload(ChecksheetValue.field),
        )
        .filter(ChecksheetHeader.id.in_([r.checksheet_header_id for r in rows]))
        .all()
    }
    return [by_id[r.checksheet_header_id] for r in rows if r.checksheet_header_id in by_id]
