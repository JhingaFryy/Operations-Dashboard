"""Tests for Major (IOH/TOH) checksheet-work support - BL-DCMS Integration P2.

Follows tests/test_checksheet_work.py's established pattern (in-memory SQLite via
Base.metadata.create_all, service functions called directly, Operations Dashboard's own HTTP call
monkeypatched at app.services.operations_dashboard_client.fetch_active_shed_visits) and reuses its
fixture helpers rather than duplicating them.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.domain.schedule_matrix import SCHEDULE_MATRIX, is_valid_schedule_pair
from app.models.checksheet_header import ChecksheetHeader  # noqa: F401
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.services import operations_dashboard_client as client_module
from app.services.checksheet_work_service import get_checksheet_work

SHED_VISIT_ID = 901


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


def _sample_visit(**overrides):
    visit = {
        "shed_visit_id": SHED_VISIT_ID,
        "loco_number": "39126",
        "schedule_family": "MAJOR",
        "schedule_variant": "TOH",
        "status": "IN_SHED",
        "arrival_at": "2026-09-04T10:00:00+00:00",
    }
    visit.update(overrides)
    return visit


def _patch_active_visits(monkeypatch, visits):
    monkeypatch.setattr(
        client_module, "fetch_active_shed_visits", lambda schedule_family=None: visits
    )


def _make_section(db, name):
    section = Section(name=name)
    db.add(section)
    db.commit()
    db.refresh(section)
    return section


def _make_user(db, section_id, employee_id="TEC1"):
    user = User(
        employee_id=employee_id,
        name="Test User",
        mobile=f"9{employee_id[-9:].zfill(9)}",
        email=f"{employee_id.lower()}@example.com",
        password_hash="x",
        role="Technician",
        is_active=True,
        section_id=section_id,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _make_locomotive(db, loco_number="39126", technology="3_PHASE"):
    loco = Locomotive(loco_number=loco_number, loco_model="WAG9HC", technology=technology, is_active=True)
    db.add(loco)
    db.commit()
    db.refresh(loco)
    return loco


def _make_equipment(db, code):
    equipment = Equipment(equipment_code=code, equipment_name=code, is_active=True)
    db.add(equipment)
    db.commit()
    db.refresh(equipment)
    return equipment


def _map_equipment(db, section_id, equipment_id, technology="3-Phase"):
    row = SectionEquipmentMap(section_id=section_id, equipment_id=equipment_id, technology=technology, is_active=True)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _make_template(db, section_id=None, equipment_id=None, technology="3_PHASE", code="TPL", maintenance_type=None):
    template = ChecksheetTemplate(
        template_code=code,
        version=1,
        equipment_id=equipment_id,
        section_id=section_id,
        technology=technology,
        maintenance_type=maintenance_type,
        template_name=f"{code} template",
        is_active=True,
    )
    db.add(template)
    db.commit()
    db.refresh(template)
    return template


def _make_applicability(db, template_id, workflow_stage_type="TEST_BEFORE", schedule_variant="IA"):
    row = ChecksheetTemplateApplicability(
        template_id=template_id,
        schedule_family="MINOR",
        schedule_variant=schedule_variant,
        workflow_stage_type=workflow_stage_type,
        is_required=True,
        is_active=True,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


# ------------------------------------------------------------------------------- family matrix --


def test_valid_minor_pairs_accepted():
    for variant in ("IA", "IB", "IC"):
        assert is_valid_schedule_pair("MINOR", variant) is True


def test_valid_major_pairs_accepted():
    for variant in ("IOH", "TOH"):
        assert is_valid_schedule_pair("MAJOR", variant) is True


@pytest.mark.parametrize(
    "family,variant",
    [
        ("MINOR", "IOH"),
        ("MINOR", "TOH"),
        ("MAJOR", "IA"),
        ("MAJOR", "IB"),
        ("MAJOR", "IC"),
        ("MAJOR", None),
        (None, "IOH"),
        ("BOGUS", "IOH"),
        ("MINOR", "BOGUS"),
    ],
)
def test_cross_family_and_invalid_pairs_rejected(family, variant):
    assert is_valid_schedule_pair(family, variant) is False


def test_matrix_does_not_widen_a_single_flat_variant_tuple():
    # Guards against the exact anti-pattern the brief calls out: a widened global tuple would
    # make every variant valid for every family.
    assert set(SCHEDULE_MATRIX["MINOR"]) == {"IA", "IA0", "IB", "IC", "IC0"}
    assert set(SCHEDULE_MATRIX["MAJOR"]) == {"IOH", "TOH"}


# ------------------------------------------------------------------------------------ Pattern A --


def test_pattern_a_returns_own_section_equipment_with_valid_templates_only(monkeypatch, db_session):
    own_section = _make_section(db_session, "M2-HR")
    other_section = _make_section(db_session, "M1-HR")
    user = _make_user(db_session, own_section.id)
    _make_locomotive(db_session)
    _patch_active_visits(monkeypatch, [_sample_visit()])

    equip_ok = _make_equipment(db_session, "EQ-OK")
    _map_equipment(db_session, own_section.id, equip_ok.id, technology="3-Phase")
    tpl_ok = _make_template(db_session, equipment_id=equip_ok.id, technology="3_PHASE", code="OK")

    # Own-section equipment with NO active template for this technology - must not be returned as
    # if it were actionable.
    equip_no_template = _make_equipment(db_session, "EQ-NOTPL")
    _map_equipment(db_session, own_section.id, equip_no_template.id, technology="3-Phase")

    # Other section's equipment - must never leak in.
    equip_other = _make_equipment(db_session, "EQ-OTHER")
    _map_equipment(db_session, other_section.id, equip_other.id, technology="3-Phase")
    _make_template(db_session, equipment_id=equip_other.id, technology="3_PHASE", code="OTHER")

    # Same section, but Conventional-only equipment - must be excluded by technology filtering
    # for a 3-Phase locomotive.
    equip_conv = _make_equipment(db_session, "EQ-CONV")
    _map_equipment(db_session, own_section.id, equip_conv.id, technology="Conventional")
    _make_template(db_session, equipment_id=equip_conv.id, technology="CONVENTIONAL", code="CONV")

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.configured is True
    assert result.major_status == "OK"
    assert [item.equipment_id for item in result.major_equipment_items] == [equip_ok.id]
    assert result.major_equipment_items[0].template_id == tpl_ok.id
    assert result.major_choice_items == []
    assert result.major_direct_item is None


def test_pattern_a_existing_checksheet_id_always_null(monkeypatch, db_session):
    """Item 8's blocker: Major work items never correlate to a historical checksheet row, even
    when one exists for this locomotive/equipment/work_type combination."""
    own_section = _make_section(db_session, "M2-HR")
    user = _make_user(db_session, own_section.id)
    loco = _make_locomotive(db_session)
    _patch_active_visits(monkeypatch, [_sample_visit()])

    equip = _make_equipment(db_session, "EQ-HIST")
    _map_equipment(db_session, own_section.id, equip.id, technology="3-Phase")
    tpl = _make_template(db_session, equipment_id=equip.id, technology="3_PHASE", code="HIST")

    # A historical (legacy, non-visit-linked) Major checksheet for this exact
    # loco/section/equipment/template, from some earlier, unrelated shed visit.
    header = ChecksheetHeader(
        locomotive_id=loco.id,
        section_id=own_section.id,
        equipment_id=equip.id,
        template_id=tpl.id,
        technician_mobile="9000000000",
        work_type="TOH",
        status="APPROVED",
    )
    db_session.add(header)
    db_session.commit()

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.major_equipment_items[0].existing_checksheet_id is None
    assert result.major_equipment_items[0].existing_status is None


# ------------------------------------------------------------------------------------ Pattern B --


def test_pattern_b_m6_hr_direct_template_no_equipment(monkeypatch, db_session):
    m6 = _make_section(db_session, "M6-HR")
    user = _make_user(db_session, m6.id)
    _make_locomotive(db_session, technology="3_PHASE")
    _patch_active_visits(monkeypatch, [_sample_visit()])

    tpl_3ph = _make_template(db_session, section_id=m6.id, equipment_id=None, technology="3_PHASE", code="M6-3PH")
    _make_template(db_session, section_id=m6.id, equipment_id=None, technology="CONVENTIONAL", code="M6-CONV")

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.configured is True
    assert result.major_status == "OK"
    assert result.major_direct_item is not None
    assert result.major_direct_item.template_id == tpl_3ph.id
    assert result.major_equipment_items == []
    assert result.major_choice_items == []


def test_pattern_b_ambiguous_configuration_is_a_controlled_state(monkeypatch, db_session):
    m6 = _make_section(db_session, "M6-HR")
    user = _make_user(db_session, m6.id)
    _make_locomotive(db_session, technology="3_PHASE")
    _patch_active_visits(monkeypatch, [_sample_visit()])

    # Two active, technology-matching equipment-less templates for the same section/technology -
    # a data problem. Must not silently pick the first.
    _make_template(db_session, section_id=m6.id, equipment_id=None, technology="3_PHASE", code="M6-3PH-A")
    _make_template(db_session, section_id=m6.id, equipment_id=None, technology="3_PHASE", code="M6-3PH-B")

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.major_status == "AMBIGUOUS_CONFIGURATION"
    assert result.major_direct_item is None
    assert result.message is not None


def test_pattern_b_shift_tb_ta_template_never_leaks_as_major_direct_item(monkeypatch, db_session):
    """SHIFT's equipment-less TEST_BEFORE/TEST_AFTER performa template is structurally identical
    in shape to M6-HR's Major template (section-owned, equipment_id NULL) - it must be excluded
    from Major resolution because it belongs to the Minor applicability model instead (it has
    checksheet_template_applicability rows)."""
    shift = _make_section(db_session, "SHIFT")
    user = _make_user(db_session, shift.id)
    _make_locomotive(db_session, technology="3_PHASE")
    _patch_active_visits(monkeypatch, [_sample_visit()])

    tb_template = _make_template(db_session, section_id=shift.id, equipment_id=None, technology="3_PHASE", code="TBTA")
    _make_applicability(db_session, tb_template.id, "TEST_BEFORE", "IA")

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.configured is False
    assert result.major_status == "NO_CAPABILITY"
    assert result.major_direct_item is None


# ------------------------------------------------------------------------------------ Pattern C --


def test_pattern_c_traction_motor_choices_both_preserved_and_distinct(monkeypatch, db_session):
    tm_section = _make_section(db_session, "M35-TM")
    user = _make_user(db_session, tm_section.id)
    _make_locomotive(db_session, technology="3_PHASE")
    _patch_active_visits(monkeypatch, [_sample_visit()])

    tm_equipment = _make_equipment(db_session, "TM-3PH")
    _map_equipment(db_session, tm_section.id, tm_equipment.id, technology="3-Phase")

    gc_tpl = _make_template(
        db_session, equipment_id=tm_equipment.id, technology="3_PHASE", code="TM-GC", maintenance_type="GC"
    )
    overhaul_tpl = _make_template(
        db_session, equipment_id=tm_equipment.id, technology="3_PHASE", code="TM-OH", maintenance_type="OVERHAUL"
    )

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.major_status == "OK"
    assert result.major_equipment_items == []
    assert len(result.major_choice_items) == 1
    choice_item = result.major_choice_items[0]
    assert choice_item.equipment_id == tm_equipment.id
    returned = {(c.template_id, c.maintenance_type) for c in choice_item.choices}
    assert returned == {(gc_tpl.id, "GC"), (overhaul_tpl.id, "OVERHAUL")}


def test_pattern_c_logic_is_not_hardcoded_to_a_specific_equipment_id(monkeypatch, db_session):
    """Same multi-template-per-equipment shape, but on a totally different, arbitrarily-numbered
    equipment/section - proves the >1-template-means-choices rule isn't keyed off equipment id 26
    (or any other specific id) anywhere in the resolver."""
    section = _make_section(db_session, "M9-HR")
    user = _make_user(db_session, section.id)
    _make_locomotive(db_session, technology="3_PHASE")
    _patch_active_visits(monkeypatch, [_sample_visit()])

    equipment = _make_equipment(db_session, "ARBITRARY-EQ")
    _map_equipment(db_session, section.id, equipment.id, technology="3-Phase")
    tpl_a = _make_template(db_session, equipment_id=equipment.id, technology="3_PHASE", code="ARB-A", maintenance_type="TYPE_A")
    tpl_b = _make_template(db_session, equipment_id=equipment.id, technology="3_PHASE", code="ARB-B", maintenance_type="TYPE_B")

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert len(result.major_choice_items) == 1
    returned_ids = {c.template_id for c in result.major_choice_items[0].choices}
    assert returned_ids == {tpl_a.id, tpl_b.id}


# -------------------------------------------------------------------------------- no-capability --


def test_no_capability_section_returns_honest_state(monkeypatch, db_session):
    section = _make_section(db_session, "PRE-MONSOON")
    user = _make_user(db_session, section.id)
    _make_locomotive(db_session)
    _patch_active_visits(monkeypatch, [_sample_visit()])

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.configured is False
    assert result.major_status == "NO_CAPABILITY"
    assert result.message is not None
    assert result.major_equipment_items == []
    assert result.major_choice_items == []
    assert result.major_direct_item is None


def test_not_configured_for_technology_is_distinct_from_no_capability(monkeypatch, db_session):
    """The section DOES have a Major equipment model, but none of it matches THIS locomotive's
    technology - a different, narrower honest state than NO_CAPABILITY."""
    section = _make_section(db_session, "M4-HR")
    user = _make_user(db_session, section.id)
    _make_locomotive(db_session, technology="3_PHASE")
    _patch_active_visits(monkeypatch, [_sample_visit()])

    conv_equipment = _make_equipment(db_session, "CONV-ONLY")
    _map_equipment(db_session, section.id, conv_equipment.id, technology="Conventional")
    _make_template(db_session, equipment_id=conv_equipment.id, technology="CONVENTIONAL", code="CONV-ONLY")

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.configured is True
    assert result.major_status == "NOT_CONFIGURED"
    assert result.major_equipment_items == []


# ------------------------------------------------------------------------------------- IOH/TOH --


def test_ioh_and_toh_resolve_identical_templates(monkeypatch, db_session):
    section = _make_section(db_session, "M2-HR")
    user_ioh = _make_user(db_session, section.id, employee_id="TECI")
    user_toh = _make_user(db_session, section.id, employee_id="TECT")
    _make_locomotive(db_session)

    equip = _make_equipment(db_session, "EQ-DUAL")
    _map_equipment(db_session, section.id, equip.id, technology="3-Phase")
    tpl = _make_template(db_session, equipment_id=equip.id, technology="3_PHASE", code="DUAL")

    _patch_active_visits(monkeypatch, [_sample_visit(schedule_variant="IOH")])
    result_ioh = get_checksheet_work(db_session, SHED_VISIT_ID, user_ioh)

    _patch_active_visits(monkeypatch, [_sample_visit(schedule_variant="TOH")])
    result_toh = get_checksheet_work(db_session, SHED_VISIT_ID, user_toh)

    assert result_ioh.major_equipment_items[0].template_id == tpl.id
    assert result_toh.major_equipment_items[0].template_id == tpl.id
    assert result_ioh.schedule_variant == "IOH"
    assert result_toh.schedule_variant == "TOH"


# --------------------------------------------------------------------------------- authorization --


def test_technician_cannot_reach_another_sections_major_work(monkeypatch, db_session):
    own_section = _make_section(db_session, "M2-HR")
    other_section = _make_section(db_session, "M1-HR")
    user = _make_user(db_session, own_section.id)
    _make_locomotive(db_session)
    _patch_active_visits(monkeypatch, [_sample_visit()])

    other_equip = _make_equipment(db_session, "OTHER-ONLY")
    _map_equipment(db_session, other_section.id, other_equip.id, technology="3-Phase")
    _make_template(db_session, equipment_id=other_equip.id, technology="3_PHASE", code="OTHER-ONLY")

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    # The technician's own section (M2-HR) has no Major model at all here - confirms the response
    # reflects ONLY the caller's own section, never the other section's equipment/templates
    # (section_id is server-derived from current_user, never a route/query argument at all).
    assert result.section_id == own_section.id
    assert result.major_equipment_items == []
    assert all(item.equipment_id != other_equip.id for item in result.major_equipment_items)


# ---------------------------------------------------------------------------------- regression --


def test_minor_response_has_null_major_fields(monkeypatch, db_session):
    shift = _make_section(db_session, "SHIFT")
    user = _make_user(db_session, shift.id)
    _make_locomotive(db_session)
    _patch_active_visits(
        monkeypatch,
        [{
            "shed_visit_id": SHED_VISIT_ID,
            "loco_number": "39126",
            "schedule_family": "MINOR",
            "schedule_variant": "IA",
            "status": "IN_SHED",
            "arrival_at": "2026-09-04T10:00:00+00:00",
        }],
    )

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.major_status is None
    assert result.major_equipment_items == []
    assert result.major_choice_items == []
    assert result.major_direct_item is None
