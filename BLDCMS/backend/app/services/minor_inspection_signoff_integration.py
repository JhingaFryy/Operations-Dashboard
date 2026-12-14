"""Minor Inspection section sign-off state, as Operations Dashboard consumes it.

Read-only. Answers one question - "may this visit's SCHEDULE_INSPECTION stage complete, as far as
signing is concerned?" - and answers it in a way that distinguishes the three cases OD must not
conflate:

  * section_signoff_workflow = false: a pre-cutover visit. OD applies its previous rule unchanged.
  * resolved = false: BL could not resolve the frozen work package. OD must treat that as UNKNOWN
    and not complete the stage, never as "nothing required".
  * resolved = true with all_sections_signed: every section that owes required Minor Inspection
    work for this visit has a SIGNED sign-off.
"""

from sqlalchemy.orm import Session

from app.models.minor_inspection_signoff import STATUS_SIGNED
from app.models.section import Section
from app.schemas.checksheet_header import ChecksheetStatus
from app.schemas.minor_inspection_signoff_integration import (
    IntegrationMinorSectionSignoff,
    IntegrationMinorSignoffStateResponse,
)
from app.services import frozen_work_package, minor_inspection_signoff_service as signoff_service
from app.services.operations_dashboard_client import OperationsDashboardIntegrationError


def get_signoff_state(db: Session, shed_visit_id: int) -> IntegrationMinorSignoffStateResponse:
    if not signoff_service.is_section_signoff_visit(db, shed_visit_id):
        return IntegrationMinorSignoffStateResponse(
            shed_visit_id=shed_visit_id, section_signoff_workflow=False, resolved=True,
        )

    try:
        package = frozen_work_package.fetch(shed_visit_id)
    except OperationsDashboardIntegrationError:
        return IntegrationMinorSignoffStateResponse(
            shed_visit_id=shed_visit_id, section_signoff_workflow=True, resolved=False,
        )

    if not package.frozen:
        return IntegrationMinorSignoffStateResponse(
            shed_visit_id=shed_visit_id, section_signoff_workflow=True, resolved=False,
        )

    section_ids = signoff_service.sections_for_visit(db, shed_visit_id, package=package)
    names = {s.id: s.name for s in db.query(Section).filter(Section.id.in_(section_ids)).all()} if section_ids else {}

    sections: list[IntegrationMinorSectionSignoff] = []
    signed_count = 0
    for section_id in section_ids:
        state = signoff_service.evaluate_section(db, shed_visit_id, section_id, package=package)
        signoff = state.signoff
        # PPIO Phase 2C: state.signed also refuses a carried-forward sign-off that no longer covers the scope.
        is_signed = state.signed
        if is_signed:
            signed_count += 1
        sections.append(
            IntegrationMinorSectionSignoff(
                section_id=section_id,
                section_name=names.get(section_id, f"Section {section_id}"),
                status=signoff.status if signoff is not None else None,
                signed=is_signed,
                signed_at=signoff.signed_at if signoff is not None else None,
                signed_by_employee_id=signoff.signed_by_employee_id if signoff is not None else None,
                required_checksheets=state.total,
                approved_checksheets=sum(
                    1 for r in state.requirements
                    if r.checksheet_status == ChecksheetStatus.APPROVED.value
                ),
            )
        )

    return IntegrationMinorSignoffStateResponse(
        shed_visit_id=shed_visit_id,
        section_signoff_workflow=True,
        resolved=True,
        sections_total=len(section_ids),
        sections_signed=signed_count,
        # A visit whose package names NO section owing required Inspection work is not vacuously
        # "all signed" - there is nothing to sign, and OD's own NO_REQUIRED_CHECKSHEETS handling
        # already covers that case. Reporting True here would complete such a stage through the
        # wrong door.
        all_sections_signed=bool(section_ids) and signed_count == len(section_ids),
        sections=sections,
    )
