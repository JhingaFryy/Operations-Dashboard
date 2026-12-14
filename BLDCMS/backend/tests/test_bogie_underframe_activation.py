"""Activation consequences: frozen visits, Conventional scope, and one report per performa.

Activating the Bogie & Underframe performa changes what a NEW visit's work package contains. It
must change nothing about a visit that is already open: a visit's frozen work package is its
authoritative scope and is never re-resolved (app/services/frozen_work_package.py).
"""

from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_value import ChecksheetValue  # noqa: F401 - mapper registration
from app.models.digital_signature import DigitalSignature  # noqa: F401 - mapper registration
from app.models.equipment import Equipment  # noqa: F401 - mapper registration
from app.models.template_field import TemplateField  # noqa: F401 - mapper registration
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.locomotive import Locomotive
from app.models.section import Section
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401 - mapper registration
from app.services import tb_ta_report_service
from app.services.checksheet_template_applicability_service import resolve_applicable_templates
from app.services.frozen_work_package import FrozenPackage, FrozenRequirement, scoped_rows

BACKEND = Path(__file__).resolve().parents[1]
MIGRATIONS = BACKEND / "migrations"

ELECTRICAL, BOGIE_3PH, BOGIE_CONV = 901, 902, 903
OLD_VISIT, NEW_VISIT = 7001, 7002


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
def activated(db):
    """The world AFTER activation: both Bogie performas carry applicability for both stages."""
    db.add(Section(id=18, name="SHIFT"))
    db.add_all([
        Locomotive(id=1, loco_number="44432", loco_model="WAG9HC", technology="3_PHASE", is_active=True),
        Locomotive(id=2, loco_number="22001", loco_model="WAP-4", technology="CONVENTIONAL", is_active=True),
    ])
    db.add_all([
        ChecksheetTemplate(id=ELECTRICAL, template_code="3PH-TBTA", version=1, section_id=18,
                           technology="3_PHASE", template_name="Electrical/Pneumatic", is_active=True),
        ChecksheetTemplate(id=BOGIE_3PH, template_code="3PH-BOGIE-TBTA", version=1, section_id=18,
                           technology="3_PHASE", template_name="Bogie & Under Frame", is_active=True),
        ChecksheetTemplate(id=BOGIE_CONV, template_code="CONV-BOGIE-TBTA", version=1, section_id=18,
                           technology="CONVENTIONAL", template_name="Bogie & Under Frame", is_active=True),
    ])
    db.commit()
    for template_id in (ELECTRICAL, BOGIE_3PH, BOGIE_CONV):
        for stage in ("TEST_BEFORE", "TEST_AFTER"):
            for variant in ("IA", "IA0", "IB", "IC", "IC0"):
                db.add(ChecksheetTemplateApplicability(
                    template_id=template_id, schedule_family="MINOR", schedule_variant=variant,
                    workflow_stage_type=stage, is_required=True, is_active=True))
    db.commit()
    return db


# =============================================================== a NEW visit gets both performas ==

@pytest.mark.parametrize("variant", ["IA", "IA0", "IB", "IC", "IC0"])
@pytest.mark.parametrize("stage", ["TEST_BEFORE", "TEST_AFTER"])
def test_a_new_3phase_visit_has_two_performas_per_stage(activated, variant, stage):
    rows = resolve_applicable_templates(
        activated, technology="3_PHASE", schedule_family="MINOR", schedule_variant=variant,
        workflow_stage_type=stage, loco_model="WAG9HC")
    assert {r.template_id for r in rows} == {ELECTRICAL, BOGIE_3PH}


@pytest.mark.parametrize("variant", ["IA", "IA0", "IB", "IC", "IC0"])
@pytest.mark.parametrize("stage", ["TEST_BEFORE", "TEST_AFTER"])
def test_a_new_conventional_visit_gets_the_bogie_performa_only(activated, variant, stage):
    """Conventional moves from NOT_CONFIGURED to configured - with Bogie & Underframe alone. No
    Electrical/Pneumatic Conventional performa is invented."""
    rows = resolve_applicable_templates(
        activated, technology="CONVENTIONAL", schedule_family="MINOR", schedule_variant=variant,
        workflow_stage_type=stage, loco_model="WAP-4")
    assert {r.template_id for r in rows} == {BOGIE_CONV}


# ======================================================================== frozen visits are inert ==

def _old_package():
    """A visit frozen BEFORE activation: one Electrical/Pneumatic performa per stage, nothing else."""
    return FrozenPackage(frozen=True, configuration_complete=True, requirements=(
        FrozenRequirement(1, "TEST_BEFORE", ELECTRICAL, None, True, True, None),
        FrozenRequirement(2, "TEST_AFTER", ELECTRICAL, None, True, True, None),
    ))


@pytest.mark.parametrize("stage", ["TEST_BEFORE", "TEST_AFTER"])
def test_an_already_frozen_visit_never_gains_the_bogie_performa(activated, stage):
    rows = scoped_rows(activated, _old_package(), "3_PHASE", "IA", stage, "WAG9HC")

    assert [r.template_id for r in rows] == [ELECTRICAL]
    assert BOGIE_3PH not in {r.template_id for r in rows}, "no Bogie work item appears on an open visit"


def test_a_visit_frozen_after_activation_carries_both(activated):
    new_package = FrozenPackage(frozen=True, configuration_complete=True, requirements=(
        FrozenRequirement(1, "TEST_BEFORE", ELECTRICAL, None, True, True, None),
        FrozenRequirement(2, "TEST_BEFORE", BOGIE_3PH, None, True, True, None),
    ))
    rows = scoped_rows(activated, new_package, "3_PHASE", "IA", "TEST_BEFORE", "WAG9HC")
    assert {r.template_id for r in rows} == {ELECTRICAL, BOGIE_3PH}


def test_the_activation_migration_never_writes_to_a_visit():
    body = (MIGRATIONS / "063_activate_bogie_underframe_applicability.sql").read_text()
    for table in ("shed_visits", "shed_visit_checksheet_packages", "shed_visit_checksheet_requirements"):
        assert f"INSERT INTO {table}" not in body
        assert f"UPDATE {table}" not in body
        assert f"DELETE FROM {table}" not in body
    # ...and it proves it, by asserting the counts are unchanged.
    assert "frozen work packages changed during activation" in body
    assert "frozen visit requirements changed during activation" in body


def test_the_seeds_are_inert_until_activation():
    """061 and 062 must not make their templates reachable - only 063 does."""
    for name in ("061_seed_bogie_underframe_conventional.sql", "062_seed_bogie_underframe_3phase.sql"):
        body = (MIGRATIONS / name).read_text()
        assert "INSERT INTO checksheet_template_applicability" not in body
        assert "this seed must not create applicability rows" in body

    activation = (MIGRATIONS / "063_activate_bogie_underframe_applicability.sql").read_text()
    assert "INSERT INTO checksheet_template_applicability" in activation
    assert "expected 20 applicability rows" in activation


# ================================================================== one report per performa family ==

def _header(db, visit, template_id, stage, status="SUBMITTED"):
    header = ChecksheetHeader(
        locomotive_id=1, section_id=18, template_id=template_id, technician_mobile="9000000001",
        work_type="IA", status=status, shed_visit_id=visit, schedule_family="MINOR",
        schedule_variant="IA", workflow_stage_type=stage,
    )
    db.add(header)
    db.commit()
    return header


def test_each_performa_pairs_with_its_own_test_after(activated):
    db = activated
    electrical_tb = _header(db, NEW_VISIT, ELECTRICAL, "TEST_BEFORE")
    bogie_tb = _header(db, NEW_VISIT, BOGIE_3PH, "TEST_BEFORE")
    electrical_ta = _header(db, NEW_VISIT, ELECTRICAL, "TEST_AFTER")
    bogie_ta = _header(db, NEW_VISIT, BOGIE_3PH, "TEST_AFTER")

    tb, ta = tb_ta_report_service.get_tb_ta_pair(db, NEW_VISIT, template_id=ELECTRICAL)
    assert (tb.id, ta.id) == (electrical_tb.id, electrical_ta.id)

    tb, ta = tb_ta_report_service.get_tb_ta_pair(db, NEW_VISIT, template_id=BOGIE_3PH)
    assert (tb.id, ta.id) == (bogie_tb.id, bogie_ta.id)


def test_a_report_never_cross_pairs_by_earliest_header(activated):
    """The exact defect the old 'earliest header of each stage' pairing would produce: the Bogie
    Test Before rendered against the Electrical/Pneumatic Test After."""
    db = activated
    _header(db, NEW_VISIT, ELECTRICAL, "TEST_BEFORE")
    bogie_tb = _header(db, NEW_VISIT, BOGIE_3PH, "TEST_BEFORE")
    electrical_ta = _header(db, NEW_VISIT, ELECTRICAL, "TEST_AFTER")

    tb, ta = tb_ta_report_service.get_tb_ta_pair(db, NEW_VISIT, template_id=BOGIE_3PH)
    assert tb.id == bogie_tb.id
    assert ta is None, "the Bogie Test After does not exist yet - the Electrical one is not borrowed"
    assert ta != electrical_ta


def test_the_visit_lists_every_performa_it_has_in_a_stage(activated):
    db = activated
    _header(db, NEW_VISIT, ELECTRICAL, "TEST_BEFORE")
    _header(db, NEW_VISIT, BOGIE_3PH, "TEST_BEFORE")
    assert tb_ta_report_service.list_stage_templates(db, NEW_VISIT, "TEST_BEFORE") == [ELECTRICAL, BOGIE_3PH]
    assert tb_ta_report_service.list_stage_templates(db, NEW_VISIT, "TEST_AFTER") == []


def test_without_a_template_the_first_performa_is_reported(activated):
    db = activated
    electrical_tb = _header(db, NEW_VISIT, ELECTRICAL, "TEST_BEFORE")
    _header(db, NEW_VISIT, BOGIE_3PH, "TEST_BEFORE")
    tb, _ta = tb_ta_report_service.get_tb_ta_pair(db, NEW_VISIT)
    assert tb.id == electrical_tb.id
