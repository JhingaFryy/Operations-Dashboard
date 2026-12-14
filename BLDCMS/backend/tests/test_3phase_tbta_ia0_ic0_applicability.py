"""3-Phase TB/TA applicability for IA0 / IC0 (migrations 026 + 027).

Fixture mirrors live rdcms after 027: ONE shared SHIFT/3_PHASE/equipment-NULL performa (the
3PH-TBTA template, id 179 in production) mapped to TEST_BEFORE and TEST_AFTER for IA, IB, IC, IA0
and IC0. No SCHEDULE_INSPECTION rows; nothing for CONVENTIONAL.
"""

import re
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.api.integration import resolve_applicability
from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import (
    VALID_SCHEDULE_VARIANTS,
    ChecksheetTemplateApplicability,
)
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_template_applicability import ChecksheetTemplateApplicabilityCreate
from app.services import operations_dashboard_client as client_module
from app.services.checksheet_template_applicability_service import create_applicability
from app.services.checksheet_work_service import (
    TA_LOCKED_REASON,
    TA_NOT_CONFIGURED_REASON,
    TB_NOT_CONFIGURED_REASON,
    get_checksheet_work,
)

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
VISIT_ID = 9
MINOR = ("IA", "IA0", "IB", "IC", "IC0")
TB_TA = ("TEST_BEFORE", "TEST_AFTER")


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def world(db):
    shift = Section(name="SHIFT")
    m4 = Section(name="M4-HR")
    db.add_all([shift, m4])
    db.commit()
    users = {
        "shift": User(employee_id="SHIFT1", name="S", mobile="9000000001", email="s@x.com", password_hash="x",
                      role="Technician", is_active=True, section_id=shift.id),
        "m4": User(employee_id="M4HR01", name="M", mobile="9000000002", email="m@x.com", password_hash="x",
                   role="Technician", is_active=True, section_id=m4.id),
    }
    locos = {
        "3PH": Locomotive(loco_number="39015", loco_model="WAP-7", technology="3_PHASE", is_active=True),
        "CONV": Locomotive(loco_number="22560", loco_model="WAP-4", technology="CONVENTIONAL", is_active=True),
    }
    tbta = ChecksheetTemplate(template_code="3PH-TBTA", version=1, section_id=shift.id, equipment_id=None,
                              technology="3_PHASE", template_name="3 Phase Loco Test Before / Test After",
                              is_active=True)
    db.add_all([*users.values(), *locos.values(), tbta])
    db.commit()

    rows = {}
    for variant in MINOR:
        for stage in TB_TA:
            rows[(variant, stage)] = create_applicability(db, ChecksheetTemplateApplicabilityCreate(
                template_id=tbta.id, schedule_family="MINOR", schedule_variant=variant,
                workflow_stage_type=stage, is_required=True))
    return {"db": db, "shift": shift, "users": users, "locos": locos, "tbta": tbta, "rows": rows}


def _active_visit(monkeypatch, variant, loco_number="39015"):
    visit = {"shed_visit_id": VISIT_ID, "loco_number": loco_number, "schedule_family": "MINOR",
             "schedule_variant": variant, "status": "IN_SHED", "arrival_at": "2026-09-14T07:00:00+05:30"}
    monkeypatch.setattr(client_module, "fetch_active_shed_visits", lambda schedule_family=None: [visit])


def _submit(w, variant, stage, status="SUBMITTED", loco="3PH", visit_id=VISIT_ID):
    w["db"].add(ChecksheetHeader(
        locomotive_id=w["locos"][loco].id, section_id=w["shift"].id, template_id=w["tbta"].id,
        technician_mobile="9000000001", work_type=variant, status=status, shed_visit_id=visit_id,
        schedule_family="MINOR", schedule_variant=variant, workflow_stage_type=stage))
    w["db"].commit()


# ------------------------------------------------------------------ schema contract --

def test_model_vocabulary_matches_migration_026():
    sql = re.sub(r"--[^\n]*", "", (MIGRATIONS / "026_applicability_minor_variants_ia0_ic0.sql").read_text())
    body = re.search(r"chk_applicability_schedule_variant\s+CHECK\s*\(\s*schedule_variant\s+IN\s*\(([^)]*)\)", sql).group(1)
    assert tuple(re.findall(r"'([A-Z0-9]+)'", body)) == VALID_SCHEDULE_VARIANTS == MINOR


@pytest.mark.parametrize("variant", ["IA0", "IC0"])
def test_applicability_accepts_new_variants(world, variant):
    assert world["rows"][(variant, "TEST_BEFORE")].schedule_variant == variant


@pytest.mark.parametrize("variant", ["IA1", "ia0", "IOH", "IA 0", ""])
def test_invalid_minor_variant_rejected_by_service(world, variant):
    with pytest.raises(HTTPException) as exc:
        create_applicability(world["db"], ChecksheetTemplateApplicabilityCreate(
            template_id=world["tbta"].id, schedule_family="MINOR", schedule_variant=variant,
            workflow_stage_type="SCHEDULE_INSPECTION", is_required=True))
    assert exc.value.status_code == 400


@pytest.mark.parametrize("family,variant", [("MINOR", "IA1"), ("MAJOR", "IA0"), ("MAJOR", "IOH")])
def test_invalid_rows_rejected_by_db_check(world, family, variant):
    world["db"].add(ChecksheetTemplateApplicability(
        template_id=world["tbta"].id, schedule_family=family, schedule_variant=variant,
        workflow_stage_type="SCHEDULE_INSPECTION", is_required=True, is_active=True))
    with pytest.raises(IntegrityError, match="CHECK constraint failed"):
        world["db"].commit()


def test_duplicate_identity_rejected(world):
    with pytest.raises(HTTPException):
        create_applicability(world["db"], ChecksheetTemplateApplicabilityCreate(
            template_id=world["tbta"].id, schedule_family="MINOR", schedule_variant="IA0",
            workflow_stage_type="TEST_BEFORE", is_required=True))


def test_one_template_shared_by_all_ten_rows(world):
    db = world["db"]
    assert db.query(ChecksheetTemplate).count() == 1
    assert {r.template_id for r in db.query(ChecksheetTemplateApplicability)} == {world["tbta"].id}
    assert db.query(ChecksheetTemplateApplicability).count() == 10
    assert db.query(ChecksheetTemplateApplicability).filter_by(workflow_stage_type="SCHEDULE_INSPECTION").count() == 0


# ---------------------------------------------------------------- exact-match resolver --

@pytest.mark.parametrize("variant", MINOR)
@pytest.mark.parametrize("stage", TB_TA)
def test_resolver_returns_only_the_exact_variants_row(world, variant, stage):
    result = resolve_applicability(loco_type="WAP-7", schedule_family="MINOR", schedule_variant=variant,
                                   workflow_stage_type=stage, db=world["db"])
    assert [r.applicability_id for r in result] == [world["rows"][(variant, stage)].id]
    assert result[0].template_id == world["tbta"].id


@pytest.mark.parametrize("variant,other", [("IA", "IA0"), ("IA0", "IA"), ("IC", "IC0"), ("IC0", "IC"),
                                           ("IB", "IA0"), ("IB", "IC0")])
def test_resolver_never_crosses_variants(world, variant, other):
    got = {r.applicability_id for stage in TB_TA for r in resolve_applicability(
        loco_type="WAP-7", schedule_family="MINOR", schedule_variant=variant,
        workflow_stage_type=stage, db=world["db"])}
    assert not got & {world["rows"][(other, stage)].id for stage in TB_TA}


@pytest.mark.parametrize("variant", MINOR)
def test_inspection_resolves_to_nothing(world, variant):
    assert resolve_applicability(loco_type="WAP-7", schedule_family="MINOR", schedule_variant=variant,
                                 workflow_stage_type="SCHEDULE_INSPECTION", db=world["db"]) == []


@pytest.mark.parametrize("variant", MINOR)
@pytest.mark.parametrize("stage", TB_TA)
def test_conventional_never_receives_the_3_phase_template(world, variant, stage):
    assert resolve_applicability(loco_type="WAP-4", schedule_family="MINOR", schedule_variant=variant,
                                 workflow_stage_type=stage, db=world["db"]) == []


# ----------------------------------------------------------------------- work queue --

@pytest.mark.parametrize("variant", ["IA0", "IC0"])
def test_shift_sees_test_before_from_the_shared_template(monkeypatch, world, variant):
    _active_visit(monkeypatch, variant)
    work = get_checksheet_work(world["db"], VISIT_ID, world["users"]["shift"])
    assert work.configured is True
    assert work.test_before.available is True
    assert work.test_before.template_id == world["tbta"].id
    assert work.test_before.applicability_id == world["rows"][(variant, "TEST_BEFORE")].id
    assert work.test_after.template_id == world["tbta"].id
    assert work.test_after.available is False
    assert work.test_after.locked_reason == TA_LOCKED_REASON


@pytest.mark.parametrize("variant", ["IA0", "IC0"])
def test_non_shift_section_never_receives_the_shift_performa(monkeypatch, world, variant):
    _active_visit(monkeypatch, variant)
    work = get_checksheet_work(world["db"], VISIT_ID, world["users"]["m4"])
    assert work.test_before is None and work.test_after is None
    assert work.inspection_items == []


@pytest.mark.parametrize("variant", ["IA0", "IC0"])
@pytest.mark.parametrize("tb_status", ["SUBMITTED", "UNDER_REVIEW", "APPROVED"])
def test_ta_opens_provisionally_when_tb_satisfied_even_if_inspection_unconfigured(monkeypatch, world, variant, tb_status):
    """An Inspection stage with no configuration is still NOT a completed Inspection stage - so Test After
    opens only provisionally: its readings cannot be submitted, and Operations Dashboard never completes
    an unconfigured inspection, so Test After can never complete or reach Ready on it."""
    # Migration 091 (approved Option 2): Test After ACCESS no longer waits for the inspection; readings saved
    # now are provisional, cannot be submitted, and OD still refuses to complete Test After / mark Ready without
    # a COMPLETED (and configured) Schedule Inspection.
    _active_visit(monkeypatch, variant)
    _submit(world, variant, "TEST_BEFORE", status=tb_status)
    work = get_checksheet_work(world["db"], VISIT_ID, world["users"]["shift"])
    assert work.test_before.existing_status == tb_status
    assert work.test_after.available is True and work.test_after.provisional is True


def test_tb_submitted_on_another_ia_visit_does_not_count_for_this_ia0_visit(monkeypatch, world):
    """Satisfaction is per visit. (A checksheet declaring IA on an IA0 visit cannot be created at
    all - checksheet_service rejects the schedule mismatch - so the realistic cross-variant case is
    a different visit of the same locomotive/template.)"""
    _active_visit(monkeypatch, "IA0")
    _submit(world, "IA", "TEST_BEFORE", visit_id=VISIT_ID - 1)
    work = get_checksheet_work(world["db"], VISIT_ID, world["users"]["shift"])
    assert work.test_before.existing_checksheet_id is None
    assert work.test_after.available is False


@pytest.mark.parametrize("variant", MINOR)
def test_conventional_visit_is_honestly_unconfigured(monkeypatch, world, variant):
    _active_visit(monkeypatch, variant, loco_number="22560")
    work = get_checksheet_work(world["db"], VISIT_ID, world["users"]["shift"])
    assert work.test_before.available is False and work.test_before.template_id is None
    assert work.test_before.locked_reason == TB_NOT_CONFIGURED_REASON
    assert work.test_after.available is False and work.test_after.template_id is None
    assert work.test_after.locked_reason == TA_NOT_CONFIGURED_REASON
