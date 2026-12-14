"""A workflow stage carries MORE THAN ONE performa.

A 3_PHASE Minor visit's Test Before is now two independent checksheets - the existing
Electrical/Pneumatic performa (3PH-TBTA) and the new Bogie & Underframe one - and likewise its
Test After. Each has its own template, its own checksheet_header, its own values and its own
submission; the stage is satisfied only when every required performa in it is.

The identity that changed is the duplicate guard: it used to be (visit, stage), which made a
second performa in the same stage look like a duplicate of the first and silently resume it. It is
now (visit, stage, template).
"""

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.locomotive import Locomotive
from app.models.section import Section
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401 - mapper registration
from app.services import checksheet_visibility_service, checksheet_work_service
from app.services.frozen_work_package import FrozenPackage, FrozenRequirement

ELECTRICAL = 901
BOGIE = 902
VISIT = 7001


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def world(db):
    db.add(Section(id=18, name="SHIFT"))
    db.add(Locomotive(id=1, loco_number="39018", loco_model="WAG9HC", technology="3_PHASE", is_active=True))
    db.add(User(id=1, employee_id="T1", name="Tech", mobile="9000000001", email=None,
                password_hash="x", role="Technician", is_active=True, section_id=18))
    db.add_all([
        ChecksheetTemplate(id=ELECTRICAL, template_code="3PH-TBTA", version=1, equipment_id=None,
                           section_id=18, technology="3_PHASE",
                           template_name="3 Phase Loco Test Before / Test After", is_active=True),
        ChecksheetTemplate(id=BOGIE, template_code="3PH-BOGIE-TBTA", version=1, equipment_id=None,
                           section_id=18, technology="3_PHASE",
                           template_name="3 Phase Loco Bogie & Under Frame Test Before / Test After",
                           is_active=True),
        ChecksheetTemplate(id=903, template_code="MINSP-OPTIONAL", version=1, equipment_id=None,
                           section_id=18, technology="3_PHASE", template_name="Optional inspection",
                           is_active=True),
    ])
    db.commit()
    for template_id in (ELECTRICAL, BOGIE):
        for stage in ("TEST_BEFORE", "TEST_AFTER"):
            for variant in ("IA", "IA0", "IB", "IC", "IC0"):
                db.add(ChecksheetTemplateApplicability(
                    template_id=template_id, schedule_family="MINOR", schedule_variant=variant,
                    workflow_stage_type=stage, is_required=True, is_active=True))
    for variant in ("IA", "IA0", "IB", "IC", "IC0"):
        db.add(ChecksheetTemplateApplicability(
            template_id=903, schedule_family="MINOR", schedule_variant=variant,
            workflow_stage_type="SCHEDULE_INSPECTION", is_required=False, is_active=True))
    db.commit()
    return db


def _header(db, template_id, stage, status="DRAFT"):
    header = ChecksheetHeader(
        locomotive_id=1, section_id=18, equipment_id=None, template_id=template_id,
        technician_mobile="9000000001", work_type="IA", status=status,
        shed_visit_id=VISIT, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type=stage,
    )
    db.add(header)
    db.commit()
    return header


# ============================================================== identity: (visit, stage, template) ==

def test_a_second_performa_in_the_same_stage_is_not_a_duplicate(world):
    db = world
    electrical_tb = _header(db, ELECTRICAL, "TEST_BEFORE")

    # The Bogie Test Before of the SAME visit resolves to nothing: it is new work, not a duplicate.
    assert checksheet_visibility_service.find_stage_instance(db, VISIT, "TEST_BEFORE", BOGIE) is None
    # ...while the Electrical one still resolves to its own row.
    found = checksheet_visibility_service.find_stage_instance(db, VISIT, "TEST_BEFORE", ELECTRICAL)
    assert found is not None and found.id == electrical_tb.id


def test_the_same_performa_twice_in_one_stage_is_a_duplicate(world):
    db = world
    bogie_tb = _header(db, BOGIE, "TEST_BEFORE")
    found = checksheet_visibility_service.find_stage_instance(db, VISIT, "TEST_BEFORE", BOGIE)
    assert found is not None and found.id == bogie_tb.id


@pytest.mark.parametrize("stage", ["TEST_BEFORE", "TEST_AFTER"])
def test_both_performas_coexist_in_one_stage(world, stage):
    db = world
    electrical = _header(db, ELECTRICAL, stage)
    bogie = _header(db, BOGIE, stage)

    rows = db.query(ChecksheetHeader).filter(
        ChecksheetHeader.shed_visit_id == VISIT, ChecksheetHeader.workflow_stage_type == stage
    ).all()
    assert {r.id for r in rows} == {electrical.id, bogie.id}
    assert {r.template_id for r in rows} == {ELECTRICAL, BOGIE}
    # Each resolves to its own row - never the other's.
    assert checksheet_visibility_service.find_stage_instance(db, VISIT, stage, ELECTRICAL).id == electrical.id
    assert checksheet_visibility_service.find_stage_instance(db, VISIT, stage, BOGIE).id == bogie.id


def test_the_stage_wide_lookup_is_still_available_for_callers_that_want_it(world):
    db = world
    first = _header(db, ELECTRICAL, "TEST_BEFORE")
    _header(db, BOGIE, "TEST_BEFORE")
    assert checksheet_visibility_service.find_stage_instance(db, VISIT, "TEST_BEFORE").id == first.id


def test_the_creation_guard_refuses_only_the_same_performa(world, monkeypatch):
    """assert_requirement_actionable: a different template in the same stage is new work."""
    db = world
    submitted = _header(db, ELECTRICAL, "TEST_BEFORE", status="SUBMITTED")

    new_bogie = ChecksheetHeader(
        locomotive_id=1, section_id=18, template_id=BOGIE, technician_mobile="9000000001",
        work_type="IA", status="DRAFT", shed_visit_id=VISIT, schedule_family="MINOR",
        schedule_variant="IA", workflow_stage_type="TEST_BEFORE",
    )
    # Allowed: no exception.
    checksheet_visibility_service.assert_requirement_actionable(db, new_bogie)

    duplicate_electrical = ChecksheetHeader(
        locomotive_id=1, section_id=18, template_id=ELECTRICAL, technician_mobile="9000000001",
        work_type="IA", status="DRAFT", shed_visit_id=VISIT, schedule_family="MINOR",
        schedule_variant="IA", workflow_stage_type="TEST_BEFORE",
    )
    with pytest.raises(Exception) as exc:
        checksheet_visibility_service.assert_requirement_actionable(db, duplicate_electrical)
    assert str(submitted.id) in str(exc.value) or "already" in str(exc.value).lower()


# ================================================================================ the stage gates ==

INSPECTION = 903


def _requirement(rid, stage, template_id, is_required=True):
    return FrozenRequirement(requirement_id=rid, workflow_stage_type=stage, template_id=template_id,
                             applicability_id=None, is_required=is_required, is_active=True,
                             minor_inspection_equipment_id=None)


def _package():
    """The visit's frozen work package: TWO required performas at Test Before and two at Test
    After, plus one optional Inspection row so the Inspection half of the gate is out of the way
    and what this test measures is purely the Test Before half."""
    return FrozenPackage(frozen=True, configuration_complete=True, requirements=(
        _requirement(1, "TEST_BEFORE", ELECTRICAL),
        _requirement(2, "TEST_BEFORE", BOGIE),
        _requirement(3, "TEST_AFTER", ELECTRICAL),
        _requirement(4, "TEST_AFTER", BOGIE),
        _requirement(5, "SCHEDULE_INSPECTION", INSPECTION, is_required=False),
    ))


def _tb_satisfied(db, **kw):
    available, reason, _rows = checksheet_work_service.compute_test_after_availability(
        db, VISIT, "3_PHASE", "IA", inspection_completed=True, loco_model="WAG9HC",
        package=_package(), **kw
    )
    return available, reason


def test_test_after_stays_locked_until_every_test_before_performa_is_submitted(world):
    db = world
    available, _ = _tb_satisfied(db)
    assert available is False, "nothing submitted yet"

    _header(db, ELECTRICAL, "TEST_BEFORE", status="SUBMITTED")
    available, reason = _tb_satisfied(db)
    assert available is False, "only the Electrical/Pneumatic Test Before is in"

    _header(db, BOGIE, "TEST_BEFORE", status="SUBMITTED")
    available, _ = _tb_satisfied(db)
    assert available is True, "both Test Before performas are in"


def test_only_the_bogie_test_before_is_not_enough_either(world):
    db = world
    _header(db, BOGIE, "TEST_BEFORE", status="SUBMITTED")
    available, _ = _tb_satisfied(db)
    assert available is False


def test_an_admin_skip_is_stage_wide_and_fabricates_no_checksheet(world):
    """Skip satisfies every required Test Before performa at once - no fake rows are written."""
    db = world
    available, _ = _tb_satisfied(db, test_before_skipped=True)
    assert available is True
    assert db.query(ChecksheetHeader).filter(
        ChecksheetHeader.shed_visit_id == VISIT).count() == 0, "a skip never creates a checksheet"


@pytest.mark.parametrize("submitted,expected", [
    ([], False),
    ([ELECTRICAL], False),
    ([BOGIE], False),
    ([ELECTRICAL, BOGIE], True),
])
def test_test_after_stage_completion_needs_every_performa(world, submitted, expected):
    """The Test After stage itself: satisfied only when both its performas are settled."""
    db = world
    for template_id in submitted:
        _header(db, template_id, "TEST_AFTER", status="SUBMITTED")

    rows = [
        type("Row", (), {"template_id": ELECTRICAL, "is_required": True})(),
        type("Row", (), {"template_id": BOGIE, "is_required": True})(),
    ]
    satisfied = all(
        checksheet_work_service._is_satisfied(
            checksheet_work_service._latest_header(db, VISIT, "TEST_AFTER", row.template_id))
        for row in rows
    )
    assert satisfied is expected


@pytest.mark.parametrize("status,expected", [("SUBMITTED", True), ("APPROVED", True),
                                             ("DRAFT", False), ("REJECTED", False)])
def test_settled_state_semantics_are_unchanged(world, status, expected):
    db = world
    _header(db, BOGIE, "TEST_BEFORE", status=status)
    header = checksheet_work_service._latest_header(db, VISIT, "TEST_BEFORE", BOGIE)
    assert checksheet_work_service._is_satisfied(header) is expected
