"""Combined Test Before / Test After PDF report + shared-template applicability resolution.

Same in-memory SQLite fixture pattern as tests/test_checksheet_visit_integration.py - a fresh
sqlite:///:memory: engine per test, service functions called directly. No production database is
touched, and no checksheet_template_applicability row from this file is ever written against the
real database - these are throwaway test fixtures only.
"""

from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue
from app.models.digital_signature import DigitalSignature  # noqa: F401 - registers backref
from app.models.equipment import Equipment  # noqa: F401 - registers table
from app.models.locomotive import Locomotive
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.services.checksheet_template_applicability_service import resolve_applicable_templates
from app.services.pdf_service import PdfService
from app.services.tb_ta_report_service import get_tb_ta_pair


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


def _make_locomotive(db, id=1, loco_number="39126", technology="3_PHASE"):
    loco = Locomotive(id=id, loco_number=loco_number, loco_model="WAG9HC", technology=technology, is_active=True)
    db.add(loco)
    db.commit()
    return loco


def _make_section(db, id=18, name="SHIFT"):
    section = Section(id=id, name=name)
    db.add(section)
    db.commit()
    return section


def _make_shared_template(db, id=1, technology="3_PHASE", section_id=18):
    template = ChecksheetTemplate(
        id=id,
        template_code="3PH-TBTA",
        version=1,
        equipment_id=None,
        section_id=section_id,
        technology=technology,
        template_name="3 Phase TB/TA",
        is_active=True,
    )
    db.add(template)
    db.commit()
    return template


def _make_group(db, id, template_id, label, display_order):
    group = TemplateField(
        id=id,
        template_id=template_id,
        field_key=f"group_{id}",
        field_label=label,
        field_type="group",
        display_order=display_order,
        required=False,
        is_active=True,
    )
    db.add(group)
    db.commit()
    return group


def _make_leaf(db, id, template_id, field_key, label, display_order, parent_field_id=None, unit=None, standard_value=None):
    field = TemplateField(
        id=id,
        template_id=template_id,
        field_key=field_key,
        field_label=label,
        field_type="text",
        display_order=display_order,
        required=True,
        is_active=True,
        parent_field_id=parent_field_id,
        unit=unit,
        standard_value=standard_value,
    )
    db.add(field)
    db.commit()
    return field


def _make_header(db, id, template_id, locomotive_id, shed_visit_id, workflow_stage_type, technician_mobile="9000000001"):
    header = ChecksheetHeader(
        id=id,
        locomotive_id=locomotive_id,
        section_id=18,
        template_id=template_id,
        technician_mobile=technician_mobile,
        work_type="MINOR",
        status="SUBMITTED",
        submitted_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        shed_visit_id=shed_visit_id,
        schedule_family="MINOR",
        schedule_variant="IA",
        workflow_stage_type=workflow_stage_type,
    )
    db.add(header)
    db.commit()
    return header


def _add_value(db, checksheet_id, field_id, value):
    v = ChecksheetValue(checksheet_id=checksheet_id, field_id=field_id, field_value=value)
    db.add(v)
    db.commit()
    return v


# ---------------------------------------------------------------- shared-template resolution --


def test_same_template_resolves_for_both_test_before_and_test_after(db_session):
    _make_shared_template(db_session, id=1)
    db_session.add_all([
        ChecksheetTemplateApplicability(
            template_id=1, schedule_family="MINOR", schedule_variant="IA",
            workflow_stage_type="TEST_BEFORE", is_required=True, is_active=True,
        ),
        ChecksheetTemplateApplicability(
            template_id=1, schedule_family="MINOR", schedule_variant="IA",
            workflow_stage_type="TEST_AFTER", is_required=True, is_active=True,
        ),
    ])
    db_session.commit()

    tb_rows = resolve_applicable_templates(db_session, "3_PHASE", "MINOR", "IA", "TEST_BEFORE")
    ta_rows = resolve_applicable_templates(db_session, "3_PHASE", "MINOR", "IA", "TEST_AFTER")

    assert len(tb_rows) == 1 and len(ta_rows) == 1
    assert tb_rows[0].template_id == ta_rows[0].template_id == 1


def test_no_cross_technology_leakage(db_session):
    _make_shared_template(db_session, id=1, technology="3_PHASE")
    db_session.add(
        ChecksheetTemplateApplicability(
            template_id=1, schedule_family="MINOR", schedule_variant="IA",
            workflow_stage_type="TEST_BEFORE", is_required=True, is_active=True,
        )
    )
    db_session.commit()

    conventional_rows = resolve_applicable_templates(db_session, "CONVENTIONAL", "MINOR", "IA", "TEST_BEFORE")
    assert conventional_rows == []

    three_phase_rows = resolve_applicable_templates(db_session, "3_PHASE", "MINOR", "IA", "TEST_BEFORE")
    assert len(three_phase_rows) == 1


# --------------------------------------------------------------------------- pairing / lookup --


def test_tb_ta_from_same_visit_pair_correctly(db_session):
    _make_locomotive(db_session, id=1)
    _make_section(db_session)
    _make_shared_template(db_session, id=1)
    _make_leaf(db_session, id=10, template_id=1, field_key="bc_pressure", label="BC Pressure", display_order=1)
    _make_header(db_session, id=1, template_id=1, locomotive_id=1, shed_visit_id=501, workflow_stage_type="TEST_BEFORE")
    _make_header(db_session, id=2, template_id=1, locomotive_id=1, shed_visit_id=501, workflow_stage_type="TEST_AFTER")
    _add_value(db_session, checksheet_id=1, field_id=10, value="3.2")
    _add_value(db_session, checksheet_id=2, field_id=10, value="3.3")

    tb, ta = get_tb_ta_pair(db_session, 501)
    assert tb.id == 1
    assert ta is not None and ta.id == 2


def test_tb_from_different_visit_cannot_be_paired(db_session):
    _make_locomotive(db_session, id=1)
    _make_section(db_session)
    _make_shared_template(db_session, id=1)
    _make_leaf(db_session, id=10, template_id=1, field_key="bc_pressure", label="BC Pressure", display_order=1)
    _make_header(db_session, id=1, template_id=1, locomotive_id=1, shed_visit_id=501, workflow_stage_type="TEST_BEFORE")
    # TEST_AFTER exists only for a DIFFERENT visit.
    _make_header(db_session, id=2, template_id=1, locomotive_id=1, shed_visit_id=502, workflow_stage_type="TEST_AFTER")

    tb, ta = get_tb_ta_pair(db_session, 501)
    assert tb.id == 1
    assert ta is None  # never picks up visit 502's Test After


def test_missing_tb_raises_404(db_session):
    with pytest.raises(HTTPException) as exc:
        get_tb_ta_pair(db_session, 999)
    assert exc.value.status_code == 404


def test_locomotive_mismatch_between_tb_and_ta_is_refused(db_session):
    _make_locomotive(db_session, id=1, loco_number="39126")
    _make_locomotive(db_session, id=2, loco_number="39127")
    _make_section(db_session)
    _make_shared_template(db_session, id=1)
    # Same shed_visit_id but different locomotives - a data anomaly this must refuse, not render.
    _make_header(db_session, id=1, template_id=1, locomotive_id=1, shed_visit_id=501, workflow_stage_type="TEST_BEFORE")
    _make_header(db_session, id=2, template_id=1, locomotive_id=2, shed_visit_id=501, workflow_stage_type="TEST_AFTER")

    with pytest.raises(HTTPException) as exc:
        get_tb_ta_pair(db_session, 501)
    assert exc.value.status_code == 409


# --------------------------------------------------------------------------------- combined PDF --


def _build_two_group_template(db):
    _make_shared_template(db, id=1)
    g1 = _make_group(db, id=100, template_id=1, label="BLOCK_1", display_order=1)
    g2 = _make_group(db, id=200, template_id=1, label="BLOCK_2", display_order=2)
    _make_leaf(db, id=10, template_id=1, field_key="field_a", label="Field A", display_order=1, parent_field_id=100, unit="Bar", standard_value="3.0-3.5")
    _make_leaf(db, id=11, template_id=1, field_key="field_b", label="Field B", display_order=2, parent_field_id=100)
    _make_leaf(db, id=12, template_id=1, field_key="field_c", label="Field C", display_order=1, parent_field_id=200)
    return g1, g2


def test_combined_pdf_values_pair_by_field_key_not_position(db_session):
    _make_locomotive(db_session, id=1)
    _make_section(db_session)
    _build_two_group_template(db_session)
    _make_header(db_session, id=1, template_id=1, locomotive_id=1, shed_visit_id=501, workflow_stage_type="TEST_BEFORE")
    _make_header(db_session, id=2, template_id=1, locomotive_id=1, shed_visit_id=501, workflow_stage_type="TEST_AFTER")

    # TB values inserted field_a then field_b; TA values inserted in the OPPOSITE order
    # (field_b then field_a) - if the report ever paired by row position instead of field_key,
    # this would cross-wire the two values.
    _add_value(db_session, checksheet_id=1, field_id=10, value="TB-A")
    _add_value(db_session, checksheet_id=1, field_id=11, value="TB-B")
    _add_value(db_session, checksheet_id=2, field_id=11, value="TA-B")
    _add_value(db_session, checksheet_id=2, field_id=10, value="TA-A")

    tb, ta = get_tb_ta_pair(db_session, 501)
    service = PdfService(output_dir="/tmp")
    _, _, sections, _, _ = service._build_tb_ta_document(tb, ta)

    block_1_rows = sections[0]["rows"]
    row_a = next(r for r in block_1_rows if r[1] == "BLOCK_1 > Field A")
    row_b = next(r for r in block_1_rows if r[1] == "BLOCK_1 > Field B")
    assert row_a[3] == "TB-A" and row_a[4] == "TA-A"
    assert row_b[3] == "TB-B" and row_b[4] == "TA-B"


def test_combined_pdf_missing_ta_value_renders_blank_not_copied_from_tb(db_session):
    """The single most important correctness property: an absent Test After value must NEVER
    inherit the Test Before value for the same field."""
    _make_locomotive(db_session, id=1)
    _make_section(db_session)
    _build_two_group_template(db_session)
    _make_header(db_session, id=1, template_id=1, locomotive_id=1, shed_visit_id=501, workflow_stage_type="TEST_BEFORE")
    _make_header(db_session, id=2, template_id=1, locomotive_id=1, shed_visit_id=501, workflow_stage_type="TEST_AFTER")

    _add_value(db_session, checksheet_id=1, field_id=10, value="TB-A")
    # No ChecksheetValue row at all for field_id=10 on the TEST_AFTER checksheet.

    tb, ta = get_tb_ta_pair(db_session, 501)
    service = PdfService(output_dir="/tmp")
    _, _, sections, _, _ = service._build_tb_ta_document(tb, ta)

    row_a = next(r for r in sections[0]["rows"] if r[1] == "BLOCK_1 > Field A")
    assert row_a[3] == "TB-A"
    assert row_a[4] is None
    assert row_a[4] != row_a[3]


def test_combined_pdf_ta_entirely_absent_still_renders_blank_column(db_session):
    _make_locomotive(db_session, id=1)
    _make_section(db_session)
    _build_two_group_template(db_session)
    _make_header(db_session, id=1, template_id=1, locomotive_id=1, shed_visit_id=501, workflow_stage_type="TEST_BEFORE")
    _add_value(db_session, checksheet_id=1, field_id=10, value="TB-A")

    tb, ta = get_tb_ta_pair(db_session, 501)
    assert ta is None

    service = PdfService(output_dir="/tmp")
    display_title, metadata, sections, banner, extra_story = service._build_tb_ta_document(tb, ta)

    row_a = next(r for r in sections[0]["rows"] if r[1] == "BLOCK_1 > Field A")
    assert row_a[3] == "TB-A"
    assert row_a[4] is None

    # Only the Test Before signature block is composed when Test After doesn't exist.
    story_text = "".join(getattr(el, "text", "") for el in extra_story)
    assert "Test Before Approval" in story_text
    assert "Combined Test Before / Test After Sign-off" not in story_text

    # Still produces a real, valid PDF.
    pdf_bytes = service.generate_tb_ta_pdf_bytes(tb, ta)
    assert pdf_bytes[:4] == b"%PDF"


def test_combined_pdf_ordering_and_group_structure_preserved(db_session):
    _make_locomotive(db_session, id=1)
    _make_section(db_session)
    _build_two_group_template(db_session)
    _make_header(db_session, id=1, template_id=1, locomotive_id=1, shed_visit_id=501, workflow_stage_type="TEST_BEFORE")
    _make_header(db_session, id=2, template_id=1, locomotive_id=1, shed_visit_id=501, workflow_stage_type="TEST_AFTER")

    service = PdfService(output_dir="/tmp")
    tb, ta = get_tb_ta_pair(db_session, 501)
    _, _, sections, _, _ = service._build_tb_ta_document(tb, ta)

    # Two sections, one per source block, in the template's own display_order.
    assert [s["title"] for s in sections] == ["BLOCK_1", "BLOCK_2"]
    assert [r[1] for r in sections[0]["rows"]] == ["BLOCK_1 > Field A", "BLOCK_1 > Field B"]
    assert [r[1] for r in sections[1]["rows"]] == ["BLOCK_2 > Field C"]
    # Unit + standard preserved verbatim on the field that has them.
    assert sections[0]["rows"][0][2] == "3.0-3.5 (Bar)"


def test_combined_pdf_has_tb_approval_and_one_combined_signoff(db_session):
    _make_locomotive(db_session, id=1)
    _make_section(db_session)
    _build_two_group_template(db_session)
    _make_header(db_session, id=1, template_id=1, locomotive_id=1, shed_visit_id=501, workflow_stage_type="TEST_BEFORE")
    _make_header(db_session, id=2, template_id=1, locomotive_id=1, shed_visit_id=501, workflow_stage_type="TEST_AFTER")

    tb, ta = get_tb_ta_pair(db_session, 501)
    service = PdfService(output_dir="/tmp")
    _, _, _, _, extra_story = service._build_tb_ta_document(tb, ta)
    story_text = "".join(getattr(el, "text", "") for el in extra_story)
    assert "Test Before Approval" in story_text
    assert "Combined Test Before / Test After Sign-off" in story_text

    pdf_bytes = service.generate_tb_ta_pdf_bytes(tb, ta)
    assert pdf_bytes[:4] == b"%PDF"


# ---------------------------------------------------------------- 3-level sub-group rendering --
# Mirrors the real BLOCK_4 SN 20 structure introduced by scripts/data/3phase_tb_ta_template_model.csv
# ("Brake test loco (OK/Not OK)" parent with 4 dash-separated source sub-checks split into 4
# children) - one of 5 source sub-groups now nested two levels below a top block. Confirms the
# existing "walk to top-most ancestor" grouping (pdf_service._top_group) renders the top block's
# heading exactly once while each child still gets its own row with independent TB/TA columns,
# and that the sub-group's own label appears via breadcrumb_label() rather than being dropped.
def _build_nested_subgroup_template(db):
    _make_shared_template(db, id=1)
    top = _make_group(db, id=100, template_id=1, label="Contactors, Motors, Cooling & Brake Tests", display_order=1)
    sub = _make_group(db, id=101, template_id=1, label="Brake test loco (OK/Not OK)", display_order=2)
    sub.parent_field_id = top.id
    db.add(sub)
    db.commit()

    children = [
        (10, "block_4_sn20a", "Are the bogies isolating cock in normal position", "OK/Not OK", None),
        (11, "block_4_sn20b", "Are the brake applied normally with independent air brake handle", "OK/Not OK", None),
        (12, "block_4_sn20c", "Is the Asst. Driver's emergency brake working", "OK/Not OK", None),
        (
            13,
            "block_4_sn20d",
            "As per Technical inst. No. WAG9/05/36 Dt-10/05/05 Loco should not move on 150 KN, "
            "but for 100KN for WAP5",
            "OK/Not OK; 150 KN (WAG9/WAP7) / 100 KN (WAP5)",
            "KN",
        ),
    ]
    for i, (field_id, key, label, standard, unit) in enumerate(children, start=1):
        _make_leaf(
            db, id=field_id, template_id=1, field_key=key, label=label, display_order=i,
            parent_field_id=sub.id, unit=unit, standard_value=standard,
        )
    return top, sub


def test_combined_pdf_nested_subgroup_heading_renders_once_with_independent_child_rows(db_session):
    _make_locomotive(db_session, id=1)
    _make_section(db_session)
    _build_nested_subgroup_template(db_session)
    _make_header(db_session, id=1, template_id=1, locomotive_id=1, shed_visit_id=501, workflow_stage_type="TEST_BEFORE")
    _make_header(db_session, id=2, template_id=1, locomotive_id=1, shed_visit_id=501, workflow_stage_type="TEST_AFTER")

    _add_value(db_session, checksheet_id=1, field_id=10, value="OK")
    _add_value(db_session, checksheet_id=1, field_id=13, value="Not moved at 150 KN")
    _add_value(db_session, checksheet_id=2, field_id=10, value="OK")
    _add_value(db_session, checksheet_id=2, field_id=13, value="Not moved at 100 KN")

    tb, ta = get_tb_ta_pair(db_session, 501)
    service = PdfService(output_dir="/tmp")
    _, _, sections, _, _ = service._build_tb_ta_document(tb, ta)

    # The top block heading renders exactly once - one section, not one per sub-group/child.
    assert len(sections) == 1
    assert sections[0]["title"] == "Contactors, Motors, Cooling & Brake Tests"

    rows = sections[0]["rows"]
    assert len(rows) == 4  # each of the 4 dash-separated source sub-checks is its own row

    labels = [r[1] for r in rows]
    assert labels == [
        "Contactors, Motors, Cooling & Brake Tests > Brake test loco (OK/Not OK) > "
        "Are the bogies isolating cock in normal position",
        "Contactors, Motors, Cooling & Brake Tests > Brake test loco (OK/Not OK) > "
        "Are the brake applied normally with independent air brake handle",
        "Contactors, Motors, Cooling & Brake Tests > Brake test loco (OK/Not OK) > "
        "Is the Asst. Driver's emergency brake working",
        "Contactors, Motors, Cooling & Brake Tests > Brake test loco (OK/Not OK) > "
        "As per Technical inst. No. WAG9/05/36 Dt-10/05/05 Loco should not move on 150 KN, "
        "but for 100KN for WAP5",
    ]

    # Child 4 keeps BOTH model thresholds intact (WAG9/WAP7 = 150 KN, WAP5 = 100 KN).
    row_d = rows[3]
    assert row_d[2] == "OK/Not OK; 150 KN (WAG9/WAP7) / 100 KN (WAP5) (KN)"

    # Each child carries its own independent TB/TA values - none inherited or cross-wired.
    row_a = rows[0]
    assert row_a[3] == "OK" and row_a[4] == "OK"
    assert row_d[3] == "Not moved at 150 KN"
    assert row_d[4] == "Not moved at 100 KN"

    pdf_bytes = service.generate_tb_ta_pdf_bytes(tb, ta)
    assert pdf_bytes[:4] == b"%PDF"
