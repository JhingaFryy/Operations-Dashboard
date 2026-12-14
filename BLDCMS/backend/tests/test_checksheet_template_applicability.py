import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader  # noqa: F401 - registers table for create_all
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive  # noqa: F401
from app.models.section import Section  # noqa: F401
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User
from app.schemas.checksheet_template_applicability import (
    ChecksheetTemplateApplicabilityCreate,
    ChecksheetTemplateApplicabilityUpdate,
)
from app.security.dependencies import require_admin
from app.security.password import hash_password
from app.services.checksheet_template_applicability_service import (
    create_applicability,
    deactivate_applicability,
    list_applicability,
    resolve_applicable_templates,
    update_applicability,
)
from app.services.checksheet_template_service import get_templates


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)

    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


def _make_user(db_session, role, employee_id="U1"):
    user = User(
        employee_id=employee_id,
        name="Test User",
        mobile=f"9{employee_id[-9:].zfill(9)}",
        email=f"{employee_id.lower()}@example.com",
        password_hash=hash_password("secret123"),
        role=role,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _make_template(db_session, technology="3_PHASE", template_code="TMPL-1", version=1, is_active=True):
    template = ChecksheetTemplate(
        template_code=template_code,
        version=version,
        equipment_id=None,
        section_id=1,
        technology=technology,
        template_name=f"{template_code} v{version}",
        is_active=is_active,
    )
    db_session.add(template)
    db_session.commit()
    db_session.refresh(template)
    return template


def _payload(template_id, schedule_variant="IA", workflow_stage_type="SCHEDULE_INSPECTION", is_required=True):
    return ChecksheetTemplateApplicabilityCreate(
        template_id=template_id,
        schedule_family="MINOR",
        schedule_variant=schedule_variant,
        workflow_stage_type=workflow_stage_type,
        is_required=is_required,
    )


# ------------------------------------------------------------------ create --


def test_create_applicability(db_session):
    template = _make_template(db_session)

    row = create_applicability(db_session, _payload(template.id))

    assert row.id is not None
    assert row.template_id == template.id
    assert row.schedule_family == "MINOR"
    assert row.schedule_variant == "IA"
    assert row.workflow_stage_type == "SCHEDULE_INSPECTION"
    assert row.is_required is True
    assert row.is_active is True


def test_required_flag_preserved_for_optional_mapping(db_session):
    template = _make_template(db_session)

    row = create_applicability(db_session, _payload(template.id, is_required=False))

    assert row.is_required is False
    fetched = list_applicability(db_session, template_id=template.id)[0]
    assert fetched.is_required is False


def test_create_applicability_missing_template_404(db_session):
    with pytest.raises(HTTPException) as exc:
        create_applicability(db_session, _payload(template_id=9999))
    assert exc.value.status_code == 404


# ---------------------------------------------------------- admin gating --


def test_admin_required_admin_passes(db_session):
    admin = _make_user(db_session, "Admin", employee_id="ADM1")
    assert require_admin(current_user=admin) is admin


def test_admin_required_supervisor_rejected(db_session):
    supervisor = _make_user(db_session, "Supervisor", employee_id="SUP1")
    with pytest.raises(HTTPException) as exc:
        require_admin(current_user=supervisor)
    assert exc.value.status_code == 403


def test_admin_required_technician_rejected(db_session):
    technician = _make_user(db_session, "Technician", employee_id="TEC1")
    with pytest.raises(HTTPException) as exc:
        require_admin(current_user=technician)
    assert exc.value.status_code == 403


# --------------------------------------------------------------- duplicates --


def test_duplicate_mapping_rejected(db_session):
    template = _make_template(db_session)
    create_applicability(db_session, _payload(template.id))

    with pytest.raises(HTTPException) as exc:
        create_applicability(db_session, _payload(template.id))
    assert exc.value.status_code == 400


def test_duplicate_mapping_rejected_at_db_level_even_bypassing_service(db_session):
    """The unique constraint is the actual source of truth - prove it holds even if some future
    code path writes directly via the ORM instead of through create_applicability()."""
    template = _make_template(db_session)
    db_session.add(
        ChecksheetTemplateApplicability(
            template_id=template.id,
            schedule_family="MINOR",
            schedule_variant="IA",
            workflow_stage_type="SCHEDULE_INSPECTION",
            is_required=True,
        )
    )
    db_session.commit()

    db_session.add(
        ChecksheetTemplateApplicability(
            template_id=template.id,
            schedule_family="MINOR",
            schedule_variant="IA",
            workflow_stage_type="SCHEDULE_INSPECTION",
            is_required=False,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_same_template_may_map_to_multiple_variants(db_session):
    template = _make_template(db_session)

    row_ia = create_applicability(db_session, _payload(template.id, schedule_variant="IA"))
    row_ib = create_applicability(db_session, _payload(template.id, schedule_variant="IB"))

    assert row_ia.id != row_ib.id
    mappings = list_applicability(db_session, template_id=template.id)
    assert {m.schedule_variant for m in mappings} == {"IA", "IB"}


# ------------------------------------------------------------- vocabulary --


def test_invalid_schedule_family_rejected(db_session):
    template = _make_template(db_session)
    payload = _payload(template.id)
    payload.schedule_family = "MAJOR"

    with pytest.raises(HTTPException) as exc:
        create_applicability(db_session, payload)
    assert exc.value.status_code == 400


def test_invalid_schedule_variant_rejected(db_session):
    template = _make_template(db_session)
    payload = _payload(template.id, schedule_variant="ID")

    with pytest.raises(HTTPException) as exc:
        create_applicability(db_session, payload)
    assert exc.value.status_code == 400


def test_invalid_workflow_stage_rejected(db_session):
    template = _make_template(db_session)
    payload = _payload(template.id, workflow_stage_type="NOT_A_STAGE")

    with pytest.raises(HTTPException) as exc:
        create_applicability(db_session, payload)
    assert exc.value.status_code == 400


def test_special_checking_rejected(db_session):
    """SPECIAL_CHECKING is legacy/inactive in the Operations Dashboard workflow this integration
    targets - must never be accepted as a workflow_stage_type here."""
    template = _make_template(db_session)
    payload = _payload(template.id, workflow_stage_type="SPECIAL_CHECKING")

    with pytest.raises(HTTPException) as exc:
        create_applicability(db_session, payload)
    assert exc.value.status_code == 400


def test_vocabulary_check_constraints_enforced_at_db_level(db_session):
    """Defense in depth: prove the CHECK constraints themselves reject an invalid value even if
    some future code path writes directly via the ORM instead of through create_applicability()."""
    template = _make_template(db_session)
    db_session.add(
        ChecksheetTemplateApplicability(
            template_id=template.id,
            schedule_family="MINOR",
            schedule_variant="IA",
            workflow_stage_type="SPECIAL_CHECKING",
            is_required=True,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


# ------------------------------------------------------------- deactivate --


def test_deactivate_excludes_from_resolver(db_session):
    template = _make_template(db_session)
    row = create_applicability(db_session, _payload(template.id))

    resolved_before = resolve_applicable_templates(db_session, "3_PHASE", "MINOR", "IA", "SCHEDULE_INSPECTION")
    assert len(resolved_before) == 1

    deactivate_applicability(db_session, row.id)

    resolved_after = resolve_applicable_templates(db_session, "3_PHASE", "MINOR", "IA", "SCHEDULE_INSPECTION")
    assert resolved_after == []


def test_update_toggles_is_required(db_session):
    template = _make_template(db_session)
    row = create_applicability(db_session, _payload(template.id, is_required=True))

    updated = update_applicability(db_session, row.id, ChecksheetTemplateApplicabilityUpdate(is_required=False))

    assert updated.is_required is False


# --------------------------------------------------------------- resolver --


def test_resolver_exact_match(db_session):
    template = _make_template(db_session, technology="3_PHASE")
    create_applicability(db_session, _payload(template.id, schedule_variant="IA", workflow_stage_type="SCHEDULE_INSPECTION"))

    results = resolve_applicable_templates(db_session, "3_PHASE", "MINOR", "IA", "SCHEDULE_INSPECTION")

    assert len(results) == 1
    assert results[0].template_id == template.id


def test_resolver_no_match_wrong_variant(db_session):
    template = _make_template(db_session, technology="3_PHASE")
    create_applicability(db_session, _payload(template.id, schedule_variant="IA", workflow_stage_type="SCHEDULE_INSPECTION"))

    results = resolve_applicable_templates(db_session, "3_PHASE", "MINOR", "IB", "SCHEDULE_INSPECTION")

    assert results == []


def test_resolver_no_match_wrong_technology(db_session):
    template = _make_template(db_session, technology="3_PHASE")
    create_applicability(db_session, _payload(template.id))

    results = resolve_applicable_templates(db_session, "CONVENTIONAL", "MINOR", "IA", "SCHEDULE_INSPECTION")

    assert results == []


def test_resolver_no_match_when_template_inactive(db_session):
    template = _make_template(db_session, technology="3_PHASE", is_active=False)
    create_applicability(db_session, _payload(template.id))

    results = resolve_applicable_templates(db_session, "3_PHASE", "MINOR", "IA", "SCHEDULE_INSPECTION")

    assert results == []


def test_resolver_covers_test_before_and_test_after(db_session):
    template = _make_template(db_session, technology="3_PHASE")
    create_applicability(db_session, _payload(template.id, workflow_stage_type="TEST_BEFORE"))
    create_applicability(db_session, _payload(template.id, workflow_stage_type="TEST_AFTER"))

    tb_results = resolve_applicable_templates(db_session, "3_PHASE", "MINOR", "IA", "TEST_BEFORE")
    ta_results = resolve_applicable_templates(db_session, "3_PHASE", "MINOR", "IA", "TEST_AFTER")

    assert len(tb_results) == 1
    assert len(ta_results) == 1


def test_resolver_invalid_workflow_stage_rejected(db_session):
    template = _make_template(db_session)
    create_applicability(db_session, _payload(template.id))

    with pytest.raises(HTTPException) as exc:
        resolve_applicable_templates(db_session, "3_PHASE", "MINOR", "IA", "SPECIAL_CHECKING")
    assert exc.value.status_code == 400


# ------------------------------------------------------------------ regression --


def _resolver_mapping(db, template_id):
    # Resolver fixture, not an authoring API test: no checkpoint content is needed to
    # establish which equipment identities are offered by applicability resolution.
    row = ChecksheetTemplateApplicability(template_id=template_id, schedule_family="MINOR",
        schedule_variant="IA", workflow_stage_type="SCHEDULE_INSPECTION", is_active=True, is_required=True)
    db.add(row)
    db.commit()
    return row


@pytest.mark.parametrize("technology", ["3_PHASE", "CONVENTIONAL"])
def test_live_resolver_excludes_inactive_minor_equipment_and_restores_on_reactivation(db_session, technology):
    from app.models.minor_inspection import MinorInspectionEquipment
    from app.services.frozen_work_package import UNFROZEN, scoped_rows

    section = Section(name="Resolver test")
    db_session.add(section)
    db_session.flush()
    equipment = MinorInspectionEquipment(section_id=section.id, technology=technology,
        source_code="A", name="Combined inspection", display_order=1, is_active=False)
    db_session.add(equipment)
    db_session.flush()
    template = _make_template(db_session, technology=technology)
    template.section_id = section.id
    template.minor_inspection_equipment_id = equipment.id
    db_session.commit()
    _resolver_mapping(db_session, template.id)
    assert resolve_applicable_templates(db_session, technology, "MINOR", "IA", "SCHEDULE_INSPECTION") == []
    assert scoped_rows(db_session, UNFROZEN, technology, "IA", "SCHEDULE_INSPECTION") == []
    equipment.is_active = True
    db_session.commit()
    assert [r.template_id for r in resolve_applicable_templates(
        db_session, technology, "MINOR", "IA", "SCHEDULE_INSPECTION")] == [template.id]
    template.is_active = False
    db_session.commit()
    assert resolve_applicable_templates(db_session, technology, "MINOR", "IA", "SCHEDULE_INSPECTION") == []


def test_frozen_requirement_is_retained_until_explicitly_deactivated_for_visit(db_session):
    from app.models.minor_inspection import MinorInspectionEquipment
    from app.services.frozen_work_package import FrozenPackage, FrozenRequirement, scoped_rows

    section = Section(name="Frozen scope test")
    db_session.add(section)
    db_session.flush()
    equipment = MinorInspectionEquipment(section_id=section.id, technology="3_PHASE",
        source_code="B", name="Retired equipment", display_order=1, is_active=False)
    db_session.add(equipment)
    db_session.flush()
    template = _make_template(db_session)
    template.section_id = section.id
    template.minor_inspection_equipment_id = equipment.id
    db_session.commit()
    mapping = _resolver_mapping(db_session, template.id)
    for active in (True, False):
        requirement = FrozenRequirement(1, "SCHEDULE_INSPECTION", template.id, mapping.id,
                                        True, active, equipment.id)
        package = FrozenPackage(frozen=True, requirements=(requirement,))
        rows = scoped_rows(db_session, package, "3_PHASE", "IA", "SCHEDULE_INSPECTION")
        assert [r.template_id for r in rows] == ([template.id] if active else [])


def test_existing_template_listing_unaffected(db_session):
    """No existing template/checksheet behavior should change as a result of this new table."""
    admin = _make_user(db_session, "Admin", employee_id="ADM2")
    _make_template(db_session, template_code="TMPL-REGRESSION")

    templates = get_templates(db_session, admin)

    assert any(t.template_code == "TMPL-REGRESSION" for t in templates)
