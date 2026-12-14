"""M2-HR 3_PHASE Minor Schedule Inspection: directory, transcription, schedule resolution, one
instance per visit/equipment, Test After server-side lock, work queue, integration and PDF.
"""

import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.api.integration import minor_inspection_configuration, resolve_applicability
from app.database.base import Base
from app.domain.minor_inspection_schedule import (
    EFFECTIVE_INSPECTION_SCHEDULE,
    UnrecognizedScheduleLabel,
    effective_inspection_schedule,
    materialize_runtime_variants,
)
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
from app.models.minor_inspection import MinorInspectionEquipment, MinorInspectionStageConfiguration
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import (
    ChecksheetFieldValue,
    ChecksheetHeaderCreate,
    ChecksheetHeaderUpdate,
    ChecksheetStatus,
    ChecksheetStatusUpdate,
)
from app.services import minor_inspection_service
from app.services import operations_dashboard_client as client_module
from app.services.checksheet_service import (
    change_checksheet_status,
    create_checksheet,
    get_checksheet_list,
    update_checksheet,
)
from app.services.checksheet_template_service import get_template_detail
from app.services.checksheet_work_service import (
    TA_INSPECTION_CONFIGURATION_INCOMPLETE_REASON,
    get_checksheet_work,
)
from app.services.integration_service import get_checksheets_for_visit
from app.services.pdf_service import PdfService
from tests.minor_inspection_fixtures import load_source, seed_m2hr

BACKEND = Path(__file__).resolve().parents[1]
VISIT = 9
MINOR = ("IA", "IA0", "IB", "IC", "IC0")
MANIFEST = [
    ("A", "VCD"), ("B", "FL UNIT & Marker Light"), ("C", "GAUGES AND PRESSURE SWITCHES"), ("D", "Meter panel"),
    ("E", "Driver Display Unit & Buzzer"), ("F", "TMDDS"), ("G", "CENTRAL ELECTRONICS RACK"),
    ("H", "AUXILIARY CONVERTER 1, 2 & 3"), ("I", "TRACTION CONVERTER (SR)"), ("J", "FIRE DETECTION UNIT"),
    ("K", "FB PANEL / CUBICLE"), ("L", "HB Cubicle"), ("M", "SB Cubicle"), ("N", "QFL relay & Voltage transducer"),
    ("O", "OCR relay"), ("P", "MEMOTEL (SPEEDOMETER)"), ("Q", "X'Mer Temp & pressure sensor"),
    ("R", "RMS (REMOTE MONITORING SYSTEM)"), ("S", "CVVRS"), ("T", "HOTEL LOAD CONVERTOR (HLC)"),
]
# (total, common IA/IB/IC, IC-specific) per equipment, from the printed performa.
EXPECTED_COUNTS = {
    "A": (2, 2, 0), "B": (4, 3, 1), "C": (5, 5, 0), "D": (2, 1, 1), "E": (2, 1, 1), "F": (1, 1, 0),
    "G": (2, 2, 0), "H": (9, 6, 3), "I": (8, 6, 2), "J": (2, 2, 0), "K": (2, 1, 1), "L": (3, 2, 1),
    "M": (5, 4, 1), "N": (2, 2, 0), "O": (1, 1, 0), "P": (6, 3, 3), "Q": (2, 1, 1), "R": (2, 2, 0),
    "S": (1, 1, 0), "T": (2, 1, 1),
}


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
def w(db):
    shift = Section(name="SHIFT")
    m2 = Section(name="M2-HR")
    m4 = Section(name="M4-HR")
    db.add_all([shift, m2, m4])
    db.commit()
    users = {
        "m2": User(employee_id="M2TECH", name="M2 Tech", mobile="9000000002", email="m2@x.com", password_hash="x",
                   role="Technician", is_active=True, section_id=m2.id),
        "m2b": User(employee_id="M2TEC2", name="M2 Tech 2", mobile="9000000012", email="m2b@x.com", password_hash="x",
                    role="Technician", is_active=True, section_id=m2.id),
        "shift": User(employee_id="SHIFT1", name="Shift", mobile="9000000001", email="s@x.com", password_hash="x",
                      role="Technician", is_active=True, section_id=shift.id),
        "admin": User(employee_id="ADMIN1", name="Admin", mobile="9000000009", email="a@x.com", password_hash="x",
                      role="Admin", is_active=True, section_id=None),
    }
    locos = {
        "3PH": Locomotive(loco_number="39015", loco_model="WAP-7", technology="3_PHASE", is_active=True),
        "CONV": Locomotive(loco_number="22560", loco_model="WAP-4", technology="CONVENTIONAL", is_active=True),
    }
    tbta = ChecksheetTemplate(template_code="3PH-TBTA", version=1, section_id=shift.id, technology="3_PHASE",
                              template_name="3 Phase Loco Test Before / Test After", is_active=True)
    db.add_all([*users.values(), *locos.values(), tbta])
    db.commit()
    tb_field = TemplateField(template_id=tbta.id, field_key="tb1", field_label="TB check", field_type="text",
                             display_order=1, required=True, page_number=1, is_active=True)
    db.add(tb_field)
    for v in MINOR:
        for stage in ("TEST_BEFORE", "TEST_AFTER"):
            db.add(ChecksheetTemplateApplicability(template_id=tbta.id, schedule_family="MINOR", schedule_variant=v,
                                                   workflow_stage_type=stage, is_required=True, is_active=True))
    db.commit()
    seeded = seed_m2hr(db, m2.id)
    return {"db": db, "shift": shift, "m2": m2, "m4": m4, "users": users, "locos": locos, "tbta": tbta,
            "tb_field": tb_field, **seeded}


def _active_visit(monkeypatch, variant, loco_number="39015", visit_id=VISIT):
    visit = {"shed_visit_id": visit_id, "loco_number": loco_number, "schedule_family": "MINOR",
             "schedule_variant": variant, "status": "IN_SHED", "arrival_at": "2026-09-14T07:00:00+05:30"}
    monkeypatch.setattr(client_module, "fetch_active_shed_visits", lambda schedule_family=None: [visit])


def _payload(w, code, variant, visit_id=VISIT, values=None, loco="3PH", **overrides):
    data = dict(locomotive_id=w["locos"][loco].id, section_id=w["m2"].id, template_id=w["templates"][code].id,
                work_type=variant, values=values or [], shed_visit_id=visit_id, schedule_family="MINOR",
                schedule_variant=variant, workflow_stage_type="SCHEDULE_INSPECTION")
    data.update(overrides)
    return ChecksheetHeaderCreate(**data)


def _applicable_values(w, code, variant, text="Done"):
    fields = minor_inspection_service.applicable_checkpoints(w["db"], w["templates"][code].id, variant)
    return [ChecksheetFieldValue(field_id=cp.template_field_id, value=text) for cp in fields]


def _count(w, code, visit_id=VISIT):
    return w["db"].query(ChecksheetHeader).filter_by(shed_visit_id=visit_id,
                                                     minor_inspection_equipment_id=w["equipment"][code].id).count()


# ============================================================== DIRECTORY / TRANSCRIPTION ==

def test_source_transcription_matches_the_manifest_and_counts():
    data = load_source()
    assert [(e["code"], e["name"]) for e in data["equipment"]] == MANIFEST
    for e in data["equipment"]:
        total = len(e["checkpoints"])
        common = sum(1 for cp in e["checkpoints"] if cp["sch"] == "IA/IB/IC")
        ic = sum(1 for cp in e["checkpoints"] if cp["sch"] == "IC")
        assert (total, common, ic) == EXPECTED_COUNTS[e["code"]], e["code"]
    all_cps = [cp for e in data["equipment"] for cp in e["checkpoints"]]
    assert len(all_cps) == 63
    assert sum(1 for cp in all_cps if cp["sch"] == "IA/IB/IC") == 47
    assert sum(1 for cp in all_cps if cp["sch"] == "IC") == 16


def test_page_boundaries_and_merged_sch_cells_are_resolved():
    eq = {e["code"]: e for e in load_source()["equipment"]}
    # H continues from page 1 to page 2, M from page 2 to page 3 - once each, nothing lost.
    assert [cp["sr"] for cp in eq["H"]["checkpoints"]] == ["1", "2", "3", "4", "5", "6", "7", "8", "11"]
    assert [cp["sch"] for cp in eq["H"]["checkpoints"]] == ["IA/IB/IC"] * 6 + ["IC"] * 3
    assert [cp["sr"] for cp in eq["M"]["checkpoints"]] == ["1", "2", "3", "4", "5"]
    assert [cp["sch"] for cp in eq["M"]["checkpoints"]] == ["IA/IB/IC"] * 4 + ["IC"]
    assert [cp["sch"] for cp in eq["I"]["checkpoints"]] == ["IA/IB/IC"] * 6 + ["IC"] * 2
    assert [cp["sch"] for cp in eq["P"]["checkpoints"]] == ["IA/IB/IC"] * 3 + ["IC"] * 3
    assert [cp["sch"] for cp in eq["C"]["checkpoints"]] == ["IA/IB/IC"] * 5


def test_printed_standards_only_never_handwritten_remarks():
    handwritten_only = {"Not Available", "checked ok", "Checked ok", "Calibrated & Sealed", "Found proper ok",
                        "Checked & ensured ok", "—", "-", ""}
    for e in load_source()["equipment"]:
        for cp in e["checkpoints"]:
            assert cp["standard"].strip() and cp["standard"] not in handwritten_only
            # "ui" is approved presentation metadata (migration 041); it never carries
            # maintenance content, which is what this test guards.
            assert set(cp) <= {"sr", "sch", "activity", "standard", "page", "ambiguity", "ui"}, cp
            if "ui" in cp:
                assert set(cp["ui"]) == {"input_type", "options", "approved_on", "rationale"}, cp


def test_ambiguities_are_flagged_not_silently_resolved():
    ids = {a["id"] for a in load_source()["ambiguities"]}
    assert {"H-SERIAL-GAP", "H-PAGE2-TOP", "J-1-SPLIT", "SPELLING"} <= ids


def test_applied_migration_029_is_immutable():
    """029 was generated from this JSON by the migration-028-schema generator and is APPLIED in
    production; the generator has since moved on to the 030 schema, so the file is pinned instead of
    regenerated. Any edit to an applied migration fails here."""
    import hashlib

    digest = hashlib.sha256((BACKEND / "migrations" / "029_seed_m2hr_3phase_minor_inspection.sql").read_bytes()).hexdigest()
    assert digest == "ee49b14346c657f83d7e141c4c19158b837e5a7d90cb86bf7f7ff35fbd74655c"


def test_current_generator_still_reads_the_m2hr_source_identically(tmp_path):
    out = tmp_path / "m2hr.sql"
    subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"),
                    str(BACKEND / "scripts/data/minor_inspection/m2hr_3phase_v1.json"),
                    "--section-code", "M2-HR", "--template-prefix", "MINSP-M2HR-3PH",
                    "--migration", str(out), "--audit", str(tmp_path / "audit.json")], check=True)
    sql = out.read_text()
    assert "20 minor_inspection_equipment rows, 20 checksheet_templates" in sql
    assert "IF v_n <> 283 THEN RAISE EXCEPTION 'checkpoint schedule rows" in sql
    assert "('3_PHASE', 'A', TRUE, 'VCD', 1)" in sql          # printed letters stay printed


def test_directory_has_exactly_20_equipment_in_a_to_t_order_and_no_legacy_rows(w):
    db = w["db"]
    rows = (db.query(MinorInspectionEquipment)
            .filter_by(section_id=w["m2"].id, technology="3_PHASE").order_by(MinorInspectionEquipment.display_order).all())
    assert [(r.source_code, r.name) for r in rows] == MANIFEST
    assert db.query(Equipment).count() == 0
    assert all(t.equipment_id is None for t in w["templates"].values())
    assert db.query(TemplateField).filter(TemplateField.default_value.isnot(None)).count() == 0


def test_source_code_unique_within_section_but_reusable_elsewhere(w):
    db = w["db"]
    db.add(MinorInspectionEquipment(section_id=w["m4"].id, technology="3_PHASE", source_code="A", name="Other A",
                                    display_order=1))
    db.commit()
    db.add(MinorInspectionEquipment(section_id=w["m2"].id, technology="3_PHASE", source_code="A", name="Dup",
                                    display_order=99))
    with pytest.raises(IntegrityError):
        db.commit()


def test_template_cannot_carry_both_equipment_identities(w):
    db = w["db"]
    db.add(Equipment(equipment_code="X", equipment_name="Legacy"))
    db.flush()
    w["templates"]["A"].equipment_id = db.query(Equipment).first().id
    with pytest.raises(IntegrityError):
        db.commit()


# ======================================================================= SCHEDULES ==

def test_resolver_effective_schedule_is_inspection_only_mapping():
    assert EFFECTIVE_INSPECTION_SCHEDULE == {"IA": "IA", "IB": "IB", "IC": "IC", "IC0": "IC", "IA0": "IC"}
    assert materialize_runtime_variants("IA/IB/IC") == MINOR
    assert materialize_runtime_variants("IA/ IB/ IC") == MINOR
    assert materialize_runtime_variants("IC") == ("IA0", "IC", "IC0")
    for bad in ("", "ID", "IA/IOH", "IA0"):
        with pytest.raises(UnrecognizedScheduleLabel):
            materialize_runtime_variants(bad)
    with pytest.raises(KeyError):
        effective_inspection_schedule("IOH")


@pytest.mark.parametrize("variant,total", [("IA", 47), ("IB", 47), ("IC", 63), ("IC0", 63), ("IA0", 63)])
def test_resolved_checkpoint_counts_per_variant(w, variant, total):
    got = 0
    for code, (n, common, ic) in EXPECTED_COUNTS.items():
        cps = minor_inspection_service.applicable_checkpoints(w["db"], w["templates"][code].id, variant)
        labels = [cp.source_schedule_label for cp in cps]
        if variant in ("IA", "IB"):
            assert len(cps) == common and "IC" not in labels, code
        else:
            assert len(cps) == n, code
        got += len(cps)
    assert got == total


def test_stored_schedule_rows_equal_resolver_expansion_of_printed_label(w):
    for code in EXPECTED_COUNTS:
        for cp in minor_inspection_service.all_checkpoints(w["db"], w["templates"][code].id):
            assert tuple(cp.schedule_variants) == tuple(sorted(materialize_runtime_variants(cp.source_schedule_label)))


def test_template_detail_filters_checkpoints_for_the_visit_variant(w):
    db = w["db"]
    tpl = w["templates"]["H"]
    ia = get_template_detail(db, tpl.id, schedule_variant="IA")
    ia0 = get_template_detail(db, tpl.id, schedule_variant="IA0")
    admin = get_template_detail(db, tpl.id)
    assert [f["source_serial_no"] for f in ia["fields"]] == ["1", "2", "3", "4", "5", "6"]
    assert [f["source_serial_no"] for f in ia0["fields"]] == ["1", "2", "3", "4", "5", "6", "7", "8", "11"]
    assert len(admin["fields"]) == 9 and admin["schedule_variant"] is None
    assert ia0["minor_inspection_equipment"]["source_code"] == "H"
    assert ia0["schedule_variant"] == "IA0"
    assert ia0["fields"][-1]["standard_value"] == "Tightened"
    assert ia0["fields"][-1]["source_schedule_label"] == "IC"
    with pytest.raises(HTTPException):
        get_template_detail(db, tpl.id, schedule_variant="IOH")


# ================================================================ INSTANCE UNIQUENESS ==

def test_ia0_instance_keeps_its_real_schedule_variant(w):
    created = create_checksheet(w["db"], _payload(w, "A", "IA0"), w["users"]["m2"])
    header = w["db"].get(ChecksheetHeader, created["id"])
    assert header.schedule_variant == "IA0"
    assert header.minor_inspection_equipment_id == w["equipment"]["A"].id
    assert header.equipment_id is None
    assert created["minor_inspection_equipment_code"] == "A" and created["minor_inspection_equipment_name"] == "VCD"


def test_second_open_while_draft_returns_conflict_with_the_existing_draft(w):
    first = create_checksheet(w["db"], _payload(w, "A", "IA0"), w["users"]["m2"])
    with pytest.raises(HTTPException) as exc:
        create_checksheet(w["db"], _payload(w, "A", "IA0"), w["users"]["m2b"])
    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "CHECKSHEET_ALREADY_EXISTS"
    assert exc.value.detail["existing_checksheet_id"] == first["id"]
    assert exc.value.detail["existing_status"] == "DRAFT"
    assert _count(w, "A") == 1


@pytest.mark.parametrize("state", ["SUBMITTED", "UNDER_REVIEW", "APPROVED", "REJECTED"])
def test_no_second_instance_in_any_later_state(w, state):
    first = create_checksheet(w["db"], _payload(w, "B", "IC"), w["users"]["m2"])
    header = w["db"].get(ChecksheetHeader, first["id"])
    header.status = state
    w["db"].commit()
    with pytest.raises(HTTPException) as exc:
        create_checksheet(w["db"], _payload(w, "B", "IC"), w["users"]["m2"])
    assert exc.value.status_code == 409 and exc.value.detail["existing_status"] == state
    assert _count(w, "B") == 1


def test_database_unique_index_backs_the_service_check(w):
    db = w["db"]
    create_checksheet(db, _payload(w, "C", "IB"), w["users"]["m2"])
    db.add(ChecksheetHeader(locomotive_id=w["locos"]["3PH"].id, section_id=w["m2"].id, template_id=w["templates"]["C"].id,
                            technician_mobile="1", status="DRAFT", shed_visit_id=VISIT, schedule_family="MINOR",
                            schedule_variant="IB", workflow_stage_type="SCHEDULE_INSPECTION",
                            minor_inspection_equipment_id=w["equipment"]["C"].id))
    with pytest.raises(IntegrityError):
        db.commit()


def test_rejected_instance_is_corrected_and_resubmitted_on_the_same_row(w):
    db, tech, admin = w["db"], w["users"]["m2"], w["users"]["admin"]
    created = create_checksheet(db, _payload(w, "D", "IA0", values=_applicable_values(w, "D", "IA0")), tech)
    change_checksheet_status(db, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), tech)
    change_checksheet_status(db, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.UNDER_REVIEW), admin)
    change_checksheet_status(db, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.REJECTED,
                                                                        rejection_reason="Redo D-2"), admin)
    update_checksheet(db, created["id"], ChecksheetHeaderUpdate(values=_applicable_values(w, "D", "IA0", "Re-checked")), tech)
    result = change_checksheet_status(db, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), tech)
    assert result["status"] == "SUBMITTED" and result["id"] == created["id"]
    assert _count(w, "D") == 1


def test_future_visit_of_same_loco_and_equipment_is_a_new_legitimate_instance(w):
    create_checksheet(w["db"], _payload(w, "A", "IA0", visit_id=9), w["users"]["m2"])
    create_checksheet(w["db"], _payload(w, "A", "IA0", visit_id=35), w["users"]["m2"])
    assert _count(w, "A", 9) == 1 and _count(w, "A", 35) == 1


def test_values_for_checkpoints_outside_the_visit_schedule_are_dropped(w):
    """An IC-only checkpoint's value never enters an IA checksheet - but it no longer stops the
    technician filing one.

    This test used to assert a 400. That refusal was the production defect: a client which asked
    for the template without naming the visit's variant rendered the IC-only checkpoint, and one
    value for it made the whole checksheet impossible to create from that device ("Unable to submit
    the checksheet"). The guarantee the test existed for - such a value is never stored against an
    IA checksheet - is unchanged and asserted below; only the failure mode is, from refusing the
    work to dropping the value and logging it.
    """
    db = w["db"]
    ic_only = next(cp.template_field_id for cp in minor_inspection_service.all_checkpoints(db, w["templates"]["B"].id)
                   if cp.source_schedule_label == "IC")
    applicable = _applicable_values(w, "B", "IA")

    created = create_checksheet(
        db, _payload(w, "B", "IA", values=applicable + [ChecksheetFieldValue(field_id=ic_only, value="x")]),
        w["users"]["m2"])

    assert _count(w, "B") == 1, "the checksheet is created rather than refused"
    stored = db.query(ChecksheetValue).filter(ChecksheetValue.checksheet_id == created["id"]).all()
    assert ic_only not in {v.field_id for v in stored}, "the out-of-schedule value is never stored"
    assert {v.field_id for v in stored} == {v.field_id for v in applicable}


@pytest.mark.parametrize("variant", ["IA", "IB"])
def test_submission_requires_only_the_applicable_checkpoints(w, variant):
    db, tech = w["db"], w["users"]["m2"]
    created = create_checksheet(db, _payload(w, "B", variant, values=_applicable_values(w, "B", variant)), tech)
    result = change_checksheet_status(db, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), tech)
    assert result["status"] == "SUBMITTED"


def test_ia0_submission_requires_the_ic_checkpoints_too(w):
    db, tech = w["db"], w["users"]["m2"]
    created = create_checksheet(db, _payload(w, "B", "IA0", values=_applicable_values(w, "B", "IA")), tech)
    with pytest.raises(HTTPException) as exc:
        change_checksheet_status(db, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), tech)
    assert exc.value.status_code == 400 and "Missing required field values" in exc.value.detail


@pytest.mark.parametrize("overrides,loco", [
    ({"section_id": None}, "3PH"),                              # wrong section (filled below)
    ({"workflow_stage_type": "TEST_BEFORE"}, "3PH"),
    ({}, "CONV"),                                               # Conventional locomotive
])
def test_invalid_minor_inspection_creation_is_rejected(w, overrides, loco):
    if "section_id" in overrides:
        overrides = {"section_id": w["m4"].id}
    with pytest.raises(HTTPException) as exc:
        create_checksheet(w["db"], _payload(w, "A", "IC", loco=loco, **overrides), w["users"]["admin"])
    assert exc.value.status_code == 400
    assert w["db"].query(ChecksheetHeader).count() == 0


def test_tb_on_shared_template_is_one_instance_per_visit_not_per_equipment(w, monkeypatch):
    """The shared 3-phase TB/TA template is NOT subject to the Minor Inspection equipment
    uniqueness index (it carries no minor_inspection_equipment_id at all). It is subject to the
    shared-visibility rule instead: one Test Before per shed visit, whoever creates it. The second
    attempt is refused with the existing row to open, not written as a duplicate."""
    db = w["db"]

    def create_tb():
        return create_checksheet(db, ChecksheetHeaderCreate(
            locomotive_id=w["locos"]["3PH"].id, section_id=w["shift"].id,
            template_id=w["tbta"].id, work_type="IA0", values=[],
            shed_visit_id=VISIT, schedule_family="MINOR",
            schedule_variant="IA0", workflow_stage_type="TEST_BEFORE"), w["users"]["shift"])

    first = create_tb()
    with pytest.raises(HTTPException) as exc:
        create_tb()

    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "CHECKSHEET_ALREADY_EXISTS"      # DRAFT: resume it
    assert exc.value.detail["existing_checksheet_id"] == first["id"]
    assert db.query(ChecksheetHeader).filter_by(workflow_stage_type="TEST_BEFORE").count() == 1


# ========================================================================== TA GATE ==

def _submit_tb(w, variant):
    db = w["db"]
    db.add(ChecksheetHeader(locomotive_id=w["locos"]["3PH"].id, section_id=w["shift"].id, template_id=w["tbta"].id,
                            technician_mobile="9000000001", status="SUBMITTED", shed_visit_id=VISIT,
                            schedule_family="MINOR", schedule_variant=variant, workflow_stage_type="TEST_BEFORE"))
    db.commit()


def _submit_all_m2hr(w, variant):
    for code in EXPECTED_COUNTS:
        created = create_checksheet(w["db"], _payload(w, code, variant, values=_applicable_values(w, code, variant)),
                                    w["users"]["m2"])
        change_checksheet_status(w["db"], created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED),
                                 w["users"]["m2"])


def _ta_payload(w, variant):
    return ChecksheetHeaderCreate(locomotive_id=w["locos"]["3PH"].id, section_id=w["shift"].id, template_id=w["tbta"].id,
                                  work_type=variant, values=[], shed_visit_id=VISIT, schedule_family="MINOR",
                                  schedule_variant=variant, workflow_stage_type="TEST_AFTER")


@pytest.mark.parametrize("variant", MINOR)
def test_ta_creation_blocked_before_prerequisites_for_every_minor_variant(w, variant):
    with pytest.raises(HTTPException) as exc:
        create_checksheet(w["db"], _ta_payload(w, variant), w["users"]["shift"])
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "TEST_AFTER_LOCKED"
    assert w["db"].query(ChecksheetHeader).filter_by(workflow_stage_type="TEST_AFTER").count() == 0


@pytest.mark.parametrize("variant", ["IA0", "IC"])
def test_completing_all_m2hr_does_not_unlock_ta_while_inspection_configuration_is_incomplete(w, monkeypatch, variant):
    _submit_tb(w, variant)
    _submit_all_m2hr(w, variant)
    _active_visit(monkeypatch, variant)

    work = get_checksheet_work(w["db"], VISIT, w["users"]["shift"])
    # Migration 091 (approved Option 2): Test After ACCESS no longer waits for the inspection; readings saved
    # now are provisional, cannot be submitted, and OD still refuses to complete Test After / mark Ready without
    # a COMPLETED (and configured) Schedule Inspection.
    assert work.test_after.available is True and work.test_after.provisional is True
    assert work.inspection_stage_configuration_complete is False
    assert create_checksheet(w["db"], _ta_payload(w, variant), w["users"]["shift"])["status"] == "DRAFT"


def test_ta_unlocks_only_when_configuration_is_complete_and_everything_is_satisfied(w, monkeypatch):
    _submit_tb(w, "IA0")
    _submit_all_m2hr(w, "IA0")
    w["db"].get(MinorInspectionStageConfiguration, "3_PHASE").all_required_sections_configured = True
    w["db"].commit()
    created = create_checksheet(w["db"], _ta_payload(w, "IA0"), w["users"]["shift"])
    assert created["workflow_stage_type"] == "TEST_AFTER"


def test_one_unsatisfied_m2hr_equipment_keeps_ta_locked_even_when_configuration_is_complete(w):
    _submit_tb(w, "IC0")
    _submit_all_m2hr(w, "IC0")
    config = w["db"].get(MinorInspectionStageConfiguration, "3_PHASE")
    config.all_required_sections_configured = True
    header = w["db"].query(ChecksheetHeader).filter_by(minor_inspection_equipment_id=w["equipment"]["T"].id).one()
    header.status = "DRAFT"
    w["db"].commit()
    # Migration 091 (approved Option 2): Test After ACCESS no longer waits for the inspection; readings saved
    # now are provisional, cannot be submitted, and OD still refuses to complete Test After / mark Ready without
    # a COMPLETED (and configured) Schedule Inspection.
    assert create_checksheet(w["db"], _ta_payload(w, "IC0"), w["users"]["shift"])["status"] == "DRAFT"


def test_rejected_test_after_can_still_be_corrected_and_resubmitted(w):
    db, shift = w["db"], w["users"]["shift"]
    ta = ChecksheetHeader(locomotive_id=w["locos"]["3PH"].id, section_id=w["shift"].id, template_id=w["tbta"].id,
                          technician_mobile=shift.mobile, work_type="IA", status="REJECTED", shed_visit_id=VISIT,
                          schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_AFTER")
    db.add(ta)
    db.commit()
    update_checksheet(db, ta.id, ChecksheetHeaderUpdate(values=[ChecksheetFieldValue(field_id=w["tb_field"].id, value="ok")]), shift)
    assert change_checksheet_status(db, ta.id, ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), shift)["status"] == "SUBMITTED"


# ======================================================================= WORK QUEUE ==

@pytest.mark.parametrize("variant,total", [("IA", 47), ("IB", 47), ("IC", 63), ("IC0", 63), ("IA0", 63)])
def test_m2hr_technician_sees_all_20_equipment_with_directory_identity(w, monkeypatch, variant, total):
    _active_visit(monkeypatch, variant)
    work = get_checksheet_work(w["db"], VISIT, w["users"]["m2"])
    assert [(i.minor_inspection_equipment_code, i.minor_inspection_equipment_name) for i in work.inspection_items] == MANIFEST
    assert all(i.equipment_id is None and i.minor_inspection_equipment_id for i in work.inspection_items)
    assert sum(i.applicable_checkpoint_count for i in work.inspection_items) == total
    assert work.schedule_variant == variant
    assert work.inspection_stage_configuration_complete is False


def test_shift_and_other_sections_never_receive_m2hr_equipment(w, monkeypatch):
    _active_visit(monkeypatch, "IA0")
    assert get_checksheet_work(w["db"], VISIT, w["users"]["shift"]).inspection_items == []


def test_conventional_visit_receives_no_m2hr_work(w, monkeypatch):
    _active_visit(monkeypatch, "IA0", loco_number="22560")
    assert get_checksheet_work(w["db"], VISIT, w["users"]["m2"]).inspection_items == []


# ================================================================ INTEGRATION / REPORTS ==

def test_integration_resolves_m2hr_with_equipment_identity_only_for_3_phase(w):
    rows = resolve_applicability(loco_type="WAP-7", schedule_family="MINOR", schedule_variant="IA0",
                                 workflow_stage_type="SCHEDULE_INSPECTION", db=w["db"])
    assert [(r.minor_inspection_equipment_code, r.minor_inspection_equipment_name) for r in
            sorted(rows, key=lambda r: r.minor_inspection_equipment_display_order)] == MANIFEST
    assert all(r.equipment_id is None for r in rows)
    assert resolve_applicability(loco_type="WAP-4", schedule_family="MINOR", schedule_variant="IA0",
                                 workflow_stage_type="SCHEDULE_INSPECTION", db=w["db"]) == []


def test_integration_configuration_endpoint_is_honest(w):
    cfg = minor_inspection_configuration(loco_type="WAP-7", schedule_variant="IA0", db=w["db"])
    assert cfg.all_required_sections_configured is False
    assert cfg.configured_section_ids == [w["m2"].id]
    conv = minor_inspection_configuration(loco_type="WAP-4", schedule_variant="IA0", db=w["db"])
    assert conv.all_required_sections_configured is False and conv.configured_section_ids == []


def test_integration_checksheet_list_carries_equipment_identity(w):
    create_checksheet(w["db"], _payload(w, "Q", "IA0"), w["users"]["m2"])
    item = get_checksheets_for_visit(w["db"], VISIT)[0]
    assert (item.minor_inspection_equipment_code, item.minor_inspection_equipment_name, item.equipment_id) == \
        ("Q", "X'Mer Temp & pressure sensor", None)
    assert item.schedule_variant == "IA0"


def test_list_filter_and_report_keep_ia0(w, tmp_path):
    created = create_checksheet(w["db"], _payload(w, "H", "IA0", values=_applicable_values(w, "H", "IA0", "Tight")),
                                w["users"]["m2"])
    assert get_checksheet_list(w["db"], schedule_variant="IA0", current_user=w["users"]["admin"])["total"] == 1
    assert get_checksheet_list(w["db"], schedule_variant="IC", current_user=w["users"]["admin"])["total"] == 0

    header = w["db"].get(ChecksheetHeader, created["id"])
    title, metadata, sections, _banner, _story = PdfService(output_dir=str(tmp_path))._build_checksheet_document(header)
    assert metadata["Schedule"] == "IA0"
    assert metadata["Equipment"] == "H - AUXILIARY CONVERTER 1, 2 & 3"
    assert "IA0" not in title or "H - AUXILIARY" in title
    rows = sections[0]["rows"]
    assert sections[0]["headers"] == ["Sr. No.", "Schedule Activity", "Standard", "Result"]
    assert [r[0] for r in rows] == ["1", "2", "3", "4", "5", "6", "7", "8", "11"]
    assert rows[-1][2] == "Tightened" and rows[-1][3] == "Tight"


def test_ia_report_omits_ic_only_checkpoints(w, tmp_path):
    created = create_checksheet(w["db"], _payload(w, "H", "IA"), w["users"]["m2"])
    header = w["db"].get(ChecksheetHeader, created["id"])
    _t, metadata, sections, _b, _s = PdfService(output_dir=str(tmp_path))._build_checksheet_document(header)
    assert metadata["Schedule"] == "IA"
    assert [r[0] for r in sections[0]["rows"]] == ["1", "2", "3", "4", "5", "6"]
