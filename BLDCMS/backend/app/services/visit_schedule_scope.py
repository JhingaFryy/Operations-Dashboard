"""PPIO centralized planning, Phase 1: a shed visit's checksheet scope exists only once PPIO has
assigned its schedule, and a submission must still fall inside that scope.

WHAT CHANGED UPSTREAM. Shed In no longer carries a schedule. A locomotive is shed in UNPLANNED
(schedule_family/schedule_variant NULL in Operations Dashboard), and PPIO assigns the schedule
afterwards on the Schedule Planning page, which generates the visit's frozen work package and its
workflow stages in one transaction. Until then the visit has no checksheet scope at all.

WHAT THIS MODULE ENFORCES, SERVER-SIDE (never by frontend filtering):

  * creation - no checksheet can be created for an unplanned visit (the Android work list already
    shows "Awaiting schedule assignment by PPIO." and offers nothing, but a hand-made request must
    be refused too);
  * submission - DRAFT/REJECTED -> SUBMITTED re-checks, at the moment of submission, that
      - the visit is still active and planned,
      - the visit's schedule is still the schedule the checksheet was started under, and
      - for a MINOR visit with a frozen work package, an ACTIVE requirement of that package still
        covers this checksheet (same stage, and the same template or the same Minor Inspection
        equipment slot - the identity the creation guard pinned it to).
    Phase 1 cannot change a package or a schedule once assigned, so for every existing visit these
    hold by construction; the check exists so Phase 2's revisions inherit a submit-time guard that
    has already run in production, and so a stale device cannot submit against scope that is gone.

WHAT IT DELIBERATELY DOES NOT TOUCH (grandfathering):

  * a checksheet with no shed_visit_id (pre-correlation history);
  * a checksheet whose visit is no longer active - its behaviour is exactly what it was;
  * a MINOR visit with no frozen package (it resolves live, as before) and every MAJOR visit, whose
    creation guard is the Major resolver rather than the package - only the schedule checks apply;
  * Optional and Under AMC requirements are still IN the package and active, so they do not block.

FAILS CLOSED. If Operations Dashboard cannot be reached the submission is refused with 503 and
nothing changes - the server draft and the device's local draft are both preserved.

WORDING FOR APK 1.10. That build shows server text only for a known structured code or for a
plain-string detail containing a known fragment; anything else becomes "Unable to submit
checksheet." These refusals are therefore plain strings beginning "Schedule mismatch:", which 1.10
already renders as "This checksheet does not match the shed visit's schedule. Refresh your work
list." - and the refreshed work list then shows the PPIO planning message. No APK change needed.
"""

from __future__ import annotations

from fastapi import HTTPException, status

from app.core.logging import get_logger

logger = get_logger("app.services.visit_schedule_scope")

#: Shown by the Android work list (configured=false) and the BL Dashboard for an unplanned visit.
AWAITING_PPIO_MESSAGE = "Awaiting schedule assignment by PPIO."

SCHEDULE_INSPECTION = "SCHEDULE_INSPECTION"


def is_unplanned(visit) -> bool:
    """A visit PPIO has not yet planned. Derived from the nullable schedule columns - there is no
    stored 'unplanned' status (Phase 1 needs no migration)."""
    return not (getattr(visit, "schedule_family", None) or "").strip()


STAGE_EVIDENCE_TYPES = ("TEST_BEFORE", "TEST_AFTER")
MINOR_VARIANTS = ("IA", "IA0", "IB", "IC", "IC0")


def is_pre_planning_stage_evidence(obj) -> bool:
    """A Test Before / Test After checksheet recorded BEFORE PPIO planned the visit (migration 096): it
    carries the visit but NO schedule - none is invented. TB/TA performas do not vary between Minor
    variants (variant_independent_stage_templates proves that per locomotive before offering them)."""
    return (getattr(obj, "shed_visit_id", None) is not None and getattr(obj, "schedule_family", None) is None
            and getattr(obj, "schedule_variant", None) is None
            and getattr(obj, "workflow_stage_type", None) in STAGE_EVIDENCE_TYPES)


def is_stage_evidence(obj) -> bool:
    """A visit-correlated Minor-workflow Test Before / Test After checksheet, planned or pre-planning."""
    return (getattr(obj, "shed_visit_id", None) is not None
            and getattr(obj, "workflow_stage_type", None) in STAGE_EVIDENCE_TYPES
            and getattr(obj, "schedule_family", None) in ("MINOR", None))


def variant_independent_stage_templates(db, technology: str, stage: str, loco_model: str | None = None) -> list:
    """The TB/TA applicability rows for an UNPLANNED visit. Offered only when EVERY Minor variant resolves
    exactly the same templates for this locomotive - otherwise the choice would depend on a schedule PPIO
    has not made yet, and nothing is offered (fail closed)."""
    from app.services.checksheet_template_applicability_service import resolve_applicable_templates

    per_variant = [resolve_applicable_templates(db, technology=technology, schedule_family="MINOR", schedule_variant=v,
                                                workflow_stage_type=stage, loco_model=loco_model) for v in MINOR_VARIANTS]
    sets = {frozenset(r.template_id for r in rows) for rows in per_variant}
    if len(sets) != 1:
        import logging
        logging.getLogger(__name__).warning("TBTA_VARIANT_DEPENDENT technology=%s stage=%s model=%s - not offered before planning",
                                            technology, stage, loco_model)
        return []
    return per_variant[0]


def _refuse(detail: str, code: int = status.HTTP_409_CONFLICT) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


def refuse_if_unplanned(visit) -> None:
    """Creation gate. Raises 409 for a visit with no assigned schedule."""
    if is_unplanned(visit):
        raise _refuse(
            f"Schedule mismatch: shed visit {visit.shed_visit_id} is not planned yet. "
            f"{AWAITING_PPIO_MESSAGE} No checksheet can be created for it until then."
        )


def _requirement_covers(package, header, minor_equipment_id: int | None) -> bool:
    stage = header.workflow_stage_type
    active = package.active(stage) if stage else []
    if stage == SCHEDULE_INSPECTION and minor_equipment_id is not None:
        if any(r.minor_inspection_equipment_id == minor_equipment_id for r in active):
            return True
    return any(r.template_id == header.template_id for r in active)


def ensure_submission_in_scope(db, header) -> None:
    """Submit-time scope guard (see the module docstring). Raises HTTPException; returns None when
    the submission may proceed. Never mutates anything."""
    if header.shed_visit_id is None:
        return  # pre-correlation history: unchanged

    from app.services import frozen_work_package
    from app.services.operations_dashboard_client import OperationsDashboardIntegrationError
    from app.services.shed_visit_service import list_active_shed_visits

    try:
        visit = next(
            (v for v in list_active_shed_visits(db) if v.shed_visit_id == header.shed_visit_id), None
        )
    except OperationsDashboardIntegrationError:
        raise _refuse(
            "The shed visit's current schedule could not be confirmed with the Operations Dashboard, "
            "so this checksheet was not submitted. Your draft is retained - try again shortly.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    if visit is None:
        return  # visit no longer active: whatever applied before still applies

    if is_unplanned(visit):
        if is_pre_planning_stage_evidence(header):
            return  # Test Before / Test After may be completed before planning (no schedule is invented)
        raise _refuse(
            f"Schedule mismatch: shed visit {header.shed_visit_id} is not planned. "
            f"{AWAITING_PPIO_MESSAGE} Your draft is retained."
        )
    if is_pre_planning_stage_evidence(header):
        if visit.schedule_family != "MINOR":
            raise _refuse(
                f"Schedule mismatch: shed visit {header.shed_visit_id} is now planned as {visit.schedule_family}/"
                f"{visit.schedule_variant}, which has no Test Before / Test After. This checksheet stays as history; "
                "your draft is retained.")
        # Recorded before planning, the visit is now MINOR: the same TB/TA requirement (template) must be
        # in the planned package - checked below exactly as for any Minor stage checksheet.
    elif (header.schedule_family or None) != (visit.schedule_family or None):
        raise _refuse(
            f"Schedule mismatch: shed visit {header.shed_visit_id} is now planned as "
            f"{visit.schedule_family}/{visit.schedule_variant}, but this checksheet was started under "
            f"{header.schedule_family}/{header.schedule_variant}. Refresh your work list; your draft is retained."
        )
    if visit.schedule_family != "MINOR" or not header.workflow_stage_type:
        return
    try:
        package = frozen_work_package.fetch(header.shed_visit_id)
    except OperationsDashboardIntegrationError:
        raise _refuse(
            "The shed visit's work package could not be confirmed with the Operations Dashboard, so "
            "this checksheet was not submitted. Your draft is retained - try again shortly.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    if not package.frozen:
        return  # no package: resolves live, exactly as before

    template = getattr(header, "template", None)
    minor_equipment_id = getattr(template, "minor_inspection_equipment_id", None)
    if _requirement_covers(package, header, minor_equipment_id):
        return
    logger.warning(
        "Submission refused: checksheet %s (visit %s, stage %s, template %s) has no active requirement "
        "in the visit's work package.", header.id, header.shed_visit_id, header.workflow_stage_type,
        header.template_id,
    )
    raise _refuse(
        f"Schedule mismatch: this checksheet is no longer part of shed visit {header.shed_visit_id}'s "
        "active work package, so it cannot be submitted. Refresh your work list; your draft is retained."
    )
