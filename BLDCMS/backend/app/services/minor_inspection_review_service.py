"""The Checksheets page's read model: locomotive visit -> section -> equipment checksheet.

ONE endpoint, not a dozen. The Dashboard's unit of work here is a whole visit, and assembling that
client-side from unrelated endpoints is exactly how section scoping ends up enforced in the wrong
place. Everything a Supervisor receives is already filtered to their own section on the server -
the response never carries another section's checksheets for the client to hide.

KEYED BY VISIT, NOT BY LOCOMOTIVE. The same locomotive has IA many times over its life, so a card
keyed on loco_number + schedule text would merge two unrelated visits into one and let a Sign
action land on the wrong one. Every identity here is shed_visit_id.

READ-ONLY. Nothing in this module writes a row.
"""

import logging
from app.domain.checksheet_tabs import planning_reader

from sqlalchemy.orm import Session

from app.models.checksheet_header import ChecksheetHeader
from app.models.minor_inspection_signoff import STATUS_SIGNED, MinorInspectionSectionSignoff
from app.models.section import Section
from app.models.user import User
from app.schemas.checksheet_header import ChecksheetStatus
from app.schemas.minor_inspection_signoff import (
    MinorChecksheetItem,
    MinorReviewResponse,
    MinorSectionReview,
    MinorVisitReview,
)
from app.services import frozen_work_package, minor_inspection_signoff_service as signoff_service
from app.services.operations_dashboard_client import OperationsDashboardIntegrationError
from app.services.shed_visit_service import list_active_shed_visits

logger = logging.getLogger(__name__)

DASHBOARD_UNAVAILABLE = (
    "Operations Dashboard could not be reached, so the list of active shed visits is unknown. "
    "Nothing is shown rather than showing a partial list."
)


def _visible_section_ids(current_user: User, all_section_ids: list[int]) -> list[int]:
    """Which sections this user may see.

    A Supervisor sees exactly their own, derived from their authenticated user row - never from
    anything the browser sent, and never "all sections, hidden in the UI". An Admin sees every
    section that owes work.
    """
    if current_user.role == "Supervisor" and not planning_reader(current_user):
        if current_user.section_id is None:
            return []
        return [s for s in all_section_ids if s == current_user.section_id]
    return list(all_section_ids)


def _checksheet_items(
    db: Session,
    readiness: signoff_service.SectionReadiness,
    headers_by_id: dict[int, ChecksheetHeader],
    signed: bool,
    current_variant: str | None = None,
) -> list[MinorChecksheetItem]:
    items: list[MinorChecksheetItem] = []
    optional_ids = {id(r) for r in readiness.optional}
    for requirement in (*readiness.requirements, *readiness.optional):
        is_required = id(requirement) not in optional_ids
        header = headers_by_id.get(requirement.checksheet_id) if requirement.checksheet_id else None
        recorded = getattr(header, "schedule_variant", None)
        items.append(
            MinorChecksheetItem(
                checksheet_id=requirement.checksheet_id,
                minor_inspection_equipment_id=requirement.minor_inspection_equipment_id,
                requirement_id=requirement.requirement_id,
                template_id=requirement.template_id,
                equipment_name=requirement.equipment_name,
                display_order=requirement.display_order,
                status=requirement.checksheet_status,
                technician_name=getattr(getattr(header, "technician", None), "name", None),
                submitted_at=getattr(header, "submitted_at", None),
                approved_at=getattr(header, "approved_at", None),
                rejection_reason=requirement.rejection_reason,
                locked_by_signoff=signed and is_required,   # optional work is never pinned by a sign-off
                is_required=is_required,
                carried_forward=bool(current_variant and recorded and recorded != current_variant),
                recorded_schedule_variant=recorded,
            )
        )
    return items


def _section_review(
    db: Session, shed_visit_id: int, section_id: int, section_name: str,
    current_user: User, package, instances, match_cache=None, signoff_rows=None, pinned_counts=None,
) -> MinorSectionReview:
    kw = {} if signoff_rows is None else {"signoff_rows": signoff_rows}
    readiness = signoff_service.evaluate_section(db, shed_visit_id, section_id, package=package, instances=instances,
                                                 match_cache=match_cache, **kw)
    signoff = readiness.signoff
    signed = readiness.signed

    headers_by_id = {h.id: h for h in instances}

    statuses = [r.checksheet_status for r in readiness.requirements]

    # Signing is the section Supervisor's attestation. An Admin reviewing another section sees
    # everything but is not offered the button - and the backend refuses it too, so this flag is a
    # UI convenience, never the authorization.
    can_sign = (
        readiness.ready
        and not planning_reader(current_user)
        and not signed
        and current_user.section_id == section_id
        and current_user.role in ("Supervisor", "Admin")
    )

    return MinorSectionReview(
        section_id=section_id,
        section_name=section_name,
        total_required=readiness.total,
        approved_count=sum(1 for s in statuses if s == ChecksheetStatus.APPROVED.value),
        submitted_count=sum(
            1 for s in statuses
            if s in (ChecksheetStatus.SUBMITTED.value, ChecksheetStatus.UNDER_REVIEW.value)
        ),
        rejected_count=sum(1 for s in statuses if s == ChecksheetStatus.REJECTED.value),
        not_started_count=sum(1 for s in statuses if s is None or s == ChecksheetStatus.DRAFT.value),
        readiness=readiness.reason,
        reason_text=readiness.reason_text,
        signoff_status=signoff.status if signoff is not None else None,
        signed_at=signoff.signed_at if signoff is not None else None,
        signed_by_name=signoff.signed_by_name if signoff is not None else None,
        signoff_id=signoff.id if signoff is not None else None,
        signed_document_available=bool(signed and signoff is not None and signoff.signed_pdf_path),
        can_sign=can_sign,
        checksheets=_checksheet_items(db, readiness, headers_by_id, signed,
                                      getattr(package, "schedule_variant", None) if getattr(package, "scope_revised", False) else None),
        **_scope_review(db, shed_visit_id, section_id, readiness, signoff_rows, pinned_counts),
    )


def _scope_review(db: Session, shed_visit_id: int, section_id: int, readiness,
                  signoff_rows=None, pinned_counts=None) -> dict:
    """PPIO Phase 2D: carried / re-sign / historical sign-off state of one section (read-only)."""
    from app.models.minor_inspection_signoff import MinorInspectionSectionSignoffChecksheet
    from app.schemas.minor_inspection_signoff import HistoricalSignoff

    if signoff_rows is not None:
        history = sorted((r for r in signoff_rows if r.section_id == section_id and r.superseded_at is not None),
                         key=lambda r: r.id)
    else:
        history = (db.query(MinorInspectionSectionSignoff)
                   .filter(MinorInspectionSectionSignoff.shed_visit_id == shed_visit_id,
                           MinorInspectionSectionSignoff.section_id == section_id,
                           MinorInspectionSectionSignoff.superseded_at.isnot(None))
                   .order_by(MinorInspectionSectionSignoff.id).all())

    def pinned(signoff_id: int) -> int:
        if pinned_counts is not None:
            return pinned_counts.get(signoff_id, 0)
        return (db.query(MinorInspectionSectionSignoffChecksheet)
                .filter(MinorInspectionSectionSignoffChecksheet.signoff_id == signoff_id).count())

    hist = [HistoricalSignoff(
        signoff_id=h.id, scope_version=h.scope_version or 1, schedule_variant=h.schedule_variant, signed_at=h.signed_at,
        signed_by_name=h.signed_by_name, signed_by_employee_id=h.signed_by_employee_id, superseded_at=h.superseded_at,
        checksheet_count=pinned(h.id),
        signed_document_available=bool(h.status == STATUS_SIGNED and h.signed_pdf_path)) for h in history]
    current = readiness.signoff
    return {
        "signoff_scope_version": (current.scope_version or 1) if current is not None else None,
        "signoff_carried_forward": readiness.signoff_carried_forward,
        "signoff_scope_mismatch": readiness.reason == signoff_service.SIGNOFF_SCOPE_MISMATCH,
        "resign_required": bool(hist) and not readiness.signed,
        "historical_signoffs": hist,
    }


def _sections_with_checksheets(db: Session, shed_visit_id: int) -> list[int]:
    """The sections this ACTIVE, FROZEN visit's existing Minor Inspection checksheets belong to.

    NARROW ON PURPOSE. This is a reconciliation step for a visit that already qualifies for the
    page, never a way onto it: build_review still lists only Operations Dashboard's active
    (IN_SHED/READY) MINOR visits, and readiness is still decided solely by the frozen package.
    Its one job is that a checksheet which EXISTS on such a visit cannot be invisible here while
    All Checksheets lists it - which can happen when a checksheet matches no current requirement
    (an equipment split, migration 079, produces exactly that).

    `section_id` is a NOT NULL column written when the checksheet was created, so it records who
    owned the work at the time - the same column, and the same table, All Checksheets reads.
    """
    rows = (
        db.query(ChecksheetHeader.section_id)
        .filter(
            ChecksheetHeader.superseded_at.is_(None), ChecksheetHeader.shed_visit_id == shed_visit_id,
            ChecksheetHeader.minor_inspection_equipment_id.isnot(None),
        )
        .distinct()
        .all()
    )
    return [r[0] for r in rows if r[0] is not None]


def build_history_review(db: Session, current_user: User, schedule_family: str = 'MINOR', *,
                         loco_number: str | None = None, shed_visit_id: int | None = None,
                         page: int = 1, page_size: int = 10) -> MinorReviewResponse:
    """Shed-out (closed / cancelled) visits, ONE bounded page from Operations Dashboard's own history query,
    searchable by locomotive and visit. Built exactly like the active view - the same section and role scoping.
    A CANCELLED visit is READ-ONLY: no Sign, no Approve/Reject is offered; signed section PDFs stay downloadable.
    SHIFT workflow correction (2026-12-10): on a Shed-Out (CLOSED) visit the pending SIGNATURES stay actionable -
    a checksheet submitted before Shed Out may be approved (never rejected: approve_only) and a section whose
    checksheets are all approved may be signed, with exactly the readiness and authorisation the active view
    applies (can_sign is the same server-computed flag). Nothing is created, edited or reopened."""
    from types import SimpleNamespace
    from app.services import operations_dashboard_client

    try:
        body = operations_dashboard_client.fetch_shed_visit_history({
            "schedule_family": schedule_family, "active": "false", "loco_number": (loco_number or "").strip() or None,
            "visit_id": shed_visit_id, "page": page, "page_size": page_size})
    except OperationsDashboardIntegrationError:
        logger.warning("Operations Dashboard unavailable - Minor Inspection history not built.")
        return MinorReviewResponse(visits=[], unavailable_reason=DASHBOARD_UNAVAILABLE, history=True)
    rows = [SimpleNamespace(shed_visit_id=r["shed_visit_id"], loco_number=r["loco_number"],
                            locomotive_type=r.get("loco_model"), schedule_variant=r.get("schedule_variant"),
                            technology=r.get("technology"), arrival_at=r.get("arrival_at"),
                            schedule_family=r.get("schedule_family"), status=r.get("status"),
                            departed_at=r.get("departed_at"))
            for r in body.get("items", []) if r.get("schedule_family") == schedule_family]
    built = _build_visits(db, current_user, rows)
    for row, visit in zip(rows, built):
        visit.read_only, visit.status, visit.departed_at = True, row.status, row.departed_at
        signable = row.status == "CLOSED"
        for section in visit.sections:
            if not signable:
                section.can_sign = False
            for item in section.checksheets:
                item.read_only = not signable
                item.approve_only = signable
    return MinorReviewResponse(visits=built, history=True, total=body.get("total"), page=body.get("page", page),
                               page_size=body.get("page_size", page_size))


def build_review(db: Session, current_user: User, schedule_family: str = 'MINOR') -> MinorReviewResponse:
    """Every currently-active MINOR visit, with the sections and checksheets this user may see."""
    try:
        visits = [v for v in list_active_shed_visits(db) if v.schedule_family == schedule_family]
    except OperationsDashboardIntegrationError:
        # "Could not determine the work" is not "no work". Said explicitly rather than rendered as
        # an empty page, which would read as "nothing to review".
        logger.warning("Operations Dashboard unavailable - Minor Inspection review not built.")
        return MinorReviewResponse(visits=[], unavailable_reason=DASHBOARD_UNAVAILABLE)
    return MinorReviewResponse(visits=_build_visits(db, current_user, visits))


def _build_visits(db: Session, current_user: User, visits) -> list[MinorVisitReview]:

    section_names = {s.id: s.name for s in db.query(Section).all()}
    # Keep strong references for this request: SQLAlchemy's identity map is weak.
    # Readiness uses Session.get repeatedly across sections; without these references
    # the same directory rows are fetched thousands of times. No cross-request cache
    # is used, and signing still evaluates fresh state in its own transaction.
    directory_rows = (
        db.query(signoff_service.MinorInspectionEquipment).all(),
        db.query(signoff_service.ChecksheetTemplate).all(),
        db.query(signoff_service.ShedVisitChecksheetSignoffMode).all(),
    )
    out: list[MinorVisitReview] = []

    for visit in visits:
        shed_visit_id = visit.shed_visit_id
        section_signoff = signoff_service.is_section_signoff_visit(db, shed_visit_id)

        # One frozen-package fetch per visit, reused for every section of it.
        try:
            package = frozen_work_package.fetch(shed_visit_id)
        except OperationsDashboardIntegrationError:
            package = None

        instances = signoff_service._instances_for_visit(db, shed_visit_id, include_technician=True)
        frozen_section_ids = (
            signoff_service.sections_for_visit(db, shed_visit_id, package=package, instances=instances)
            if package is not None else []
        )
        # Reconciliation, not widening. An UNFROZEN or unresolved visit contributes nothing here
        # (frozen_section_ids is already [], and this adds nothing to it) - its page behaviour is
        # exactly what it always was. For a visit that IS frozen, a section holding one of its
        # existing Minor checksheets is included even if no current requirement names it, so a
        # checksheet that exists cannot be invisible here while All Checksheets lists it.
        all_section_ids = list(frozen_section_ids)
        if frozen_section_ids:
            for section_id in _sections_with_checksheets(db, shed_visit_id):
                if section_id not in all_section_ids:
                    all_section_ids.append(section_id)
        visible = _visible_section_ids(current_user, all_section_ids)

        # Request-scoped batching for this visit only (no cross-request cache): every sign-off row of
        # the visit in one query, the pinned-checksheet counts of its superseded ones in one more, and
        # one requirement -> checksheet match per requirement instead of one per requirement per section.
        signoff_rows, pinned_counts, match_cache = None, None, {}
        if visible:
            signoff_rows = (db.query(MinorInspectionSectionSignoff)
                            .filter(MinorInspectionSectionSignoff.shed_visit_id == shed_visit_id).all())
            superseded_ids = [r.id for r in signoff_rows if r.superseded_at is not None]
            pinned_counts = {}
            if superseded_ids:
                from sqlalchemy import func
                from app.models.minor_inspection_signoff import MinorInspectionSectionSignoffChecksheet as Pin
                pinned_counts = dict(db.query(Pin.signoff_id, func.count()).filter(Pin.signoff_id.in_(superseded_ids))
                                     .group_by(Pin.signoff_id).all())
        sections = [
            _section_review(
                db, shed_visit_id, section_id,
                section_names.get(section_id, f"Section {section_id}"),
                current_user, package, instances, match_cache, signoff_rows, pinned_counts,
            )
            for section_id in visible
        ]

        # Signed counts span every section of the visit, not just the visible ones - an Admin and
        # a Supervisor should both see the same "4 / 9 sections signed" for the locomotive.
        #
        # Counted with ONE query over the sign-off rows rather than by re-evaluating readiness per
        # section: readiness resolves the frozen package and walks every requirement, and none of
        # that work is needed to answer "is it signed?".
        signed_total = 0
        if all_section_ids:
            signed_total = (
                db.query(MinorInspectionSectionSignoff)
                .filter(
                    MinorInspectionSectionSignoff.shed_visit_id == shed_visit_id,
                    MinorInspectionSectionSignoff.section_id.in_(all_section_ids),
                    MinorInspectionSectionSignoff.status == STATUS_SIGNED,
                    MinorInspectionSectionSignoff.superseded_at.is_(None),  # migration 094
                )
                .count()
            )

        out.append(
            MinorVisitReview(
                shed_visit_id=shed_visit_id,
                loco_number=visit.loco_number,
                locomotive_type=visit.locomotive_type,
                schedule_variant=visit.schedule_variant,
                technology=visit.technology,
                arrival_at=visit.arrival_at,
                section_signoff_workflow=section_signoff,
                total_required=sum(s.total_required for s in sections),
                approved_count=sum(s.approved_count for s in sections),
                sections_total=len(all_section_ids),
                sections_signed=signed_total,
                sections=sections,
                scope_version=getattr(package, "package_version", None),
                scope_revised=bool(getattr(package, "scope_revised", False)),
                sections_resign_required=sum(1 for s in sections if s.resign_required),
            )
        )

    return out
