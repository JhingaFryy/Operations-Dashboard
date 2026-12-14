"""Shed-wide MAJOR (IOH/TOH) requirement resolution for the work-package snapshot.

Operations Dashboard owns the per-visit requirement snapshot
(shed_visit_checksheet_requirements). For MINOR it fills that snapshot from
GET /integration/applicability/resolve. MAJOR has no applicability rows at all, so this module
provides the equivalent feed for it.

It deliberately does NOT reimplement Major resolution: it calls the existing
major_checksheet_work_service.resolve_major_checksheet_work() once per section - the same
function, same Pattern A/B/C rules, same NOT_CONFIGURED/NO_CAPABILITY semantics that the Android
Major work queue already uses. The only thing added here is breadth: the technician-facing caller
passes exactly one section (their own), whereas a snapshot must cover every section in the shed.

Never fabricates: a section whose resolver returns NOT_CONFIGURED or NO_CAPABILITY contributes
zero requirement rows and is named in unconfigured_sections instead.
"""

from sqlalchemy.orm import Session

from app.models.section import Section
from app.schemas.integration import (
    IntegrationMajorRequirementItem,
    IntegrationMajorResolutionResponse,
)
from app.services.major_checksheet_work_service import resolve_major_checksheet_work


def use_one_configuration_snapshot(db: Session) -> None:
    """Make every statement of this request read ONE committed configuration generation.

    The shed-wide resolution below is many statements (every section, every equipment, the model
    matcher's group lookups). Under PostgreSQL's default READ COMMITTED each statement sees whatever was
    committed when IT started, so a configuration change committed mid-request (e.g. the M4-HR split
    cutover: 72 mappings on, 16 off, in one transaction) could produce a package mixing both generations
    - rehearsed: a WAP-7 Shed In froze WAG9HC's combined forms next to its own. A REPEATABLE READ
    transaction takes one snapshot at its first statement, so the package is entirely the old or entirely
    the new generation. Read-only, so it can never fail with a serialization error. Must run before the
    request's first query; anything read earlier in this session is discarded (this endpoint writes
    nothing). Other databases (the SQLite unit tests) are left as they are."""
    bind = db.get_bind()
    if bind.dialect.name != "postgresql":
        return
    if db.in_transaction():
        db.rollback()
    db.connection(execution_options={"isolation_level": "REPEATABLE READ"})


def resolve_major_requirements_for_shed(
    db: Session, loco_type: str, technology: str
) -> IntegrationMajorResolutionResponse:
    sections = db.query(Section).order_by(Section.id).all()

    requirements: list[IntegrationMajorRequirementItem] = []
    unconfigured: list[str] = []

    for section in sections:
        resolution = resolve_major_checksheet_work(
            db, section_id=section.id, section_name=section.name, technology=technology,
            loco_model=loco_type,
        )
        if resolution.status != "OK":
            # NOT_CONFIGURED / NO_CAPABILITY / AMBIGUOUS_CONFIGURATION all mean "nothing
            # authoritative to snapshot for this section" - reported, never invented.
            unconfigured.append(section.name)
            continue

        # Pattern A: exactly one template for the equipment - unambiguously required.
        for item in resolution.equipment_items:
            requirements.append(
                IntegrationMajorRequirementItem(
                    section_id=section.id,
                    section_name=section.name,
                    template_id=item.template_id,
                    template_name=item.template_name,
                    technology=technology,
                    equipment_id=item.equipment_id,
                    equipment_name=item.equipment_name,
                    maintenance_type=item.maintenance_type,
                    source="MAJOR_EQUIPMENT",
                    is_required=True,
                )
            )

        # Pattern C: several templates for one equipment, separated only by maintenance_type.
        # Each choice becomes its own requirement row so the Admin can see and promote the one
        # this visit actually needs - see IntegrationMajorRequirementItem's docstring for why
        # they are emitted non-required rather than guessed at.
        for choice_item in resolution.choice_items:
            for choice in choice_item.choices:
                requirements.append(
                    IntegrationMajorRequirementItem(
                        section_id=section.id,
                        section_name=section.name,
                        template_id=choice.template_id,
                        template_name=choice.template_name,
                        technology=technology,
                        equipment_id=choice_item.equipment_id,
                        equipment_name=choice_item.equipment_name,
                        maintenance_type=choice.maintenance_type,
                        source="MAJOR_EQUIPMENT_CHOICE",
                        is_required=False,
                    )
                )

        # Pattern B: section with no equipment model, resolving straight to one template.
        if resolution.direct_item is not None:
            requirements.append(
                IntegrationMajorRequirementItem(
                    section_id=section.id,
                    section_name=section.name,
                    template_id=resolution.direct_item.template_id,
                    template_name=resolution.direct_item.template_name,
                    technology=technology,
                    equipment_id=None,
                    equipment_name=None,
                    maintenance_type=None,
                    source="MAJOR_DIRECT",
                    is_required=True,
                )
            )

    return IntegrationMajorResolutionResponse(
        loco_type=loco_type,
        technology=technology,
        requirements=requirements,
        unconfigured_sections=unconfigured,
    )
