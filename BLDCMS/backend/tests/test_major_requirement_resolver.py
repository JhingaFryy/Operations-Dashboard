"""Operational Control phase: shed-wide MAJOR requirement resolution.

Backs Operations Dashboard's per-visit requirement snapshot for IOH/TOH visits. Verifies it
reuses the existing Major resolver's Pattern A/B/C rules across every section and - critically -
never fabricates a requirement for a section that has nothing configured.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User  # noqa: F401
from app.models.user_session import UserSession  # noqa: F401
from app.models.checksheet_header import ChecksheetHeader  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.notification import Notification  # noqa: F401
from app.services.major_requirement_resolver import resolve_major_requirements_for_shed


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield db
    finally:
        db.close()


def _section(db, id, name):
    db.add(Section(id=id, name=name))
    db.commit()


def _equipment(db, id, name, code):
    db.add(Equipment(id=id, equipment_name=name, equipment_code=code, is_active=True))
    db.commit()


def _map(db, id, section_id, equipment_id, technology="3_PHASE"):
    db.add(SectionEquipmentMap(id=id, section_id=section_id, equipment_id=equipment_id,
                               technology=technology, is_active=True))
    db.commit()


def _template(db, id, name, section_id=None, equipment_id=None, maintenance_type=None):
    db.add(ChecksheetTemplate(id=id, template_code=f"T{id}", version=1, equipment_id=equipment_id,
                              section_id=section_id, technology="3_PHASE", template_name=name,
                              maintenance_type=maintenance_type, is_active=True))
    db.commit()


def test_pattern_a_equipment_resolves_to_one_required_requirement(db_session):
    _section(db_session, 1, "M35-Aux")
    _equipment(db_session, 5, "TMB", "TMB")
    _map(db_session, 1, 1, 5)
    _template(db_session, 10, "Checksheet for TMB", equipment_id=5)

    result = resolve_major_requirements_for_shed(db_session, "WAG9HC", "3_PHASE")
    assert len(result.requirements) == 1
    row = result.requirements[0]
    assert (row.source, row.is_required) == ("MAJOR_EQUIPMENT", True)
    assert row.equipment_id == 5 and row.template_id == 10


def test_pattern_c_emits_every_maintenance_type_choice_as_non_required(db_session):
    """Nothing in the data says which maintenance_type an IOH visit needs, so both choices are
    snapshotted non-required for an Admin to promote - guessing would fabricate a requirement."""
    _section(db_session, 1, "M35-TM")
    _equipment(db_session, 9, "TM", "TM")
    _map(db_session, 1, 1, 9)
    _template(db_session, 20, "TM (GC)", equipment_id=9, maintenance_type="GC")
    _template(db_session, 21, "TM (Overhaul)", equipment_id=9, maintenance_type="OVERHAUL")

    result = resolve_major_requirements_for_shed(db_session, "WAG9HC", "3_PHASE")
    assert len(result.requirements) == 2
    assert {r.maintenance_type for r in result.requirements} == {"GC", "OVERHAUL"}
    assert all(r.source == "MAJOR_EQUIPMENT_CHOICE" for r in result.requirements)
    assert all(r.is_required is False for r in result.requirements)


def test_pattern_b_direct_section_template(db_session):
    _section(db_session, 1, "M6-HR")
    _template(db_session, 30, "Checksheet for M6-HR", section_id=1)

    result = resolve_major_requirements_for_shed(db_session, "WAG9HC", "3_PHASE")
    assert len(result.requirements) == 1
    row = result.requirements[0]
    assert (row.source, row.is_required, row.equipment_id) == ("MAJOR_DIRECT", True, None)


def test_unconfigured_sections_are_reported_never_fabricated(db_session):
    _section(db_session, 1, "M6-HR")
    _section(db_session, 2, "MACHINE SHOP")
    _template(db_session, 30, "Checksheet for M6-HR", section_id=1)

    result = resolve_major_requirements_for_shed(db_session, "WAG9HC", "3_PHASE")
    assert [r.section_name for r in result.requirements] == ["M6-HR"]
    assert "MACHINE SHOP" in result.unconfigured_sections


def test_minor_applicability_templates_are_never_returned_as_major_work(db_session):
    """SHIFT's Minor TB/TA performa is an equipment-less section template, structurally identical
    to a Pattern B Major one - it must not surface as Major work."""
    _section(db_session, 1, "SHIFT")
    _template(db_session, 179, "3 Phase Loco Test Before / Test After", section_id=1)
    db_session.add(ChecksheetTemplateApplicability(
        template_id=179, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE", is_required=True, is_active=True,
    ))
    db_session.commit()

    result = resolve_major_requirements_for_shed(db_session, "WAG9HC", "3_PHASE")
    assert result.requirements == []
    assert "SHIFT" in result.unconfigured_sections


def test_technology_mismatch_yields_no_requirements(db_session):
    _section(db_session, 1, "M35-Aux")
    _equipment(db_session, 5, "TMB", "TMB")
    _map(db_session, 1, 1, 5, technology="3_PHASE")
    _template(db_session, 10, "Checksheet for TMB", equipment_id=5)

    result = resolve_major_requirements_for_shed(db_session, "WAG7", "CONVENTIONAL")
    assert result.requirements == []
