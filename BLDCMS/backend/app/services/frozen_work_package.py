"""A MINOR shed visit's frozen work package is its authoritative checksheet scope.

Operations Dashboard snapshots a visit's work package when it is generated (normally at Shed In)
and never re-resolves it. BL-DCMS used to resolve LIVE applicability on every request, so a
configuration change made while a visit was open changed that visit: a newly seeded section
appeared in the technician's work list and joined the Test After gate, and a template deactivated
by hand vanished from a visit whose package still required it (the 2026-09-22 template-324
incident: four visits left with a required checksheet nobody could open).

For a visit that has a frozen package, everything visit-scoped here follows the package instead:

  * the Android work list (checksheet-work) - Test Before, Test After and Inspection items;
  * the Test After gate - which Inspection requirements must be satisfied, and whether the
    Inspection configuration counts as complete (the package's own recorded flag);
  * checksheet creation - a requirement outside the package is refused; a PINNED requirement stays
    creatable even if its template or its applicability was deactivated after Shed In.

The exception is scoped to the pinned requirement of that visit only: nothing is reactivated
globally, and a new visit is resolved from the current, live configuration and then frozen in turn.
Per-visit overrides made in Pending Checksheets (Optional / Deactivated / Under AMC) are part of the
package and are honoured. An UNDER AMC requirement stays in the package but is never offered as work:
active() keeps it, workable() does not, and the work list and creation guard use workable(). A visit with no package yet (Shed In could not reach BL-DCMS) is resolved live,
exactly as its package would be generated.

Minor Inspection slots with alternative performas (e.g. pantograph makes) are frozen as ONE
requirement per slot. The slot is the pinned identity: its live alternative performas stay offered
alongside the pinned performa, and a slot that is not in the package is never offered.
"""

from datetime import datetime, timezone
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.models.checksheet_template import ChecksheetTemplate
from app.services import operations_dashboard_client
from app.services.checksheet_template_applicability_service import resolve_applicable_templates

SCHEDULE_INSPECTION = "SCHEDULE_INSPECTION"
NOT_IN_FROZEN_PACKAGE = "NOT_IN_FROZEN_WORK_PACKAGE"
#: A requirement that IS in the package but is contracted out. Distinct from the code above:
#: "not your visit's work" and "your visit's work, but not yours" need different messages.
REQUIREMENT_UNDER_AMC = "REQUIREMENT_UNDER_AMC"
UNDER_AMC_MESSAGE = (
    "This checksheet is under AMC and is not assigned to workshop technicians."
)


@dataclass(frozen=True)
class FrozenRequirement:
    requirement_id: int
    workflow_stage_type: str | None
    template_id: int
    applicability_id: int | None
    is_required: bool
    is_active: bool
    minor_inspection_equipment_id: int | None
    #: "Under AMC" (Operations Dashboard migration 014): an outside Firm maintains this equipment
    #: under contract on THIS visit, so no workshop technician owes a checksheet for it.
    #
    # LAST, and keyword-defaulted, on purpose. Existing call sites construct this dataclass
    # POSITIONALLY (e.g. FrozenRequirement(1, "TEST_BEFORE", tpl, None, True, True, None)), so
    # inserting a field anywhere earlier silently shifts every argument after it - which is exactly
    # what happened on the first attempt: minor_inspection_equipment_id landed in under_amc and five
    # unrelated tests started refusing creation as AMC. Defaulting to False also means an older
    # Operations Dashboard that does not send the field keeps today's behaviour rather than excusing
    # work nobody excused.
    under_amc: bool = False
    section_id: int | None = None
    equipment_id: int | None = None
    maintenance_type: str | None = None
    #: PPIO Phase 2C - explicit lineage, sent by Operations Dashboard ONLY for a revised scope (package
    #: version >= 2). None = unrevised: every rule below is inert and behaviour is exactly as before.
    #: The (family, variant) schedules a form for this requirement may have been recorded under: the
    #: current one plus those of every requirement it continues (carried_from_requirement_id).
    evidence_schedules: frozenset | None = None
    #: Only evidence SUBMITTED at or after this instant satisfies it (fresh Test After / re-done
    #: incompatible inspection after a revision).
    evidence_not_before: datetime | None = None
    carried_from_requirement_id: int | None = None

    def accepts(self, header, *, for_satisfaction: bool = False) -> bool:
        """Whether checksheet `header` (ORM row or dict) may count for this requirement."""
        get = header.get if isinstance(header, dict) else (lambda k: getattr(header, k, None))
        if self.evidence_schedules is not None and \
                (get("schedule_family"), get("schedule_variant")) not in self.evidence_schedules:
            return False
        if for_satisfaction and self.evidence_not_before is not None:
            submitted = get("submitted_at")
            if submitted is None:
                return False
            if submitted.tzinfo is None:
                submitted = submitted.replace(tzinfo=timezone.utc)
            if submitted < self.evidence_not_before:
                return False
        return True


@dataclass(frozen=True)
class FrozenPackage:
    frozen: bool
    configuration_complete: bool | None = None
    requirements: tuple[FrozenRequirement, ...] = field(default_factory=tuple)
    schedule_family: str | None = None
    #: Migration 094 / PPIO Phase 2C: the active package version = the visit's maintenance SCOPE identity
    #: (not the planning revision number), and whether it is a revised scope (version >= 2).
    package_version: int | None = None
    scope_revised: bool = False
    schedule_variant: str | None = None

    def active(self, stage: str) -> list[FrozenRequirement]:
        """The stage's requirements still in force for this visit (a per-visit Deactivated one is not).

        AMC rows ARE included here, deliberately. They remain part of the visit's frozen scope - that
        is what lets AMC be lifted and the requirement reappear, and what keeps the history honest
        about what was originally applicable. Callers that are deciding what a TECHNICIAN must do want
        workable() instead.
        """
        return [r for r in self.requirements if r.workflow_stage_type == stage and r.is_active]

    def workable(self, stage: str) -> list[FrozenRequirement]:
        """The stage's requirements a workshop technician is actually responsible for.

        active() minus the AMC rows. This is the list behind the Android work list, checksheet
        creation and every completion gate, so one definition decides all of them and none can
        disagree about whether an AMC item is still owed.
        """
        return [r for r in self.active(stage) if not r.under_amc]

    def inspection_requirement(self, minor_equipment_id: int | None, template_id: int) -> FrozenRequirement | None:
        for r in self.active(SCHEDULE_INSPECTION):
            if minor_equipment_id is not None and r.minor_inspection_equipment_id == minor_equipment_id:
                return r
            if r.minor_inspection_equipment_id is None and r.template_id == template_id:
                return r
        return None

    def stage_requirement(self, stage: str, template_id: int) -> FrozenRequirement | None:
        return next((r for r in self.active(stage) if r.template_id == template_id), None)


UNFROZEN = FrozenPackage(frozen=False)


@dataclass(frozen=True)
class PinnedRow:
    """Stands in for a ChecksheetTemplateApplicability row where the work list / Test After gate
    need one: same attributes, but is_required comes from the frozen package."""

    id: int | None
    template_id: int
    template: ChecksheetTemplate
    is_required: bool


def fetch(shed_visit_id: int | None) -> FrozenPackage:
    """The visit's frozen package, or UNFROZEN when it has none. Raises
    OperationsDashboardIntegrationError when Dashboard cannot answer (never guesses)."""
    if shed_visit_id is None:
        return UNFROZEN
    body = operations_dashboard_client.fetch_frozen_work_package(shed_visit_id)
    if not body.get("frozen"):
        return UNFROZEN
    return FrozenPackage(
        frozen=True,
        schedule_family=body.get("schedule_family"),
        package_version=body.get("package_version"),
        scope_revised=bool(body.get("scope_revised", False)),
        schedule_variant=body.get("schedule_variant"),
        configuration_complete=body.get("minor_inspection_configuration_complete"),
        requirements=tuple(
            FrozenRequirement(
                requirement_id=r["requirement_id"], workflow_stage_type=r["workflow_stage_type"],
                template_id=r["template_id"], applicability_id=r.get("applicability_id"),
                is_required=bool(r["is_required"]), is_active=bool(r["is_active"]),
                under_amc=bool(r.get("under_amc", False)),
                minor_inspection_equipment_id=r.get("minor_inspection_equipment_id"),
                section_id=r.get("section_id"), equipment_id=r.get("equipment_id"),
                maintenance_type=r.get("maintenance_type"),
                **_lineage_kwargs(r),
            )
            for r in body.get("requirements", [])
        ),
    )


def _lineage_kwargs(r: dict) -> dict:
    """PPIO Phase 2C lineage fields - present only for a revised scope."""
    if r.get("evidence_schedules") is None:   # absent or null: unrevised scope, no lineage rule
        return {}
    floor = r.get("evidence_not_before")
    if isinstance(floor, str):
        floor = datetime.fromisoformat(floor.replace("Z", "+00:00"))
    if floor is not None and floor.tzinfo is None:
        floor = floor.replace(tzinfo=timezone.utc)
    return {
        "evidence_schedules": frozenset(tuple(x) for x in (r.get("evidence_schedules") or [])),
        "evidence_not_before": floor,
        "carried_from_requirement_id": r.get("carried_from_requirement_id"),
    }


def scoped_rows(db: Session, package: FrozenPackage, technology: str, schedule_variant: str, stage: str,
                loco_model: str | None = None) -> list:
    """The rows a visit's work list / gate use for one stage: live applicability (model-scoped to the
    visit's locomotive, migration 053) when the visit has no frozen package; otherwise exactly the
    package's in-force requirements."""
    live = resolve_applicable_templates(
        db, technology=technology, schedule_family="MINOR", schedule_variant=schedule_variant,
        workflow_stage_type=stage, loco_model=loco_model,
    )
    if not package.frozen:
        return live

    rows, offered = [], set()
    for row in live:
        equipment_id = row.template.minor_inspection_equipment_id
        req = (package.inspection_requirement(equipment_id, row.template_id) if stage == SCHEDULE_INSPECTION
               else package.stage_requirement(stage, row.template_id))
        if req is not None and req.under_amc:
            # UNDER AMC: an outside Firm maintains this equipment under contract on this visit, so it
            # is not offered to a workshop technician at all. Dropped HERE, in the one place the work
            # list is built, rather than hidden in the Android UI - a device that never receives the
            # item cannot act on it, and an older app build needs no change.
            #
            # Marked as offered so the pinned-fallback loop below does not re-add it.
            offered.add(row.template_id)
            continue
        if req is not None and req.template_id != row.template_id and _is_later_version(db, row.template, req.template_id):
            # migrations/090: the live row is a NEWER VERSION of the template this visit pinned at Shed
            # In. The visit finishes on its pinned version (the fallback below offers it); offering the
            # new version as well would duplicate the requirement. Alternative performas of the same
            # slot are not versions of each other and are unaffected.
            offered.add(row.template_id)
            continue
        if req is not None:
            rows.append(PinnedRow(id=row.id, template_id=row.template_id, template=row.template, is_required=req.is_required))
            offered.add(row.template_id)
    # A pinned requirement whose template or applicability was deactivated after Shed In: still this
    # visit's work, scoped to this visit only.
    # workable(), not active(): an AMC requirement stays in the package - that is what lets AMC be
    # lifted and the work reappear - but it is never offered as work.
    for req in package.workable(stage):
        if req.template_id in offered:
            continue
        template = db.get(ChecksheetTemplate, req.template_id)
        if template is not None:
            rows.append(PinnedRow(id=req.applicability_id, template_id=req.template_id, template=template,
                                  is_required=req.is_required))
            offered.add(req.template_id)
    return rows


def _is_later_version(db: Session, template: ChecksheetTemplate, pinned_template_id: int) -> bool:
    """Whether `template` descends from `pinned_template_id` through previous_version_id."""
    seen = set()
    current = getattr(template, "previous_version_id", None)
    while current is not None and current not in seen:
        if current == pinned_template_id:
            return True
        seen.add(current)
        parent = db.get(ChecksheetTemplate, current)
        current = getattr(parent, "previous_version_id", None) if parent is not None else None
    return False


def configuration_complete(db: Session, package: FrozenPackage, technology: str) -> bool:
    """Whether the Inspection configuration counts as complete for this visit: the flag recorded on
    its frozen package, or the live answer when it has no package."""
    if package.frozen:
        return bool(package.configuration_complete)
    from app.services import minor_inspection_service

    return minor_inspection_service.inspection_stage_configuration_complete(db, technology)
