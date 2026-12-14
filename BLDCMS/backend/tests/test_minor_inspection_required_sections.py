"""The REQUIRED Minor Inspection section set (app/domain/minor_inspection_sections.py).

Which sections a technology must cover was previously written down nowhere: the database carries
only a boolean saying "all required sections are configured", with no statement of which those are,
so completeness depended on a free-text note and human memory. The set now lives in code, where it
changes only through a reviewed deployment.

INFORMATIONAL FOR NOW - these helpers report; they do not gate. Test After is still gated by the
stored flag alone (minor_inspection_service.inspection_stage_configuration_complete), and a test
below pins that so the behaviour change cannot happen by accident.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.domain.minor_inspection_schedule import MINOR_RUNTIME_VARIANTS
from app.domain.minor_inspection_sections import (
    REQUIRED_MINOR_SECTIONS,
    configured_sections,
    missing_required_sections,
    required_section_status,
)
from app.models.checksheet_header import ChecksheetHeader  # noqa: F401
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive  # noqa: F401
from app.models.minor_inspection import MinorInspectionEquipment, MinorInspectionStageConfiguration
from app.models.notification import Notification  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User  # noqa: F401
from app.models.user_session import UserSession  # noqa: F401
from app.services import minor_inspection_service

# What production carries today (after migrations 029-038).
CONFIGURED_TODAY = ("M1-HR", "M2-HR", "M35-Aux", "M35-CP", "M35-TM", "M4-HR")


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()


def _configure(db, section_name, technology="3_PHASE", *, equipment=1, variants=MINOR_RUNTIME_VARIANTS,
               with_template=True, active=True):
    """Seed one section the way a real Minor Inspection seed does."""
    section = db.query(Section).filter_by(name=section_name).one_or_none()
    if section is None:
        section = Section(name=section_name)
        db.add(section)
        db.flush()
    for n in range(equipment):
        eq = MinorInspectionEquipment(
            section_id=section.id, technology=technology, source_code=f"{section_name[:6]}_{n}".upper().replace("-", "_"),
            source_code_is_printed=False, name=f"{section_name} slot {n}", display_order=n + 1,
            is_active=active)
        db.add(eq)
        db.flush()
        if not with_template:
            continue
        tpl = ChecksheetTemplate(
            template_code=f"MINSP-{section_name}-{technology[:3]}-{n}", version=1, section_id=section.id,
            technology=technology, template_name=f"{section_name} {n}", is_active=True,
            minor_inspection_equipment_id=eq.id)
        db.add(tpl)
        db.flush()
        for variant in variants:
            db.add(ChecksheetTemplateApplicability(
                template_id=tpl.id, schedule_family="MINOR", schedule_variant=variant,
                workflow_stage_type="SCHEDULE_INSPECTION", is_required=True, is_active=True))
    db.commit()
    return section


# ------------------------------------------------------------------- the approved constant ----

def test_the_three_phase_required_set_is_exactly_the_approved_tuple():
    assert REQUIRED_MINOR_SECTIONS["3_PHASE"] == (
        "M1-HR", "M2-HR", "M4-HR", "M6-HR", "M8-HR", "M9-HR", "M35-Aux", "M35-CP", "M35-TM")
    assert len(REQUIRED_MINOR_SECTIONS["3_PHASE"]) == 9


def test_the_conventional_required_set_is_exactly_the_approved_tuple():
    assert REQUIRED_MINOR_SECTIONS["CONVENTIONAL"] == (
        "M1-HR", "M2-HR", "M4-HR", "M6-HR", "M7-HR", "M8-HR", "M9-HR", "M35-Aux", "M35-CP", "M35-TM")
    assert len(REQUIRED_MINOR_SECTIONS["CONVENTIONAL"]) == 10


def test_m7hr_is_conventional_only_until_a_source_proves_otherwise():
    assert "M7-HR" in REQUIRED_MINOR_SECTIONS["CONVENTIONAL"]
    assert "M7-HR" not in REQUIRED_MINOR_SECTIONS["3_PHASE"]


@pytest.mark.parametrize("name", ["SHIFT", "PRE-MONSOON", "MILL-WRIGHT", "MACHINE SHOP", "CMS Lab"])
def test_out_of_scope_sections_are_never_required(name):
    for technology, sections in REQUIRED_MINOR_SECTIONS.items():
        assert name not in sections, (technology, name)


def test_only_the_two_known_technologies_exist():
    assert set(REQUIRED_MINOR_SECTIONS) == {"3_PHASE", "CONVENTIONAL"}


# --------------------------------------------------------------- todays production picture ----

def test_three_phase_reports_six_of_nine_today(db):
    for name in CONFIGURED_TODAY:
        _configure(db, name)

    status = required_section_status(db, "3_PHASE")

    assert status.summary == "6 / 9 configured"
    assert status.missing == ("M6-HR", "M8-HR", "M9-HR")
    assert status.complete is False


def test_conventional_reports_zero_of_ten_today(db):
    for name in CONFIGURED_TODAY:
        _configure(db, name)                      # 3_PHASE only, as production has it

    status = required_section_status(db, "CONVENTIONAL")

    assert status.summary == "0 / 10 configured"
    assert status.missing == REQUIRED_MINOR_SECTIONS["CONVENTIONAL"]
    assert status.complete is False


def test_missing_sections_helper_agrees_with_the_status(db):
    for name in CONFIGURED_TODAY:
        _configure(db, name)

    assert missing_required_sections(db, "3_PHASE") == ("M6-HR", "M8-HR", "M9-HR")
    assert missing_required_sections(db, "CONVENTIONAL") == REQUIRED_MINOR_SECTIONS["CONVENTIONAL"]


def test_completing_the_last_three_sections_completes_the_technology(db):
    for name in CONFIGURED_TODAY:
        _configure(db, name)
    for name in ("M6-HR", "M8-HR", "M9-HR"):
        _configure(db, name)

    status = required_section_status(db, "3_PHASE")

    assert status.missing == () and status.complete is True
    assert status.summary == "9 / 9 configured"


# ----------------------------------------------------------------- what "configured" means ----

@pytest.mark.parametrize("variants", [
    ("IA", "IB", "IC"),                       # the pre-IA0/IC0 set
    ("IA", "IA0", "IB", "IC"),                # one missing
    ("IC",),
])
def test_partial_variant_coverage_does_not_count_as_configured(db, variants):
    _configure(db, "M1-HR", variants=variants)

    assert configured_sections(db, "3_PHASE") == ()
    assert "M1-HR" in missing_required_sections(db, "3_PHASE")


def test_equipment_without_a_template_does_not_count(db):
    _configure(db, "M1-HR", with_template=False)

    assert configured_sections(db, "3_PHASE") == ()


def test_a_section_needs_every_one_of_its_equipment_covered(db):
    """A half-seeded section would silently drop requirements for the uncovered equipment."""
    section = _configure(db, "M2-HR", equipment=2)
    orphan = MinorInspectionEquipment(
        section_id=section.id, technology="3_PHASE", source_code="EXTRA", source_code_is_printed=False,
        name="extra slot", display_order=9, is_active=True)
    db.add(orphan)
    db.commit()

    assert configured_sections(db, "3_PHASE") == ()


def test_inactive_equipment_is_ignored(db):
    _configure(db, "M1-HR", active=False)

    assert configured_sections(db, "3_PHASE") == ()


def test_the_other_technology_does_not_borrow_configuration(db):
    _configure(db, "M1-HR", technology="3_PHASE")

    assert configured_sections(db, "3_PHASE") == ("M1-HR",)
    assert configured_sections(db, "CONVENTIONAL") == ()


def test_a_configured_section_outside_the_required_set_is_never_counted(db):
    _configure(db, "SHIFT")
    _configure(db, "PRE-MONSOON")

    status = required_section_status(db, "3_PHASE")

    assert "SHIFT" not in status.configured and "PRE-MONSOON" not in status.configured
    assert status.summary == "0 / 9 configured"


@pytest.mark.parametrize("technology", [None, "", "DIESEL", "3 PHASE", "conventional"])
def test_an_unknown_technology_fails_closed(db, technology):
    _configure(db, "M1-HR")

    assert configured_sections(db, technology) == ()
    assert missing_required_sections(db, technology) == ()
    status = required_section_status(db, technology)
    assert status.required == () and status.complete is False


# --------------------------------------------------------- live gating is NOT changed yet -----

def test_the_stage_gate_still_reads_the_stored_flag_alone(db):
    """Fail-closed 'stored flag AND computed completeness' is a separate, approved-later change."""
    for name in REQUIRED_MINOR_SECTIONS["3_PHASE"]:
        _configure(db, name)
    db.add(MinorInspectionStageConfiguration(
        technology="3_PHASE", all_required_sections_configured=False, note="still pending"))
    db.commit()

    # Computed completeness now says complete...
    assert required_section_status(db, "3_PHASE").complete is True
    # ...but the live gate still answers from the stored flag, unchanged.
    assert minor_inspection_service.inspection_stage_configuration_complete(db, "3_PHASE") is False
