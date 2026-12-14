"""Family-aware visit correlation: MAJOR (IOH/TOH) checksheets can now carry shed_visit_id.

Covers the migration-024 model end to end - Minor unchanged, Major creatable and stageless,
every illegal family/variant/stage combination rejected, and cross-visit correlation impossible.

In-memory SQLite whose schema is built from the same CheckConstraints as production
(app/models/checksheet_header.py mirrors migrations/024) - so the DB-level assertions here prove
the real constraint text, not a Python-only approximation.
"""

from datetime import datetime, timezone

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
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
from app.models.notification import Notification  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import ChecksheetHeaderCreate
from app.schemas.shed_visit import ActiveShedVisitResponse
from app.services import checksheet_service as service_module
from app.services.checksheet_service import create_checksheet, get_checksheet_list

pytestmark = pytest.mark.real_visit_ownership

MAJOR_VISIT = 60
MINOR_VISIT = 61
LOCO_MAJOR = "39160"
LOCO_MINOR = "39018"


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield db
    finally:
        db.close()


def _visit(vid, loco, family, variant):
    return ActiveShedVisitResponse(
        shed_visit_id=vid, loco_number=loco, schedule_family=family, schedule_variant=variant,
        status="IN_SHED", arrival_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        locomotive_type="WAG9HC", technology="3_PHASE",
    )


@pytest.fixture()
def world(db_session, monkeypatch):
    """M35-TM: equipment 9 (Traction Motor) with GC + Overhaul templates (Pattern C).
    M6-HR: a direct, equipment-less Major template (Pattern B).
    SHIFT: the Minor TB/TA performa."""
    user = User(id=1, employee_id="ADM1", name="Admin", mobile="9000000001", email=None,
                password_hash="x", role="Admin", is_active=True)
    db_session.add(user)
    db_session.add_all([
        Locomotive(id=1, loco_number=LOCO_MAJOR, loco_model="WAG9HC", technology="3_PHASE", is_active=True),
        Locomotive(id=2, loco_number=LOCO_MINOR, loco_model="WAG9HC", technology="3_PHASE", is_active=True),
        Section(id=1, name="M35-TM"), Section(id=2, name="M6-HR"), Section(id=3, name="SHIFT"),
    ])
    db_session.commit()
    db_session.add(Equipment(id=9, equipment_name="TM- Traction Motor", equipment_code="TM", is_active=True))
    db_session.commit()
    db_session.add(SectionEquipmentMap(id=1, section_id=1, equipment_id=9,
                                       technology="3_PHASE", is_active=True))
    db_session.add_all([
        ChecksheetTemplate(id=20, template_code="TM-GC", version=1, equipment_id=9, section_id=1,
                           technology="3_PHASE", template_name="TM (GC)",
                           maintenance_type="GC", is_active=True),
        ChecksheetTemplate(id=21, template_code="TM-OH", version=1, equipment_id=9, section_id=1,
                           technology="3_PHASE", template_name="TM (Overhaul)",
                           maintenance_type="OVERHAUL", is_active=True),
        ChecksheetTemplate(id=30, template_code="M6", version=1, equipment_id=None, section_id=2,
                           technology="3_PHASE", template_name="M6-HR Direct", is_active=True),
        ChecksheetTemplate(id=179, template_code="TBTA", version=1, equipment_id=None, section_id=3,
                           technology="3_PHASE", template_name="3 Phase TB/TA", is_active=True),
    ])
    db_session.commit()
    db_session.add(ChecksheetTemplateApplicability(
        template_id=179, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE", is_required=True, is_active=True))
    db_session.commit()

    visits = [
        _visit(MAJOR_VISIT, LOCO_MAJOR, "MAJOR", "IOH"),
        _visit(MINOR_VISIT, LOCO_MINOR, "MINOR", "IA"),
    ]
    monkeypatch.setattr(service_module, "list_active_shed_visits",
                        lambda db, schedule_family=None: list(visits))
    db_session.refresh(user)
    return user, visits


def _major_payload(**over):
    fields = dict(
        locomotive_id=1, section_id=1, template_id=21, equipment_id=9,
        maintenance_type="OVERHAUL", work_type="IOH", values=[],
        shed_visit_id=MAJOR_VISIT, schedule_family="MAJOR", schedule_variant="IOH",
        workflow_stage_type=None,
    )
    fields.update(over)
    return ChecksheetHeaderCreate(**fields)


def _minor_payload(**over):
    fields = dict(
        locomotive_id=2, section_id=3, template_id=179, equipment_id=None,
        work_type="IA", values=[],
        shed_visit_id=MINOR_VISIT, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )
    fields.update(over)
    return ChecksheetHeaderCreate(**fields)


# ------------------------------------------------------------------ Minor unchanged --

def test_minor_create_with_shed_visit_still_works(db_session, world):
    user, _ = world
    result = create_checksheet(db_session, _minor_payload(), user)
    assert result["shed_visit_id"] == MINOR_VISIT
    assert result["workflow_stage_type"] == "TEST_BEFORE"
    assert result["schedule_family"] == "MINOR"


# ---------------------------------------------------------------- Major IOH / TOH --

def test_major_ioh_create_works_and_carries_the_visit(db_session, world):
    user, _ = world
    result = create_checksheet(db_session, _major_payload(), user)

    assert result["shed_visit_id"] == MAJOR_VISIT
    assert result["schedule_family"] == "MAJOR"
    assert result["schedule_variant"] == "IOH"
    assert result["workflow_stage_type"] is None
    row = db_session.query(ChecksheetHeader).one()
    assert row.shed_visit_id == MAJOR_VISIT
    assert row.maintenance_type == "OVERHAUL"
    assert row.equipment_id == 9


def test_major_toh_create_works(db_session, world):
    user, visits = world
    visits[:] = [_visit(MAJOR_VISIT, LOCO_MAJOR, "MAJOR", "TOH")]
    result = create_checksheet(db_session, _major_payload(schedule_variant="TOH", work_type="TOH"), user)
    assert result["schedule_variant"] == "TOH"
    assert result["workflow_stage_type"] is None


def test_major_pattern_b_direct_template_works(db_session, world):
    user, _ = world
    result = create_checksheet(
        db_session,
        _major_payload(section_id=2, template_id=30, equipment_id=None, maintenance_type=None),
        user,
    )
    assert result["shed_visit_id"] == MAJOR_VISIT
    assert result["equipment_id"] is None


def test_major_pattern_c_gc_choice_also_creatable(db_session, world):
    """Both maintenance_type choices are legal work; the Admin decides which applies."""
    user, _ = world
    result = create_checksheet(db_session, _major_payload(template_id=20, maintenance_type="GC"), user)
    assert result["maintenance_type"] == "GC"


# ---------------------------------------------------- Major must have a NULL stage --

def test_major_with_a_workflow_stage_is_rejected_by_the_schema(db_session, world):
    with pytest.raises(ValidationError) as exc:
        _major_payload(workflow_stage_type="TEST_BEFORE")
    assert "must be null for a MAJOR checksheet" in str(exc.value)


def test_major_with_a_workflow_stage_is_also_rejected_by_the_database(db_session, world):
    """Defence in depth: the CHECK rejects it even if a future code path bypasses Pydantic."""
    db_session.add(ChecksheetHeader(
        locomotive_id=1, section_id=1, template_id=21, technician_mobile="9000000001",
        status="DRAFT", shed_visit_id=MAJOR_VISIT, schedule_family="MAJOR",
        schedule_variant="IOH", workflow_stage_type="TEST_BEFORE",
    ))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_minor_without_a_workflow_stage_is_rejected(db_session, world):
    with pytest.raises(ValidationError) as exc:
        _minor_payload(workflow_stage_type=None)
    assert "required for a MINOR checksheet" in str(exc.value)


# -------------------------------------------- invalid family / variant combinations --

@pytest.mark.parametrize("family,variant", [
    ("MINOR", "IOH"), ("MINOR", "TOH"), ("MAJOR", "IA"), ("MAJOR", "IB"), ("MAJOR", "IC"),
])
def test_cross_family_variants_are_rejected(db_session, world, family, variant):
    stage = "TEST_BEFORE" if family == "MINOR" else None
    with pytest.raises(ValidationError):
        _major_payload(schedule_family=family, schedule_variant=variant, workflow_stage_type=stage)


def test_unknown_family_is_rejected(db_session, world):
    with pytest.raises(ValidationError):
        _major_payload(schedule_family="SPECIAL")


def test_visit_id_with_null_metadata_is_rejected_by_the_database(db_session, world):
    """The three-valued-logic trap: a CHECK passes on NULL, so the constraint carries explicit
    IS NOT NULL guards. Without them this row would be silently accepted."""
    db_session.add(ChecksheetHeader(
        locomotive_id=1, section_id=1, template_id=21, technician_mobile="9000000001",
        status="DRAFT", shed_visit_id=MAJOR_VISIT,
        schedule_family=None, schedule_variant=None, workflow_stage_type=None,
    ))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


# ---------------------------------------------------------- ownership-gate rejections --

def test_major_checksheet_on_a_wrong_locomotive_is_rejected(db_session, world):
    user, _ = world
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db_session, _major_payload(locomotive_id=2), user)
    assert "Locomotive mismatch" in exc.value.detail


def test_major_declaring_a_schedule_the_visit_does_not_have_is_rejected(db_session, world):
    user, _ = world
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db_session, _major_payload(schedule_variant="TOH"), user)
    assert "Schedule mismatch" in exc.value.detail


def test_major_against_an_inactive_visit_is_rejected(db_session, world):
    user, visits = world
    visits[:] = [v for v in visits if v.shed_visit_id != MAJOR_VISIT]
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db_session, _major_payload(), user)
    assert "not an active shed visit" in exc.value.detail


def test_major_template_not_resolved_for_the_section_is_rejected(db_session, world):
    """Major has no applicability model, so the resolver is what defines legal work."""
    user, _ = world
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db_session, _major_payload(template_id=30), user)  # M6-HR's template in M35-TM
    assert "not Major work resolved" in exc.value.detail


def test_major_with_a_mismatched_maintenance_type_is_rejected(db_session, world):
    user, _ = world
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db_session, _major_payload(template_id=21, maintenance_type="GC"), user)
    assert "not Major work resolved" in exc.value.detail


def test_major_in_a_section_with_no_major_configuration_is_rejected(db_session, world):
    user, _ = world
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db_session, _major_payload(section_id=3, template_id=179,
                                                     equipment_id=None, maintenance_type=None), user)
    assert exc.value.status_code == 400


# --------------------------------------------------------- cross-visit impossibility --

def test_major_checksheets_are_scoped_to_their_own_visit(db_session, world):
    user, visits = world
    create_checksheet(db_session, _major_payload(), user)

    # A second Major visit for a different loco.
    db_session.add(Locomotive(id=3, loco_number="39999", loco_model="WAG9HC",
                              technology="3_PHASE", is_active=True))
    db_session.commit()
    visits.append(_visit(62, "39999", "MAJOR", "IOH"))
    create_checksheet(db_session, _major_payload(locomotive_id=3, shed_visit_id=62), user)

    only_first = get_checksheet_list(db_session, shed_visit_id=MAJOR_VISIT, current_user=user)
    assert only_first["total"] == 1
    assert only_first["items"][0]["shed_visit_id"] == MAJOR_VISIT
    assert only_first["items"][0]["locomotive_id"] == 1


def test_major_and_minor_work_coexist_without_collision(db_session, world):
    user, _ = world
    create_checksheet(db_session, _major_payload(), user)
    create_checksheet(db_session, _minor_payload(), user)

    major = get_checksheet_list(db_session, shed_visit_id=MAJOR_VISIT, current_user=user)
    minor = get_checksheet_list(db_session, shed_visit_id=MINOR_VISIT, current_user=user)
    assert major["total"] == 1 and minor["total"] == 1
    assert major["items"][0]["workflow_stage_type"] is None
    assert minor["items"][0]["workflow_stage_type"] == "TEST_BEFORE"
