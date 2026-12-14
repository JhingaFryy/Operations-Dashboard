"""BL-DCMS Integration Phase 3: visit-aware checksheet records + the read-only integration API.

Uses the same in-memory SQLite fixture pattern as the rest of this test suite
(Base.metadata.create_all against a fresh sqlite:///:memory: engine, service functions called
directly rather than through FastAPI's TestClient - see tests/test_auth_and_section_services.py).
No production database is touched anywhere in this file.
"""

from datetime import datetime

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability  # noqa: F401
from app.models.checksheet_value import ChecksheetValue  # noqa: F401 - registers table
from app.models.digital_signature import DigitalSignature
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import ChecksheetHeaderCreate, ChecksheetStatus
from app.security.internal_auth import require_internal_api_key
from app.services.checksheet_service import create_checksheet, get_checksheet_list
from app.services.integration_service import get_checksheets_for_visit, get_visit_summary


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


def _make_user(db_session, role="Technician", employee_id="TEC1"):
    user = User(
        employee_id=employee_id,
        name="Test User",
        mobile=f"9{employee_id[-9:].zfill(9)}",
        email=f"{employee_id.lower()}@example.com",
        password_hash="x",
        role=role,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _make_locomotive(db_session, id=1, loco_number="39126", technology="3_PHASE"):
    loco = Locomotive(id=id, loco_number=loco_number, loco_model="WAG9HC", technology=technology, is_active=True)
    db_session.add(loco)
    db_session.commit()
    return loco


def _make_section(db_session, id=1, name="M4-HR"):
    section = Section(id=id, name=name)
    db_session.add(section)
    db_session.commit()
    return section


def _make_common_template(db_session, id=1, section_id=1, technology="3_PHASE", configure_stages=True):
    """A section-wide 'common page' template (equipment_id NULL, section_id set) - lets create
    tests skip standing up Equipment/SectionEquipmentMap rows entirely, exactly like M6-HR's real
    checksheets do (see checksheet_template.py's own Module 29.5 docstring)."""
    template = ChecksheetTemplate(
        id=id,
        template_code=f"TMPL-{id}",
        version=1,
        equipment_id=None,
        section_id=section_id,
        technology=technology,
        template_name="Common Page",
        is_active=True,
    )
    db_session.add(template)
    db_session.commit()
    # The TB/TA performa must also be CONFIGURED for the schedules these tests file it under:
    # create resolves stage templates through checksheet_template_applicability, the same resolver
    # the work list uses (app/services/checksheet_eligibility_service.py).
    for variant in ("IA", "IB") if configure_stages else ():
        for stage in ("TEST_BEFORE", "TEST_AFTER"):
            db_session.add(ChecksheetTemplateApplicability(
                template_id=id, schedule_family="MINOR", schedule_variant=variant,
                workflow_stage_type=stage, is_required=True, is_active=True))
    db_session.commit()
    return template


def _insert_test_after_row(db_session, template_id, shed_visit_id, schedule_variant, section_id=1, locomotive_id=1):
    row = ChecksheetHeader(
        locomotive_id=locomotive_id, section_id=section_id, template_id=template_id,
        technician_mobile="9999999999", work_type="IOH", status="DRAFT", shed_visit_id=shed_visit_id,
        schedule_family="MINOR", schedule_variant=schedule_variant, workflow_stage_type="TEST_AFTER",
    )
    db_session.add(row)
    db_session.commit()
    return row


def _create_payload(section_id=1, template_id=1, locomotive_id=1, **integration_fields):
    return ChecksheetHeaderCreate(
        locomotive_id=locomotive_id,
        section_id=section_id,
        template_id=template_id,
        work_type="IOH",
        values=[],
        **integration_fields,
    )


# -------------------------------------------------------------- schema / model --


def test_legacy_all_null_integration_metadata_accepted():
    payload = _create_payload()
    assert payload.shed_visit_id is None
    assert payload.schedule_family is None
    assert payload.schedule_variant is None
    assert payload.workflow_stage_type is None


def test_integrated_all_four_populated_accepted():
    payload = _create_payload(
        shed_visit_id=501,
        schedule_family="MINOR",
        schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )
    assert payload.shed_visit_id == 501
    assert payload.workflow_stage_type == "TEST_BEFORE"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"shed_visit_id": 501},
        {"schedule_family": "MINOR"},
        {"schedule_variant": "IA"},
        {"workflow_stage_type": "TEST_BEFORE"},
        {"shed_visit_id": 501, "schedule_variant": "IA"},
        {"shed_visit_id": 501, "schedule_family": "MINOR", "schedule_variant": "IA"},
    ],
)
def test_partial_integration_metadata_rejected(kwargs):
    with pytest.raises(ValidationError):
        _create_payload(**kwargs)


def test_invalid_schedule_family_rejected():
    with pytest.raises(ValidationError):
        _create_payload(
            shed_visit_id=501, schedule_family="MAJOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
        )


def test_invalid_schedule_variant_rejected():
    with pytest.raises(ValidationError):
        _create_payload(
            shed_visit_id=501, schedule_family="MINOR", schedule_variant="ID", workflow_stage_type="TEST_BEFORE"
        )


def test_invalid_workflow_stage_rejected():
    with pytest.raises(ValidationError):
        _create_payload(
            shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="NOT_A_STAGE"
        )


def test_special_checking_rejected_as_workflow_stage():
    with pytest.raises(ValidationError):
        _create_payload(
            shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="SPECIAL_CHECKING"
        )


def test_db_check_constraint_enforced_even_bypassing_pydantic(db_session):
    """Defense in depth: prove the DB CHECK constraint itself rejects a partial combination even
    if some future code path writes directly via the ORM instead of through
    ChecksheetHeaderCreate."""
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_common_template(db_session)
    db_session.add(
        ChecksheetHeader(
            locomotive_id=1,
            section_id=1,
            template_id=1,
            technician_mobile="9000000001",
            work_type="IOH",
            status="DRAFT",
            shed_visit_id=501,
            schedule_family=None,
            schedule_variant=None,
            workflow_stage_type=None,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_db_check_constraint_rejects_special_checking(db_session):
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_common_template(db_session)
    db_session.add(
        ChecksheetHeader(
            locomotive_id=1,
            section_id=1,
            template_id=1,
            technician_mobile="9000000001",
            work_type="IOH",
            status="DRAFT",
            shed_visit_id=501,
            schedule_family="MINOR",
            schedule_variant="IA",
            workflow_stage_type="SPECIAL_CHECKING",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


# ------------------------------------------------------------------------ create --


def test_legacy_checksheet_creation_unchanged(db_session):
    user = _make_user(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_common_template(db_session)

    result = create_checksheet(db_session, _create_payload(), user)

    assert result["shed_visit_id"] is None
    assert result["schedule_family"] is None
    assert result["schedule_variant"] is None
    assert result["workflow_stage_type"] is None
    assert result["status"] == "DRAFT"


def test_integrated_checksheet_creation_stores_all_four_values(db_session):
    user = _make_user(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_common_template(db_session)

    result = create_checksheet(
        db_session,
        _create_payload(
            shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
        ),
        user,
    )

    assert result["shed_visit_id"] == 501
    assert result["schedule_family"] == "MINOR"
    assert result["schedule_variant"] == "IA"
    assert result["workflow_stage_type"] == "TEST_BEFORE"

    stored = db_session.get(ChecksheetHeader, result["id"])
    assert stored.shed_visit_id == 501
    assert stored.workflow_stage_type == "TEST_BEFORE"


def test_existing_template_technology_validation_unchanged(db_session):
    """Regression: the pre-existing equipment/template/locomotive-technology validation
    (_ensure_template_matches_selection) must still fire exactly as before, integration metadata
    aside."""
    user = _make_user(db_session)
    _make_locomotive(db_session, technology="3_PHASE")
    _make_section(db_session)
    _make_common_template(db_session, technology="CONVENTIONAL")

    with pytest.raises(HTTPException) as exc:
        create_checksheet(db_session, _create_payload(), user)
    assert exc.value.status_code == 400
    assert "technology" in exc.value.detail.lower()


# -------------------------------------------------------------------------- read --


def test_read_returns_integrated_metadata(db_session):
    user = _make_user(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_common_template(db_session)
    create_checksheet(
        db_session,
        _create_payload(
            shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
        ),
        user,
    )

    result = get_checksheet_list(db_session, current_user=user)
    assert result["items"][0]["shed_visit_id"] == 501
    assert result["items"][0]["workflow_stage_type"] == "TEST_BEFORE"


def test_read_returns_null_for_legacy(db_session):
    user = _make_user(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_common_template(db_session)
    create_checksheet(db_session, _create_payload(), user)

    result = get_checksheet_list(db_session, current_user=user)
    assert result["items"][0]["shed_visit_id"] is None


def test_shed_visit_id_filter(db_session):
    user = _make_user(db_session)
    _make_locomotive(db_session, id=1, loco_number="39126")
    _make_locomotive(db_session, id=2, loco_number="39127")
    _make_section(db_session)
    _make_common_template(db_session)
    create_checksheet(
        db_session,
        _create_payload(
            locomotive_id=1, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
            workflow_stage_type="TEST_BEFORE",
        ),
        user,
    )
    create_checksheet(
        db_session,
        _create_payload(
            locomotive_id=2, shed_visit_id=502, schedule_family="MINOR", schedule_variant="IA",
            workflow_stage_type="TEST_BEFORE",
        ),
        user,
    )

    result = get_checksheet_list(db_session, shed_visit_id=501, current_user=user)
    assert result["total"] == 1
    assert result["items"][0]["shed_visit_id"] == 501


def test_workflow_stage_filter(db_session):
    user = _make_user(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_common_template(db_session, id=1)
    _make_common_template(db_session, id=2)
    create_checksheet(
        db_session,
        _create_payload(
            template_id=1, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
            workflow_stage_type="TEST_BEFORE",
        ),
        user,
    )
    # Fixture row, not create_checksheet(): the server now refuses to create a TEST_AFTER before its
    # prerequisites (TEST_AFTER_LOCKED). This test is about list filtering, not the TA gate.
    _insert_test_after_row(db_session, template_id=2, shed_visit_id=501, schedule_variant="IA")

    result = get_checksheet_list(db_session, workflow_stage_type="TEST_BEFORE", current_user=user)
    assert result["total"] == 1
    assert result["items"][0]["workflow_stage_type"] == "TEST_BEFORE"


def test_schedule_variant_filter(db_session):
    user = _make_user(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_common_template(db_session, id=1)
    _make_common_template(db_session, id=2)
    create_checksheet(
        db_session,
        _create_payload(
            template_id=1, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
            workflow_stage_type="TEST_BEFORE",
        ),
        user,
    )
    create_checksheet(
        db_session,
        _create_payload(
            template_id=2, shed_visit_id=502, schedule_family="MINOR", schedule_variant="IB",
            workflow_stage_type="TEST_BEFORE",
        ),
        user,
    )

    result = get_checksheet_list(db_session, schedule_variant="IB", current_user=user)
    assert result["total"] == 1
    assert result["items"][0]["shed_visit_id"] == 502


# --------------------------------------------------------------- integration auth --


def test_missing_internal_api_key_rejected(monkeypatch):
    monkeypatch.setenv("BLDCMS_INTERNAL_API_KEY", "secret-key")
    with pytest.raises(HTTPException) as exc:
        require_internal_api_key(x_internal_api_key=None)
    assert exc.value.status_code == 401


def test_wrong_internal_api_key_rejected(monkeypatch):
    monkeypatch.setenv("BLDCMS_INTERNAL_API_KEY", "secret-key")
    with pytest.raises(HTTPException) as exc:
        require_internal_api_key(x_internal_api_key="wrong-key")
    assert exc.value.status_code == 401


def test_correct_internal_api_key_accepted(monkeypatch):
    monkeypatch.setenv("BLDCMS_INTERNAL_API_KEY", "secret-key")
    # Does not raise.
    require_internal_api_key(x_internal_api_key="secret-key")


def test_unconfigured_internal_api_key_fails_closed(monkeypatch):
    monkeypatch.delenv("BLDCMS_INTERNAL_API_KEY", raising=False)
    with pytest.raises(HTTPException) as exc:
        require_internal_api_key(x_internal_api_key="anything")
    assert exc.value.status_code == 401


def test_internal_api_key_not_leaked_in_error(monkeypatch):
    monkeypatch.setenv("BLDCMS_INTERNAL_API_KEY", "super-secret-value")
    with pytest.raises(HTTPException) as exc:
        require_internal_api_key(x_internal_api_key="wrong-key")
    assert "super-secret-value" not in str(exc.value.detail)
    assert "wrong-key" not in str(exc.value.detail)


# -------------------------------------------------------------- integration list --


def test_integration_list_correct_visit_only(db_session):
    user = _make_user(db_session)
    _make_locomotive(db_session, id=1, loco_number="39126")
    _make_section(db_session)
    _make_common_template(db_session)
    create_checksheet(
        db_session,
        _create_payload(
            shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
        ),
        user,
    )
    create_checksheet(
        db_session,
        _create_payload(
            shed_visit_id=502, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
        ),
        user,
    )

    items = get_checksheets_for_visit(db_session, 501)
    assert len(items) == 1
    assert items[0].checksheet_id is not None


def test_integration_list_same_loco_different_visit_never_mixed(db_session):
    """39126 - IA - January vs 39126 - IA - March: same locomotive, same schedule variant,
    different shed visits. The two must never be returned together for either visit."""
    user = _make_user(db_session)
    _make_locomotive(db_session, id=1, loco_number="39126")
    _make_section(db_session)
    _make_common_template(db_session)
    create_checksheet(
        db_session,
        _create_payload(
            shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
        ),
        user,
    )
    create_checksheet(
        db_session,
        _create_payload(
            shed_visit_id=601, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
        ),
        user,
    )

    visit_501 = get_checksheets_for_visit(db_session, 501)
    visit_601 = get_checksheets_for_visit(db_session, 601)
    assert len(visit_501) == 1
    assert len(visit_601) == 1
    assert visit_501[0].checksheet_id != visit_601[0].checksheet_id


def test_integration_list_workflow_stage_filter(db_session):
    user = _make_user(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_common_template(db_session, id=1)
    _make_common_template(db_session, id=2)
    create_checksheet(
        db_session,
        _create_payload(
            template_id=1, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
            workflow_stage_type="TEST_BEFORE",
        ),
        user,
    )
    # Fixture row, not create_checksheet(): the server now refuses to create a TEST_AFTER before its
    # prerequisites (TEST_AFTER_LOCKED). This test is about list filtering, not the TA gate.
    _insert_test_after_row(db_session, template_id=2, shed_visit_id=501, schedule_variant="IA")

    items = get_checksheets_for_visit(db_session, 501, workflow_stage_type="TEST_AFTER")
    assert len(items) == 1
    assert items[0].workflow_stage_type == "TEST_AFTER"


def test_integration_list_excludes_legacy_rows(db_session):
    user = _make_user(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_common_template(db_session)
    create_checksheet(db_session, _create_payload(), user)  # legacy, shed_visit_id NULL

    items = get_checksheets_for_visit(db_session, 501)
    assert items == []


def test_integration_list_does_not_expose_signature_blob(db_session):
    user = _make_user(db_session)
    supervisor = _make_user(db_session, role="Supervisor", employee_id="SUP1")
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_common_template(db_session)
    created = create_checksheet(
        db_session,
        _create_payload(
            shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
        ),
        user,
    )
    header = db_session.get(ChecksheetHeader, created["id"])
    header.status = "APPROVED"
    db_session.add(
        DigitalSignature(
            checksheet_id=header.id,
            supervisor_id=supervisor.id,
            supervisor_name=supervisor.name,
            supervisor_employee_id=supervisor.employee_id,
            certificate_subject="CN=Test Supervisor",
            certificate_issuer="CN=Test CA",
            certificate_serial_number="ABC123",
            certificate_thumbprint="deadbeef",
            certificate_valid_from=datetime(2026, 1, 1),
            certificate_valid_to=datetime(2027, 1, 1),
            signing_timestamp=datetime(2026, 6, 1),
            signature_hash="somehash",
            verification_status="VALID",
            provider="embridge",
        )
    )
    db_session.commit()

    items = get_checksheets_for_visit(db_session, 501)
    assert len(items) == 1
    sig = items[0].digital_signature
    assert sig is not None
    assert sig.signed is True
    assert sig.verification_status == "VALID"
    # Only presence/finalization metadata - no certificate/hash fields exist on this schema at all.
    assert not hasattr(sig, "signature_hash")
    assert not hasattr(sig, "certificate_thumbprint")
    assert not hasattr(sig, "certificate_subject")


# ------------------------------------------------------------------------ summary --


def test_summary_groups_by_stage(db_session):
    user = _make_user(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_common_template(db_session, id=1)
    _make_common_template(db_session, id=2)
    create_checksheet(
        db_session,
        _create_payload(
            template_id=1, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
            workflow_stage_type="TEST_BEFORE",
        ),
        user,
    )
    create_checksheet(
        db_session,
        _create_payload(
            template_id=2, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
            workflow_stage_type="SCHEDULE_INSPECTION",
        ),
        user,
    )

    summary = get_visit_summary(db_session, 501)
    stage_types = {s.workflow_stage_type for s in summary.stages}
    assert stage_types == {"TEST_BEFORE", "SCHEDULE_INSPECTION"}


def test_summary_approved_counted_correctly(db_session):
    user = _make_user(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_common_template(db_session)
    approved = create_checksheet(
        db_session,
        _create_payload(
            shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
        ),
        user,
    )
    db_session.get(ChecksheetHeader, approved["id"]).status = "APPROVED"
    db_session.commit()

    summary = get_visit_summary(db_session, 501)
    stage = next(s for s in summary.stages if s.workflow_stage_type == "TEST_BEFORE")
    assert stage.total_checksheets == 1
    assert stage.approved_checksheets == 1
    assert stage.pending_checksheets == 0


@pytest.mark.parametrize("status_value", ["DRAFT", "SUBMITTED", "UNDER_REVIEW", "REJECTED"])
def test_summary_non_approved_statuses_counted_as_pending(db_session, status_value):
    user = _make_user(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_common_template(db_session)
    created = create_checksheet(
        db_session,
        _create_payload(
            shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
        ),
        user,
    )
    db_session.get(ChecksheetHeader, created["id"]).status = status_value
    db_session.commit()

    summary = get_visit_summary(db_session, 501)
    stage = next(s for s in summary.stages if s.workflow_stage_type == "TEST_BEFORE")
    assert stage.approved_checksheets == 0
    assert stage.pending_checksheets == 1


def test_summary_same_visit_only(db_session):
    user = _make_user(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_common_template(db_session)
    create_checksheet(
        db_session,
        _create_payload(
            shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
        ),
        user,
    )
    create_checksheet(
        db_session,
        _create_payload(
            shed_visit_id=502, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
        ),
        user,
    )

    summary = get_visit_summary(db_session, 501)
    stage = next(s for s in summary.stages if s.workflow_stage_type == "TEST_BEFORE")
    assert stage.total_checksheets == 1


def test_summary_zero_result_visit_handled_cleanly(db_session):
    summary = get_visit_summary(db_session, 999999)
    assert summary.shed_visit_id == 999999
    assert summary.stages == []


# --------------------------------------------------------------------- regression --


def test_applicability_phase2_still_works(db_session):
    from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
    from app.services.checksheet_template_applicability_service import create_applicability
    from app.schemas.checksheet_template_applicability import ChecksheetTemplateApplicabilityCreate

    _make_common_template(db_session, configure_stages=False)
    row = create_applicability(
        db_session,
        ChecksheetTemplateApplicabilityCreate(
            template_id=1, schedule_family="MINOR", schedule_variant="IA",
            workflow_stage_type="TEST_BEFORE", is_required=True,
        ),
    )
    assert row.id is not None
    assert db_session.query(ChecksheetTemplateApplicability).count() == 1


def test_existing_checksheet_list_behavior_unchanged_without_new_filters(db_session):
    user = _make_user(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_common_template(db_session)
    create_checksheet(db_session, _create_payload(), user)
    create_checksheet(
        db_session,
        _create_payload(
            shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
        ),
        user,
    )

    result = get_checksheet_list(db_session, current_user=user)
    assert result["total"] == 2


def test_lifecycle_status_transitions_unchanged(db_session):
    from app.services.checksheet_service import change_checksheet_status
    from app.schemas.checksheet_header import ChecksheetStatusUpdate

    admin = _make_user(db_session, role="Admin", employee_id="ADM1")
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_common_template(db_session)
    created = create_checksheet(
        db_session,
        _create_payload(
            shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
        ),
        admin,
    )
    header = db_session.get(ChecksheetHeader, created["id"])
    header.status = "SUBMITTED"
    db_session.commit()

    result = change_checksheet_status(
        db_session, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.UNDER_REVIEW), admin
    )
    assert result["status"] == "UNDER_REVIEW"

    with pytest.raises(HTTPException):
        # DRAFT is not a valid transition target from UNDER_REVIEW without going through the
        # DSC signing endpoint - the generic status endpoint must still refuse this exactly as
        # before integration metadata existed.
        change_checksheet_status(
            db_session, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.DRAFT), admin
        )
