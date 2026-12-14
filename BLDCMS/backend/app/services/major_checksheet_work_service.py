"""Major (IOH/TOH) branch of GET /shed-visits/{shed_visit_id}/checksheet-work.

Dispatched from app/services/checksheet_work_service.get_checksheet_work whenever a shed visit's
schedule_family is "MAJOR" (see app/domain/schedule_matrix.py). Deliberately a SEPARATE module
from Minor's own resolution code path, not a branch inside it: Major does not have (and must
never be forced through) Minor's TEST_BEFORE/SCHEDULE_INSPECTION/TEST_AFTER workflow-stage model
or the checksheet_template_applicability table backing it - see that table's own docstring/CHECK
constraints, which are schedule_family = 'MINOR' only, by design, and stay that way.

Major template resolution instead reuses BL-DCMS's older, still-live "legacy" model - the same
one app/services/checksheet_service.py's _ensure_equipment_technology_matches_locomotive and
_ensure_template_matches_selection already enforce at checksheet create/update time:

  * section_equipment_map: which Equipment rows belong to which Section, per locomotive
    Technology (display-style vocabulary, e.g. "3-Phase" - see
    section_equipment_map_service.normalize_technology).
  * checksheet_templates.equipment_id + .technology (+.maintenance_type where more than one
    active template exists for the same equipment+technology): which template(s) apply.

This was confirmed (see the BL-DCMS Phase audit this module was built for) to be how ALL 171
active templates resolve today - 167 by equipment_id (Pattern A/C below), 4 by section_id with
equipment_id NULL (Pattern B below) - and that work_type ("IOH"/"TOH") never filters which
template applies; it is header metadata only. This resolver therefore ignores schedule_variant
entirely when choosing a template - IOH and TOH resolve identically for the same section and
locomotive technology, per the task brief - schedule_family/schedule_variant are carried in the
response purely as visit context (see checksheet_work_service.py's base_kwargs), never consulted
here.

Existing-checksheet correlation IS done here, per shed visit and per requirement identity
(template + section + equipment + maintenance_type), so the shared-visibility rule applies to
Major exactly as it does to Minor: a requirement whose checksheet is already SUBMITTED /
UNDER_REVIEW / APPROVED for this visit is not returned as work to anyone, a DRAFT or REJECTED one
comes back with its id to resume, and applicability itself is untouched. See
app/services/checksheet_visibility_service.py for the rule and MAJOR_EXISTING_CHECKSHEET_NOTE
below for why correlating on anything other than shed_visit_id was rejected.
"""

from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.equipment import Equipment
from app.models.section_equipment_map import SectionEquipmentMap
from app.schemas.checksheet_work import (
    MajorDirectChecksheetItem,
    MajorEquipmentChoiceItem,
    MajorEquipmentTemplateItem,
    MajorMaintenanceTypeChoice,
)
from app.services import checksheet_visibility_service, frozen_work_package
from app.services.section_equipment_map_service import equipment_code_matches_locomotive_model, normalize_technology

# checksheet_header's own CHECK constraints (chk_checksheet_schedule_family: NULL or 'MINOR';
# chk_checksheet_schedule_variant: NULL or IA/IB/IC; chk_checksheet_workflow_stage_type: NULL or
# TEST_BEFORE/SCHEDULE_INSPECTION/TEST_AFTER; chk_checksheet_visit_integration_all_or_none: all
# four of shed_visit_id/schedule_family/schedule_variant/workflow_stage_type populated together
# or none) make it structurally impossible for a MAJOR checksheet to ever carry a shed_visit_id -
# it would need schedule_family='MAJOR' (rejected by constraint 1), a schedule_variant of
# 'IOH'/'TOH' (rejected by constraint 2), and SOME workflow_stage_type (rejected by constraint 3,
# and Major has no workflow stages to give it one of anyway). Confirmed against live data: all 80
# existing Major checksheet_header rows (69 TOH, 11 IOH) have shed_visit_id AND schedule_family
# NULL, and zero rows in the entire table have a visit link at all.
#
# SUPERSEDED (this phase): Major checksheets CAN now be linked to a shed visit -
# checksheet_header's chk_checksheet_visit_family_model has a MAJOR branch (shed_visit_id NOT NULL
# + schedule_family 'MAJOR' + variant IOH/TOH + workflow_stage_type NULL), and
# checksheet_service.create_checksheet has required a shed_visit_id on every new checksheet since
# the production reset phase. So existing-instance correlation IS done here now, strictly by
# shed_visit_id: the 80 legacy rows (shed_visit_id NULL) can never match, which is exactly the
# id-collision the older note below was protecting against. Correlating by
# (locomotive_id, work_type, equipment_id) - a heuristic that WOULD have attached an old visit's
# checksheet to a new one - remains rejected and is not used.
MAJOR_EXISTING_CHECKSHEET_NOTE = (
    "Major work items correlate to existing checksheets by shed_visit_id only. Legacy Major rows "
    "carry no shed_visit_id and therefore never attach to a current visit."
)

NO_CAPABILITY_MESSAGE_TEMPLATE = (
    "Section '{section_name}' has no Major (IOH/TOH) checksheet capability configured."
)
NOT_CONFIGURED_MESSAGE = (
    "No Major checksheet is configured for your section for this locomotive's technology yet."
)
AMBIGUOUS_MESSAGE = (
    "Multiple Major checksheet templates are configured for your section and this locomotive's "
    "technology without a way to disambiguate them. Contact an Administrator."
)


@dataclass
class MajorResolution:
    status: str  # "OK" | "NOT_CONFIGURED" | "AMBIGUOUS_CONFIGURATION" | "NO_CAPABILITY"
    message: str | None
    equipment_items: list[MajorEquipmentTemplateItem] = field(default_factory=list)
    choice_items: list[MajorEquipmentChoiceItem] = field(default_factory=list)
    direct_item: MajorDirectChecksheetItem | None = None

    @property
    def configured(self) -> bool:
        # Mirrors Minor's own configured=False-only-for-a-real-domain-gap rule (see
        # ChecksheetWorkResponse's docstring): NO_CAPABILITY is a per-section domain gap (this
        # section has no Major model at all), everything else means the domain/model exists even
        # when there happens to be nothing actionable for this locomotive right now.
        return self.status != "NO_CAPABILITY"


def _applicability_owned_template_ids(db: Session) -> set[int]:
    """Template ids that belong to the MINOR applicability model (today, only SHIFT's shared
    "3 Phase Loco Test Before / Test After" common page, template 179, mapped across
    IA/IB/IC x TEST_BEFORE/TEST_AFTER). These are equipment_id-NULL, section-owned templates too -
    structurally identical in shape to M6-HR's Pattern B templates - so they must be excluded from
    Major's equipment-less resolution below, or a SHIFT technician's Minor TB/TA performa would
    incorrectly surface as if it were a Major direct checksheet. Membership in
    checksheet_template_applicability (any row, active or not - this is about which model a
    template belongs to, not whether a particular mapping is currently active) is what
    distinguishes the two, generically, with nothing hardcoded about SHIFT by name."""
    return {
        template_id
        for (template_id,) in db.query(ChecksheetTemplateApplicability.template_id).distinct().all()
    }


def _section_has_equipment_model(db: Session, section_id: int) -> bool:
    return (
        db.query(SectionEquipmentMap.id)
        .filter(SectionEquipmentMap.section_id == section_id, SectionEquipmentMap.is_active.is_(True))
        .first()
        is not None
    )


def _section_has_equipmentless_model(db: Session, section_id: int, excluded_template_ids: set[int]) -> bool:
    query = db.query(ChecksheetTemplate.id).filter(
        ChecksheetTemplate.section_id == section_id,
        ChecksheetTemplate.equipment_id.is_(None),
        ChecksheetTemplate.is_active.is_(True),
    )
    if excluded_template_ids:
        query = query.filter(~ChecksheetTemplate.id.in_(excluded_template_ids))
    return query.first() is not None


# Default for callers that do not name a locomotive model: no model filtering (the pre-existing
# behaviour). Every production caller passes the visit locomotive's model explicitly.
ANY_LOCO_MODEL = object()


def _resolve_equipment_based(
    db: Session, section_id: int, technology: str | None, loco_model=ANY_LOCO_MODEL
) -> MajorResolution:
    """Pattern A (one template per equipment) and Pattern C (more than one, disambiguated by
    maintenance_type) - both handled generically here: which branch an equipment falls into is
    simply however many active, technology-matching templates it has, never a hardcoded
    equipment id.

    Locomotive model: in M4-HR the same equipment exists as separate records per model within one
    technology (bare code = WAG9HC, "_P7" = WAP-7 - see section_equipment_map_service). Only the
    records of THIS locomotive's model are work for it; the other model's records are rejected at
    create time (_ensure_equipment_technology_matches_locomotive), so offering them would produce
    requirements that can never be submitted. The same matcher the equipment list and the create
    check use decides it, and it leaves every other section untouched."""
    norm_tech = normalize_technology(technology)

    mapping_rows = (
        db.query(SectionEquipmentMap)
        .filter(SectionEquipmentMap.section_id == section_id, SectionEquipmentMap.is_active.is_(True))
        .all()
    )
    equipment_ids = sorted(
        {
            row.equipment_id
            for row in mapping_rows
            if normalize_technology(row.technology) == norm_tech
        }
    )
    if not equipment_ids:
        return MajorResolution(status="NOT_CONFIGURED", message=NOT_CONFIGURED_MESSAGE)

    equipment_by_id = {
        e.id: e
        for e in db.query(Equipment).filter(Equipment.id.in_(equipment_ids)).all()
    }
    if loco_model is not ANY_LOCO_MODEL:
        equipment_ids = [
            equipment_id for equipment_id in equipment_ids
            if equipment_id not in equipment_by_id
            or equipment_code_matches_locomotive_model(db, equipment_by_id[equipment_id], loco_model)
        ]

    equipment_items: list[MajorEquipmentTemplateItem] = []
    choice_items: list[MajorEquipmentChoiceItem] = []

    for equipment_id in equipment_ids:
        templates = (
            db.query(ChecksheetTemplate)
            .filter(
                ChecksheetTemplate.equipment_id == equipment_id,
                ChecksheetTemplate.is_active.is_(True),
            )
            .order_by(ChecksheetTemplate.id)
            .all()
        )
        matching = [t for t in templates if normalize_technology(t.technology) == norm_tech]
        if not matching:
            # No valid template for this equipment+technology - never returned as if it were
            # actionable (task brief item 4).
            continue

        equipment = equipment_by_id.get(equipment_id)
        equipment_name = equipment.equipment_name if equipment else None

        if len(matching) == 1:
            t = matching[0]
            equipment_items.append(
                MajorEquipmentTemplateItem(
                    equipment_id=equipment_id,
                    equipment_name=equipment_name,
                    template_id=t.id,
                    template_name=t.template_name,
                    maintenance_type=t.maintenance_type,
                )
            )
        else:
            choice_items.append(
                MajorEquipmentChoiceItem(
                    equipment_id=equipment_id,
                    equipment_name=equipment_name,
                    choices=[
                        MajorMaintenanceTypeChoice(
                            template_id=t.id,
                            template_name=t.template_name,
                            maintenance_type=t.maintenance_type,
                        )
                        for t in matching
                    ],
                )
            )

    if not equipment_items and not choice_items:
        return MajorResolution(status="NOT_CONFIGURED", message=NOT_CONFIGURED_MESSAGE)

    return MajorResolution(
        status="OK", message=None, equipment_items=equipment_items, choice_items=choice_items
    )


def _resolve_equipmentless(
    db: Session, section_id: int, technology: str | None, excluded_template_ids: set[int]
) -> MajorResolution:
    """Pattern B (e.g. M6-HR): resolves by section_id + locomotive technology directly, with no
    equipment chooser. Ambiguity (more than one active, technology-matching template) is returned
    as a controlled configuration state, never resolved by picking the first row."""
    norm_tech = normalize_technology(technology)

    query = db.query(ChecksheetTemplate).filter(
        ChecksheetTemplate.section_id == section_id,
        ChecksheetTemplate.equipment_id.is_(None),
        ChecksheetTemplate.is_active.is_(True),
    )
    if excluded_template_ids:
        query = query.filter(~ChecksheetTemplate.id.in_(excluded_template_ids))

    candidates = query.order_by(ChecksheetTemplate.id).all()
    matching = [t for t in candidates if normalize_technology(t.technology) == norm_tech]

    if not matching:
        return MajorResolution(status="NOT_CONFIGURED", message=NOT_CONFIGURED_MESSAGE)
    if len(matching) > 1:
        return MajorResolution(status="AMBIGUOUS_CONFIGURATION", message=AMBIGUOUS_MESSAGE)

    t = matching[0]
    return MajorResolution(
        status="OK",
        message=None,
        direct_item=MajorDirectChecksheetItem(template_id=t.id, template_name=t.template_name),
    )


def _apply_shared_visibility(
    db: Session, shed_visit_id: int | None, section_id: int, resolution: MajorResolution
) -> MajorResolution:
    """Removes requirements already settled for this visit, and stamps the ones still open with
    the row to resume. Applicability is NOT touched: this only decides what is actionable now.

    `shed_visit_id=None` (a caller resolving applicability outside a visit, e.g. the Major
    requirement resolver that snapshots what a visit requires) leaves the resolution untouched -
    that caller must see every requirement, settled or not.
    """
    if shed_visit_id is None or resolution.status != "OK":
        return resolution

    def instance(template_id: int, equipment_id: int | None, maintenance_type: str | None):
        return checksheet_visibility_service.find_major_instance(
            db, shed_visit_id, template_id, section_id, equipment_id, maintenance_type
        )

    equipment_items = []
    for item in resolution.equipment_items:
        header = instance(item.template_id, item.equipment_id, item.maintenance_type)
        if checksheet_visibility_service.is_settled(header):
            continue
        equipment_items.append(
            item.model_copy(update={
                "existing_checksheet_id": header.id if header else None,
                "existing_status": header.status if header else None,
            })
        )

    choice_items = []
    for choice_item in resolution.choice_items:
        # Each (template, maintenance_type) choice is its own requirement - a submitted GC
        # checksheet settles GC only, never the Overhaul one.
        open_choices = []
        for choice in choice_item.choices:
            header = instance(choice.template_id, choice_item.equipment_id, choice.maintenance_type)
            if checksheet_visibility_service.is_settled(header):
                continue
            open_choices.append(
                choice.model_copy(update={
                    "existing_checksheet_id": header.id if header else None,
                    "existing_status": header.status if header else None,
                })
            )
        if open_choices:
            choice_items.append(choice_item.model_copy(update={"choices": open_choices}))

    direct_item = resolution.direct_item
    if direct_item is not None:
        header = instance(direct_item.template_id, None, None)
        if checksheet_visibility_service.is_settled(header):
            direct_item = None
        else:
            direct_item = direct_item.model_copy(update={
                "existing_checksheet_id": header.id if header else None,
                "existing_status": header.status if header else None,
            })

    return MajorResolution(
        status=resolution.status,
        message=resolution.message,
        equipment_items=equipment_items,
        choice_items=choice_items,
        direct_item=direct_item,
    )


def resolve_major_checksheet_work(
    db: Session,
    section_id: int,
    section_name: str | None,
    technology: str | None,
    shed_visit_id: int | None = None,
    loco_model=ANY_LOCO_MODEL,
    pin_visit_id: int | None = None,
) -> MajorResolution:
    """Entry point for the Major branch. `section_id` is always the CALLING TECHNICIAN's own
    section (never a client-supplied value) - see checksheet_work_service.get_checksheet_work,
    which derives it from current_user, exactly like the Minor branch already does.

    `shed_visit_id` turns on the shared-visibility filter (see _apply_shared_visibility). It is
    omitted by callers that need the full applicability answer rather than today's actionable
    work - the Major requirement resolver that snapshots a visit's requirements, and the create
    path's own selection check, both of which must still see settled requirements.

    `loco_model` is the visit locomotive's model (locomotives.loco_model, or Loco Master's
    loco_type for the requirement snapshot); see _resolve_equipment_based.

    `pin_visit_id` (create path) applies only the version pinning of _pin_visit_versions without the
    shared-visibility filter; `shed_visit_id` implies it."""
    excluded_template_ids = _applicability_owned_template_ids(db)

    has_equipment_model = _section_has_equipment_model(db, section_id)
    has_equipmentless_model = _section_has_equipmentless_model(db, section_id, excluded_template_ids)

    if not has_equipment_model and not has_equipmentless_model:
        return MajorResolution(
            status="NO_CAPABILITY",
            message=NO_CAPABILITY_MESSAGE_TEMPLATE.format(section_name=section_name or "your section"),
        )

    if has_equipment_model:
        resolution = _resolve_equipment_based(db, section_id, technology, loco_model)
    else:
        resolution = _resolve_equipmentless(db, section_id, technology, excluded_template_ids)

    visit_id = shed_visit_id or pin_visit_id
    resolution = _pin_visit_versions(db, visit_id, resolution)
    resolution = _scope_to_frozen_package(db, visit_id, section_id, resolution)
    resolution = _hide_units_added_after_freeze(db, visit_id, resolution)
    return _apply_shared_visibility(db, shed_visit_id, section_id, resolution)


FROZEN_MAJOR_PACKAGE_INCONSISTENT = "FROZEN_MAJOR_PACKAGE_INCONSISTENT"


class FrozenMajorPackageInconsistentError(Exception):
    """A visit's frozen Major package names a template BL-DCMS cannot offer as that requirement
    (template missing, or its equipment does not match the requirement). Raised instead of quietly
    substituting live configuration: the package is the visit's scope, so the visit's work cannot be
    answered until the package or the template is repaired."""

    def __init__(self, shed_visit_id: int, requirement_id: int, template_id: int, reason: str):
        self.shed_visit_id, self.requirement_id, self.template_id, self.reason = (
            shed_visit_id, requirement_id, template_id, reason)
        super().__init__(
            f"Shed visit {shed_visit_id}: frozen Major requirement {requirement_id} (template {template_id}) "
            f"cannot be offered - {reason}. Contact an Administrator.")


def _requirement_in_section(db: Session, requirement, section_id: int) -> bool:
    """Which section owns a frozen Major requirement: its own section snapshot; for a row without one
    (never written by the current Operations Dashboard, handled rather than guessed), the template's
    section or any section mapping - active or not - of the template's equipment."""
    if requirement.section_id is not None:
        return requirement.section_id == section_id
    template = db.get(ChecksheetTemplate, requirement.template_id)
    if template is None:
        return False
    if template.equipment_id is None:
        return template.section_id == section_id
    return db.query(SectionEquipmentMap.id).filter(
        SectionEquipmentMap.section_id == section_id,
        SectionEquipmentMap.equipment_id == template.equipment_id,
    ).first() is not None


def _section_restructured_since_freeze(db: Session, section_requirements: list, section_id: int) -> bool:
    """Whether this section's Major equipment was restructured after the visit was frozen: some packaged
    requirement's equipment mapping in this section has been switched OFF (is_active false, no active
    mapping left - e.g. a combined checksheet replaced by split ones). Only then is the section scoped to
    its package. A mapping deleted outright is not a restructure here: that keeps today's behaviour.

    Why not every section: production packages already differ from live configuration for reasons
    unrelated to a restructure (sections configured after Shed In, a template deactivated by hand), and
    those visits have been worked on live configuration all along; scoping them would change open
    visits in sections nobody touched. A restructure is the case that cannot be served live - the
    visit's packaged equipment is gone from live resolution while replacement equipment appears."""
    for r in section_requirements:
        equipment_id = r.equipment_id
        if equipment_id is None:
            template = db.get(ChecksheetTemplate, r.template_id)
            equipment_id = template.equipment_id if template is not None else None
        if equipment_id is None:
            continue
        states = {active for (active,) in db.query(SectionEquipmentMap.is_active).filter(
            SectionEquipmentMap.section_id == section_id,
            SectionEquipmentMap.equipment_id == equipment_id,
        ).all()}
        if states and True not in states:
            return True
    return False


def _scope_to_frozen_package(
    db: Session, shed_visit_id: int | None, section_id: int, resolution: MajorResolution
) -> MajorResolution:
    """M4-HR Major split (decision 2a): when a section's Major equipment was restructured after a
    visit was frozen (_section_restructured_since_freeze - e.g. the combined M4-HR checksheets switched
    off in favour of split ones), that visit is offered exactly its packaged requirements for the
    section - the same rule Minor follows (frozen_work_package.scoped_rows) - so the restructure never
    changes the open visit:

      * a live item whose template is in the package (or, via _pin_visit_versions, a pinned earlier
        version of it) is kept;
      * a live item NOT in the package is dropped - no new checksheet appears in an existing visit;
      * a packaged requirement live resolution no longer returns (its mapping switched off after Shed
        In) is offered from the package itself - template, equipment and maintenance type as frozen,
        which is exactly the identity Operations Dashboard matches completion by;
      * a per-visit Deactivated or Under AMC requirement is not offered (workable rows only).

    No package (UNFROZEN) -> live resolution, exactly what Operations Dashboard generates for it. A
    package Dashboard cannot return raises OperationsDashboardIntegrationError (never a silent live
    fallback); a packaged template BL cannot offer raises FrozenMajorPackageInconsistentError.

    A section that was not restructured resolves exactly as before (live), and for a restructured one
    whose package equals live configuration the result is identical too, items in the same order.
    """
    if shed_visit_id is None or resolution.status not in ("OK", "NOT_CONFIGURED"):
        return resolution
    # A section can only have been restructured if it has a switched-off equipment mapping. Without
    # one (every section but a restructured one) nothing is fetched - no extra Operations Dashboard
    # call and no new dependency on it for ordinary Major work (migrations/090's rule).
    if db.query(SectionEquipmentMap.id).filter(
        SectionEquipmentMap.section_id == section_id, SectionEquipmentMap.is_active.is_(False)
    ).first() is None:
        return resolution
    package = frozen_work_package.fetch(shed_visit_id)
    if not package.frozen:
        return resolution
    if package.schedule_family not in (None, "MAJOR"):
        return resolution

    section_requirements = [
        r for r in package.requirements
        if r.workflow_stage_type is None and _requirement_in_section(db, r, section_id)
    ]
    if not _section_restructured_since_freeze(db, section_requirements, section_id):
        return resolution
    requirements = [r for r in section_requirements if r.is_active and not r.under_amc]
    packaged = {r.template_id: r for r in requirements}

    def lineage_hit(template_id: int) -> int | None:
        """The packaged template this offered template stands for (itself, or an earlier version)."""
        if template_id in packaged:
            return template_id
        return next((tid for tid in _version_lineage(db, template_id) if tid in packaged), None)

    covered: set[int] = set()
    equipment_items = []
    for item in resolution.equipment_items:
        hit = lineage_hit(item.template_id)
        if hit is not None:
            covered.add(hit)
            equipment_items.append(item)
    choice_items = []
    for choice_item in resolution.choice_items:
        kept = []
        for choice in choice_item.choices:
            hit = lineage_hit(choice.template_id)
            if hit is not None:
                covered.add(hit)
                kept.append(choice)
        if kept:
            choice_items.append(choice_item.model_copy(update={"choices": kept}))
    direct_item = resolution.direct_item
    if direct_item is not None:
        hit = lineage_hit(direct_item.template_id)
        if hit is None:
            direct_item = None
        else:
            covered.add(hit)

    # Packaged requirements live resolution no longer returns, grouped like live resolution would.
    missing_by_equipment: dict[int | None, list] = {}
    for r in requirements:
        if r.template_id in covered:
            continue
        template = db.get(ChecksheetTemplate, r.template_id)
        if template is None:
            raise FrozenMajorPackageInconsistentError(shed_visit_id, r.requirement_id, r.template_id,
                                                      "the template no longer exists")
        equipment_id = r.equipment_id if r.equipment_id is not None else template.equipment_id
        if template.equipment_id != equipment_id:
            raise FrozenMajorPackageInconsistentError(shed_visit_id, r.requirement_id, r.template_id,
                                                      "the template does not belong to the frozen equipment")
        missing_by_equipment.setdefault(equipment_id, []).append((r, template))

    names = {e.id: e.equipment_name for e in db.query(Equipment).filter(
        Equipment.id.in_([eid for eid in missing_by_equipment if eid is not None])).all()} if missing_by_equipment else {}
    for equipment_id, pairs in missing_by_equipment.items():
        if equipment_id is None:
            if direct_item is not None or len(pairs) > 1:
                raise FrozenMajorPackageInconsistentError(shed_visit_id, pairs[0][0].requirement_id, pairs[0][1].id,
                                                          "more than one equipment-less requirement for one section")
            r, template = pairs[0]
            direct_item = MajorDirectChecksheetItem(template_id=template.id, template_name=template.template_name)
            continue
        existing_choice = next((c for c in choice_items if c.equipment_id == equipment_id), None)
        existing_item = next((i for i in equipment_items if i.equipment_id == equipment_id), None)
        choices = [
            MajorMaintenanceTypeChoice(template_id=template.id, template_name=template.template_name,
                                       maintenance_type=r.maintenance_type if r.maintenance_type is not None
                                       else template.maintenance_type)
            for r, template in pairs
        ]
        if existing_choice is not None:
            existing_choice.choices = list(existing_choice.choices) + choices
        elif existing_item is None and len(choices) == 1:
            c = choices[0]
            equipment_items.append(MajorEquipmentTemplateItem(
                equipment_id=equipment_id, equipment_name=names.get(equipment_id), template_id=c.template_id,
                template_name=c.template_name, maintenance_type=c.maintenance_type))
        else:
            if existing_item is not None:
                equipment_items.remove(existing_item)
                choices = [MajorMaintenanceTypeChoice(template_id=existing_item.template_id,
                                                      template_name=existing_item.template_name,
                                                      maintenance_type=existing_item.maintenance_type)] + choices
            choice_items.append(MajorEquipmentChoiceItem(
                equipment_id=equipment_id, equipment_name=names.get(equipment_id), choices=choices))

    equipment_items.sort(key=lambda i: i.equipment_id)
    choice_items.sort(key=lambda i: i.equipment_id)
    if not equipment_items and not choice_items and direct_item is None:
        return MajorResolution(status="NOT_CONFIGURED", message=NOT_CONFIGURED_MESSAGE)
    return MajorResolution(status="OK", message=None, equipment_items=equipment_items,
                           choice_items=choice_items, direct_item=direct_item)


def _hide_units_added_after_freeze(db: Session, shed_visit_id: int | None, resolution: MajorResolution) -> MajorResolution:
    """Migration 098 / 100 (two units of one equipment): an equipment split into slot -1 / -2 adds a second equipment
    "<code>-2" with a copy of the existing template, in the same section and technology. A visit frozen BEFORE
    the split has only slot 1 in its package, so slot 2 is not offered there; a visit frozen after it has
    both and sees both. Decided purely by frozen-package membership:

      * only live items whose equipment codes share one base code ("SL" / "SL-2") are considered (no other
        section, and no Operations Dashboard call unless such a group exists);
      * a group in which the package names at least one template keeps those, and drops the others;
      * a dropped template the visit already holds a checksheet for is kept (filled work stays visible);
      * no package (UNFROZEN), a non-MAJOR package, or a group the package names none of: unchanged.
    """
    if shed_visit_id is None or resolution.status != "OK":
        return resolution
    # Units of one equipment are paired by EQUIPMENT CODE: slot 1 keeps the source code ("SL", "MVMT") and every added
    # unit carries "<code>-<n>" ("SL-2"). Codes are immutable identifiers; template and equipment NAMES are not (Admins
    # renumber them, e.g. "Checksheet for MVMT - 1"), so pairing by name silently stopped protecting frozen visits.
    import re as _re
    codes = {e.id: e.equipment_code for e in db.query(Equipment).filter(
        Equipment.id.in_([i.equipment_id for i in resolution.equipment_items if i.equipment_id is not None])).all()}
    groups: dict[str, list] = {}
    for item in resolution.equipment_items:
        code = codes.get(item.equipment_id)
        if not code:
            continue
        groups.setdefault(_re.sub(r"-\d+$", "", code), []).append(item)
    groups = {base: items for base, items in groups.items() if len(items) > 1}
    if not groups:
        return resolution
    package = frozen_work_package.fetch(shed_visit_id)
    if not package.frozen or package.schedule_family not in (None, "MAJOR"):
        return resolution
    packaged = {r.template_id for r in package.requirements if r.workflow_stage_type is None}

    def in_package(template_id: int) -> bool:
        return any(tid in packaged for tid in _version_lineage(db, template_id))

    candidates = [i.template_id for items in groups.values() for i in items if not in_package(i.template_id)]
    if not candidates:
        return resolution
    held = {tid for (tid,) in db.query(ChecksheetHeader.template_id).filter(
        ChecksheetHeader.shed_visit_id == shed_visit_id, ChecksheetHeader.template_id.in_(candidates)).distinct()}
    dropped = {i.template_id for items in groups.values() if any(in_package(x.template_id) for x in items)
               for i in items if not in_package(i.template_id) and i.template_id not in held}
    if not dropped:
        return resolution
    return MajorResolution(status=resolution.status, message=resolution.message,
                           equipment_items=[i for i in resolution.equipment_items if i.template_id not in dropped],
                           choice_items=resolution.choice_items, direct_item=resolution.direct_item)


def _version_lineage(db: Session, template_id: int) -> list[int]:
    """The template and every earlier version it was created from (previous_version_id), newest first."""
    lineage, current = [], db.get(ChecksheetTemplate, template_id)
    while current is not None and current.id not in lineage:
        lineage.append(current.id)
        prev = getattr(current, "previous_version_id", None)
        current = db.get(ChecksheetTemplate, prev) if prev else None
    return lineage


def _pin_visit_versions(db: Session, shed_visit_id: int | None, resolution: MajorResolution) -> MajorResolution:
    """migrations/090: an open visit finishes on the template VERSION it started with.

    Major work resolves live, so publishing a new version of a Major template would otherwise switch
    an open IOH/TOH visit to it mid-visit: a checksheet already started (or approved) on the previous
    version would stop settling the requirement, creating that version would be refused, and the
    visit's frozen work package - which Operations Dashboard matches by (stage, template_id) - would
    expect a version no longer offered. For each resolved template that HAS earlier versions, the
    visit's version is: the version of a checksheet the visit already has for it, else the version its
    frozen package pinned, else the live one.

    A template without earlier versions (every template until an Admin creates one) is returned
    untouched and no package is fetched, so existing behaviour is unchanged.
    """
    if shed_visit_id is None or resolution.status != "OK":
        return resolution
    package_cache: list[set[int]] = []

    def package_template_ids() -> set[int]:
        if not package_cache:
            try:
                package = frozen_work_package.fetch(shed_visit_id)
                package_cache.append({r.template_id for r in package.requirements if r.is_active}
                                     if package.frozen else set())
            except Exception:  # Dashboard unreachable: pin by the visit's own checksheets only
                package_cache.append(set())
        return package_cache[0]

    def pinned(template_id: int) -> ChecksheetTemplate | None:
        lineage = _version_lineage(db, template_id)
        if len(lineage) < 2:
            return None
        started = (db.query(ChecksheetHeader.template_id)
                   .filter(ChecksheetHeader.superseded_at.is_(None), ChecksheetHeader.shed_visit_id == shed_visit_id,
                           ChecksheetHeader.workflow_stage_type.is_(None),
                           ChecksheetHeader.template_id.in_(lineage))
                   .order_by(ChecksheetHeader.id).first())
        if started is not None:
            return db.get(ChecksheetTemplate, started[0]) if started[0] != template_id else None
        frozen = [tid for tid in lineage if tid in package_template_ids()]
        if frozen and frozen[0] != template_id:
            return db.get(ChecksheetTemplate, frozen[0])
        return None

    def swap(item):
        version = pinned(item.template_id)
        return item if version is None else item.model_copy(
            update={"template_id": version.id, "template_name": version.template_name})

    resolution.equipment_items = [swap(item) for item in resolution.equipment_items]
    for choice_item in resolution.choice_items:
        choice_item.choices = [swap(choice) for choice in choice_item.choices]
    if resolution.direct_item is not None:
        resolution.direct_item = swap(resolution.direct_item)
    return resolution
