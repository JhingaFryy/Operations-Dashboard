"""IA0 / IC0: two new MINOR schedule variants, distinct from IA / IC.

Recognised everywhere a MINOR variant is parsed (header schema + DB constraints, schedule matrix,
applicability resolution reads), but with no applicability of their own yet they resolve to
nothing - never to IA/IC rows - and the checksheet-work queue reports every stage NOT_CONFIGURED.
Applicability writes accept IA0/IC0 since migration 026 (this file's fixture configures none).
"""

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.api.integration import resolve_applicability
from app.database.base import Base
from app.domain.schedule_matrix import SCHEDULE_MATRIX, is_valid_schedule_pair
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import MINOR_SCHEDULE_VARIANTS, ChecksheetHeaderCreate
from app.schemas.checksheet_template_applicability import ChecksheetTemplateApplicabilityCreate
from app.services import operations_dashboard_client as client_module
from app.services.checksheet_template_applicability_service import create_applicability
from app.services.checksheet_work_service import (
    TA_NOT_CONFIGURED_REASON,
    TB_NOT_CONFIGURED_REASON,
    get_checksheet_work,
)

SHED_VISIT_ID = 777
STAGES = ("TEST_BEFORE", "SCHEDULE_INSPECTION", "TEST_AFTER")


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield db
    finally:
        db.close()


def _seed(db):
    """SHIFT section + technician, a 3_PHASE locomotive, and ONE template configured for IA and
    IC on every stage - the sibling variants an IA0/IC0 visit must never borrow from."""
    shift = Section(name="SHIFT")
    db.add(shift)
    db.commit()
    user = User(employee_id="TEC1", name="T", mobile="9000000001", email="t@example.com",
                password_hash="x", role="Technician", is_active=True, section_id=shift.id)
    loco = Locomotive(loco_number="39126", loco_model="WAG9HC", technology="3_PHASE", is_active=True)
    template = ChecksheetTemplate(template_code="TPL", version=1, section_id=shift.id,
                                  technology="3_PHASE", template_name="TPL", is_active=True)
    db.add_all([user, loco, template])
    db.commit()
    for variant in ("IA", "IC"):
        for stage in STAGES:
            db.add(ChecksheetTemplateApplicability(
                template_id=template.id, schedule_family="MINOR", schedule_variant=variant,
                workflow_stage_type=stage, is_required=True, is_active=True))
    db.commit()
    return shift, user, loco, template


def _visit(monkeypatch, variant):
    visit = {"shed_visit_id": SHED_VISIT_ID, "loco_number": "39126", "schedule_family": "MINOR",
             "schedule_variant": variant, "status": "IN_SHED", "arrival_at": "2026-09-14T10:00:00+00:00"}
    monkeypatch.setattr(client_module, "fetch_active_shed_visits", lambda schedule_family=None: [visit])


def _header_payload(**fields):
    return ChecksheetHeaderCreate(locomotive_id=1, section_id=1, template_id=1, work_type="IA",
                                  values=[], **fields)


# ----------------------------------------------------------------------- vocabulary --

def test_ia0_ic0_are_distinct_minor_variants():
    assert MINOR_SCHEDULE_VARIANTS == ("IA", "IA0", "IB", "IC", "IC0")
    assert SCHEDULE_MATRIX["MINOR"] == frozenset({"IA", "IA0", "IB", "IC", "IC0"})
    assert SCHEDULE_MATRIX["MAJOR"] == frozenset({"IOH", "TOH"})
    assert is_valid_schedule_pair("MINOR", "IA0") and is_valid_schedule_pair("MINOR", "IC0")
    assert not is_valid_schedule_pair("MAJOR", "IA0") and not is_valid_schedule_pair("MAJOR", "IC0")


@pytest.mark.parametrize("variant", ["IA0", "IC0"])
def test_header_schema_accepts_exact_variant(variant):
    payload = _header_payload(shed_visit_id=1, schedule_family="MINOR", schedule_variant=variant,
                              workflow_stage_type="TEST_BEFORE")
    assert payload.schedule_variant == variant   # never normalized


@pytest.mark.parametrize("family,variant,stage", [
    ("MINOR", "IA1", "TEST_BEFORE"), ("MINOR", "ia0", "TEST_BEFORE"),
    ("MAJOR", "IA0", None), ("MAJOR", "IC0", None),
])
def test_header_schema_rejects_invalid_pairs(family, variant, stage):
    with pytest.raises(ValidationError):
        _header_payload(shed_visit_id=1, schedule_family=family, schedule_variant=variant,
                        workflow_stage_type=stage)


@pytest.mark.parametrize("family,variant,stage,ok", [
    ("MINOR", "IA0", "TEST_BEFORE", True),
    ("MINOR", "IC0", "SCHEDULE_INSPECTION", True),
    ("MINOR", "IA", "TEST_AFTER", True),
    ("MAJOR", "IOH", None, True),
    ("MAJOR", "IA0", None, False),
    ("MINOR", "IA0", None, False),
    ("MINOR", "IA1", "TEST_BEFORE", False),
])
def test_header_db_constraints_mirror_migration_025(db_session, family, variant, stage, ok):
    shift, _user, loco, template = _seed(db_session)
    db_session.add(ChecksheetHeader(
        locomotive_id=loco.id, section_id=shift.id, template_id=template.id, status="DRAFT",
        technician_mobile="9000000001", work_type="IA",
        shed_visit_id=SHED_VISIT_ID, schedule_family=family, schedule_variant=variant,
        workflow_stage_type=stage))
    if ok:
        db_session.commit()
    else:
        with pytest.raises(IntegrityError, match="CHECK constraint failed"):
            db_session.commit()


# ------------------------------------------------------------- resolution: no fallback --

@pytest.mark.parametrize("variant", ["IA0", "IC0"])
@pytest.mark.parametrize("stage", STAGES)
def test_resolver_returns_nothing_for_unconfigured_variant(db_session, variant, stage):
    _seed(db_session)
    assert resolve_applicability(loco_type="WAG9HC", schedule_family="MINOR", schedule_variant=variant,
                                 workflow_stage_type=stage, db=db_session) == []


def test_resolver_still_returns_ia_rows_for_ia(db_session):
    _seed(db_session)
    rows = resolve_applicability(loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IA",
                                 workflow_stage_type="TEST_BEFORE", db=db_session)
    assert len(rows) == 1


def test_resolver_still_rejects_unknown_variant(db_session):
    _seed(db_session)
    with pytest.raises(HTTPException) as exc:
        resolve_applicability(loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IA1",
                              workflow_stage_type="TEST_BEFORE", db=db_session)
    assert exc.value.status_code == 400


@pytest.mark.parametrize("variant", ["IA0", "IC0"])
def test_applicability_can_be_created_for_new_variants_since_migration_026(db_session, variant):
    _shift, _user, _loco, template = _seed(db_session)
    row = create_applicability(db_session, ChecksheetTemplateApplicabilityCreate(
        template_id=template.id, schedule_family="MINOR", schedule_variant=variant,
        workflow_stage_type="TEST_BEFORE", is_required=True))
    assert row.schedule_variant == variant


# -------------------------------------------------------------- work queue: unconfigured --

@pytest.mark.parametrize("variant", ["IA0", "IC0"])
def test_work_queue_reports_every_stage_not_configured(monkeypatch, db_session, variant):
    _shift, user, _loco, _template = _seed(db_session)
    _visit(monkeypatch, variant)

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.schedule_variant == variant
    assert result.test_before.available is False
    assert result.test_before.template_id is None
    assert result.test_before.locked_reason == TB_NOT_CONFIGURED_REASON
    assert result.test_after.available is False
    assert result.test_after.template_id is None
    assert result.test_after.locked_reason == TA_NOT_CONFIGURED_REASON


def test_ia_work_queue_is_unchanged(monkeypatch, db_session):
    _shift, user, _loco, template = _seed(db_session)
    _visit(monkeypatch, "IA")

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.test_before.available is True
    assert result.test_before.template_id == template.id
