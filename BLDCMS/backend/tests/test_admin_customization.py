"""Admin customization (migrations/090): equipment management, template lifecycle and versions, field
conversion and revision, dropdown option retirement, bounds, headings, applicability, preview,
authorization - and the history each of them must leave untouched.

Fixture shapes follow real templates (a Major equipment template with a heading and grouped readings,
a source-generated Minor performa with printed provenance on IA..IC0, a TB/TA pair that matches answers
by field_key), with sanitized ids, names and values.
"""

from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import checksheet_template as template_api
from app.api import checksheet_template_applicability as applicability_api
from app.api import equipment as equipment_api
from app.api import section_equipment_map as mapping_api
from app.api import template_field as field_api
from app.database.base import Base
from app.database.database import get_db
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
from app.models.minor_inspection import (
    MinorInspectionCheckpoint,
    MinorInspectionCheckpointSchedule,
    MinorInspectionEquipment,
)
from app.models.minor_inspection_signoff import MinorInspectionSectionSignoff  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.security.dependencies import get_current_user, require_admin
from app.services import frozen_work_package, validation_service
from app.services.checksheet_template_applicability_service import resolve_applicable_templates
from app.services.major_checksheet_work_service import resolve_major_checksheet_work

M1, SHIFT = 9, 18
EQUIP = 1
MAJOR = 131                       # equipment template: heading 13100 > reading 13101, select 13102, text 13103
MINOR = 340                       # source-generated Minor performa, 3 printed checkpoints
TB, TA = 179, 180                 # TB/TA pair, answers matched by field_key
VARIANTS = ("IA", "IA0", "IB", "IC", "IC0")
HEADING, READING, CONDITION, REMARK = 13100, 13101, 13102, 13103
ANSWERED_SHEET = 7001


def _field(db, id, template_id, key, label, ftype, order, **kw):
    f = TemplateField(id=id, template_id=template_id, field_key=key, field_label=label, field_type=ftype,
                      display_order=order, page_number=kw.pop("page", 1), is_active=True, required=kw.pop("required", True),
                      **kw)
    db.add(f)
    db.flush()
    return f


@pytest.fixture()
def env(tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    db.add_all([Section(id=M1, name="M1-HR"), Section(id=SHIFT, name="SHIFT")])
    db.add(Equipment(id=EQUIP, equipment_code="HRPT-1", equipment_name="HR Pantograph"))
    db.add(Equipment(id=2, equipment_code="UNUSED-1", equipment_name="Spare equipment"))
    db.flush()
    db.add(SectionEquipmentMap(id=1, section_id=M1, equipment_id=EQUIP, technology="3-Phase", is_active=True))
    users = {
        "Admin": User(id=1, employee_id="ADM", name="Admin", mobile="9000000001", email="a@x.test", password_hash="x",
                      role="Admin", is_active=True),
        "Supervisor": User(id=2, employee_id="SUP", name="Supervisor", mobile="9000000002", email="s@x.test",
                           password_hash="x", role="Supervisor", is_active=True, section_id=M1),
        "Technician": User(id=3, employee_id="TEC", name="Technician", mobile="9000000003", email="t@x.test",
                           password_hash="x", role="Technician", is_active=True, section_id=M1),
    }
    db.add_all(users.values())
    db.add(Locomotive(id=1, loco_number="30001", loco_model="WAP-7", technology="3_PHASE", is_active=True))
    db.add(MinorInspectionEquipment(id=114, section_id=M1, technology="3_PHASE", source_code="FB_PANEL",
                                    source_code_is_printed=False, name="FB PANEL", display_order=1, is_active=True))
    db.flush()

    # Major equipment template
    db.add(ChecksheetTemplate(id=MAJOR, template_code="T131", version=1, equipment_id=EQUIP, technology="3_PHASE",
                              template_name="HR Pantograph", is_active=True))
    db.flush()
    _field(db, HEADING, MAJOR, "bearing", "Bearing seat dia", "group", 1, standard_value="80.00-80.03 mm",
           authority_reference="RDSO-1")
    _field(db, READING, MAJOR, "bearing_de", "DE", "number", 2, parent_field_id=HEADING, unit="mm",
           min_value=80.0, max_value=80.03, decimal_precision=2)
    _field(db, CONDITION, MAJOR, "condition", "Condition", "select", 3, options="OK, Not OK")
    _field(db, REMARK, MAJOR, "remark", "Remark", "text", 4, required=False)

    # Source-generated Minor template
    db.add(ChecksheetTemplate(id=MINOR, template_code="MI-FB", version=1, section_id=M1,
                              minor_inspection_equipment_id=114, technology="3_PHASE", template_name="FB PANEL",
                              is_active=True))
    db.flush()
    for n, (serial, label, variants) in enumerate([("1", "IA/IB/IC", VARIANTS), ("2", "IC", ("IA0", "IC", "IC0")),
                                                   ("3", "IA/IB/IC", VARIANTS)]):
        f = _field(db, MINOR * 100 + n, MINOR, f"mi_{n}", f"Check {n}", "select", n + 1, options="OK, Not OK")
        cp = MinorInspectionCheckpoint(minor_inspection_equipment_id=114, template_field_id=f.id, template_id=MINOR,
                                       source_serial_no=serial, source_schedule_label=label, source_page=1,
                                       display_order=n + 1, is_active=True)
        db.add(cp)
        db.flush()
        for v in variants:
            db.add(MinorInspectionCheckpointSchedule(checkpoint_id=cp.id, schedule_variant=v))
    for v in VARIANTS:
        db.add(ChecksheetTemplateApplicability(template_id=MINOR, schedule_family="MINOR", schedule_variant=v,
                                               workflow_stage_type="SCHEDULE_INSPECTION", is_required=True,
                                               is_active=True))

    # TB / TA pair (section templates; answers paired by field_key in the combined PDF)
    for tid, stage in ((TB, "TEST_BEFORE"), (TA, "TEST_AFTER")):
        db.add(ChecksheetTemplate(id=tid, template_code=f"TBTA-{stage}", version=1, section_id=SHIFT,
                                  technology="3_PHASE", template_name=stage, is_active=True))
        db.flush()
        _field(db, tid * 100, tid, "ir_value", "IR value", "number", 1, unit="MOhm", min_value=1.0)
        for v in VARIANTS:
            db.add(ChecksheetTemplateApplicability(template_id=tid, schedule_family="MINOR", schedule_variant=v,
                                                   workflow_stage_type=stage, is_required=True, is_active=True))

    # History: an APPROVED, "signed" checksheet against the Major template, and a TB answer.
    pdf = tmp_path / "approved.pdf"
    pdf.write_bytes(b"%PDF-1.4 signed bytes")
    db.add(ChecksheetHeader(id=ANSWERED_SHEET, locomotive_id=1, section_id=M1, equipment_id=EQUIP, template_id=MAJOR,
                            technician_mobile="9000000003", status="APPROVED", work_type="TOH", pdf_path=str(pdf)))
    db.add(ChecksheetHeader(id=7002, locomotive_id=1, section_id=SHIFT, template_id=TB, technician_mobile="9000000003",
                            status="APPROVED", work_type="IA"))
    db.flush()
    db.add_all([ChecksheetValue(checksheet_id=ANSWERED_SHEET, field_id=READING, field_value="80.02"),
                ChecksheetValue(checksheet_id=ANSWERED_SHEET, field_id=CONDITION, field_value="Not OK"),
                ChecksheetValue(checksheet_id=7002, field_id=TB * 100, field_value="5.5")])
    db.commit()

    who = {"user": users["Admin"]}

    def _admin_only():
        if who["user"].role != "Admin":
            raise HTTPException(status_code=403, detail="Admin access required")
        return who["user"]

    app = FastAPI()
    for router in (template_api.router, field_api.router, equipment_api.router, mapping_api.router,
                   applicability_api.router):
        app.include_router(router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: who["user"]
    app.dependency_overrides[require_admin] = _admin_only
    yield {"client": TestClient(app), "db": db, "users": users, "who": who, "pdf": pdf}
    db.close()


def _as(env, role):
    env["who"]["user"] = env["users"][role]
    return env["client"]


def _ok(resp):
    assert resp.status_code == 200, resp.text
    return resp.json()


def _code(resp, status):
    assert resp.status_code == status, resp.text
    detail = resp.json()["detail"]
    return detail.get("code") if isinstance(detail, dict) else detail


def _get(env, model, id):
    env["db"].expire_all()
    return env["db"].get(model, id)


def _new_field(env, template_id, key, ftype, **kw):
    payload = {"template_id": template_id, "field_key": key, "field_label": kw.pop("label", key.title()),
               "field_type": ftype, "required": False, "page_number": 1, **kw}
    return _ok(_as(env, "Admin").post("/template-fields/", json=payload))


# ============================================================================ 1-5 equipment ==

def test_01_admin_creates_equipment_with_description(env):
    body = _ok(_as(env, "Admin").post("/equipment/", json={"equipment_code": " TMB-9 ", "equipment_name": "Traction Motor Blower",
                                                          "description": "Blower set for TM cooling"}))
    assert body["equipment_code"] == "TMB-9" and body["description"] == "Blower set for TM cooling"


def test_02_admin_edits_equipment_partially_without_reactivating_it(env):
    client = _as(env, "Admin")
    _ok(client.post(f"/equipment/admin/2/deactivate"))
    body = _ok(client.put("/equipment/2", json={"equipment_name": "Spare blower", "description": "kept off"}))
    assert body["equipment_name"] == "Spare blower" and body["is_active"] is False, \
        "an edit that does not mention is_active must not reactivate the equipment"


def test_02b_a_used_equipment_code_cannot_be_renamed(env):
    assert _code(_as(env, "Admin").put(f"/equipment/{EQUIP}", json={"equipment_code": "HRPT-X"}), 409) == "EQUIPMENT_CODE_IN_USE"
    assert _ok(_as(env, "Admin").put("/equipment/2", json={"equipment_code": "SPARE-2"}))["equipment_code"] == "SPARE-2"


def test_03_04_deactivate_takes_equipment_out_of_new_major_work_and_restore_brings_back_chosen_mappings(env):
    client, db = _as(env, "Admin"), env["db"]
    before = resolve_major_checksheet_work(db, M1, "M1-HR", "3_PHASE")
    assert [i.template_id for i in before.equipment_items] == [MAJOR]

    deps = _ok(client.get(f"/equipment/admin/{EQUIP}/dependencies"))
    assert deps["active_mapping_count"] == 1 and deps["template_count"] == 1 and deps["checksheet_count"] == 1
    assert deps["deletable"] is False

    out = _ok(client.post(f"/equipment/admin/{EQUIP}/deactivate"))
    assert out["deactivated_mapping_ids"] == [1] and out["equipment"]["is_active"] is False
    db.expire_all()
    assert resolve_major_checksheet_work(db, M1, "M1-HR", "3_PHASE").equipment_items == []
    assert _get(env, ChecksheetHeader, ANSWERED_SHEET).equipment_id == EQUIP, "history is untouched"

    restored = _ok(client.post(f"/equipment/admin/{EQUIP}/restore", json={"reactivate_mapping_ids": [1]}))
    assert restored["reactivated_mapping_ids"] == [1] and restored["equipment"]["is_active"] is True
    db.expire_all()
    assert [i.template_id for i in resolve_major_checksheet_work(db, M1, "M1-HR", "3_PHASE").equipment_items] == [MAJOR]


def test_05_duplicate_equipment_code_is_rejected_case_insensitively(env):
    assert _code(_as(env, "Admin").post("/equipment/", json={"equipment_code": "hrpt-1", "equipment_name": "x"}), 400) \
        == "DUPLICATE_EQUIPMENT_CODE"


def test_equipment_delete_only_when_unused_and_search(env):
    client = _as(env, "Admin")
    assert _code(client.delete(f"/equipment/{EQUIP}"), 409) == "EQUIPMENT_IN_USE"
    assert _ok(client.get("/equipment/admin/directory", params={"q": "spare"}))[0]["id"] == 2
    _ok(client.delete("/equipment/2"))
    assert _get(env, Equipment, 2) is None


def test_equipment_clone_is_inactive_with_inactive_mappings(env):
    body = _ok(_as(env, "Admin").post(f"/equipment/admin/{EQUIP}/clone",
                                      json={"equipment_code": "HRPT-2", "equipment_name": "HR Pantograph 2"}))
    assert body["is_active"] is False
    maps = env["db"].query(SectionEquipmentMap).filter_by(equipment_id=body["id"]).all()
    assert [(m.section_id, m.is_active) for m in maps] == [(M1, False)]


def test_mapping_with_history_is_deactivated_not_deleted(env):
    client = _as(env, "Admin")
    assert _code(client.delete("/section-equipment-map/1"), 409) == "MAPPING_IN_USE"
    assert _ok(client.patch("/section-equipment-map/1/active", json={"is_active": False}))["is_active"] is False


# ======================================================================= 6-7 Minor templates ==

def _minor_draft(env):
    client = _as(env, "Admin")
    t = _ok(client.post("/templates/", json={"template_code": "MI-FB-NEW", "technology": "3_PHASE",
                                             "template_name": "FB PANEL (revised performa)",
                                             "minor_inspection_equipment_id": 114,
                                             "minor_inspection_performa_variant": "Make B"}))
    return client, t


def test_06_admin_creates_a_minor_template_as_a_draft_and_publishes_it(env):
    client, t = _minor_draft(env)
    assert t["status"] == "DRAFT" and t["is_active"] is False and t["section_id"] == M1
    for i, label in enumerate(("IA/IB/IC", "IC")):
        _new_field(env, t["id"], f"chk_{i}", "select", options="OK, Not OK", schedule_label=label)
    for v in VARIANTS:
        _ok(client.post("/admin/checksheet-applicability/", json={
            "template_id": t["id"], "schedule_family": "MINOR", "schedule_variant": v,
            "workflow_stage_type": "SCHEDULE_INSPECTION", "is_required": True}))
    db = env["db"]
    assert t["id"] not in {r.template_id for r in resolve_applicable_templates(
        db, technology="3_PHASE", schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="SCHEDULE_INSPECTION")}, \
        "a draft is never offered, even with active applicability rows"
    report = _ok(client.get(f"/templates/{t['id']}/validation"))
    assert report["valid"], report
    published = _ok(client.post(f"/templates/{t['id']}/publish"))
    assert published["status"] == "PUBLISHED" and published["is_active"] is True
    db.expire_all()
    offered = {r.template_id for r in resolve_applicable_templates(
        db, technology="3_PHASE", schedule_family="MINOR", schedule_variant="IC", workflow_stage_type="SCHEDULE_INSPECTION")}
    assert t["id"] in offered


def test_07_admin_duplicates_a_template_as_an_independent_draft(env):
    copy = _ok(_as(env, "Admin").post(f"/templates/{MAJOR}/duplicate", json={"template_code": "T131-COPY"}))
    assert copy["status"] == "DRAFT" and copy["version"] == 1 and copy["is_active"] is False
    fields = env["db"].query(TemplateField).filter_by(template_id=copy["id"]).order_by(TemplateField.display_order).all()
    assert [f.field_key for f in fields] == ["bearing", "bearing_de", "condition", "remark"]
    assert fields[1].parent_field_id == fields[0].id, "headings are remapped to the copy's own rows"
    assert env["db"].query(ChecksheetValue).filter(ChecksheetValue.field_id.in_([f.id for f in fields])).count() == 0


def test_duplicating_a_minor_template_copies_schedules_but_not_printed_provenance(env):
    copy = _ok(_as(env, "Admin").post(f"/templates/{MINOR}/duplicate", json={"template_code": "MI-FB-COPY"}))
    cps = env["db"].query(MinorInspectionCheckpoint).filter_by(template_id=copy["id"]).all()
    assert len(cps) == 3 and all(cp.source_serial_no is None and cp.source_page is None for cp in cps)
    assert sorted(len(cp.schedules) for cp in cps) == [3, 5, 5]


# =================================================================== 8-9 checkpoints & order ==

def test_08_09_admin_creates_and_reorders_a_checkpoint(env):
    f = _new_field(env, MAJOR, "spring_force", "number", label="Spring force", unit="N")
    rows = _ok(_as(env, "Admin").patch(f"/template-fields/{f['id']}/position", json={"before_field_id": CONDITION}))
    keys = [r["field_key"] for r in rows if not r["is_deleted"]]
    assert keys.index("spring_force") == keys.index("condition") - 1


def test_duplicate_live_field_key_is_rejected(env):
    resp = _as(env, "Admin").post("/template-fields/", json={"template_id": MAJOR, "field_key": "remark",
                                                             "field_label": "x", "field_type": "text"})
    assert _code(resp, 409) == "DUPLICATE_FIELD_KEY"


# ============================================================= 10-13 conversions, unanswered ==

@pytest.mark.parametrize("start,target,extra", [
    ("select", "text", {}),
    ("text", "select", {"options": "Normal, Abnormal"}),
    ("number", "select", {"options": "Within limit, Out of limit"}),
    ("select", "number", {"min_value": 1.0, "max_value": 5.0}),
    ("text", "number", {}), ("number", "text", {}),
    ("boolean", "text", {}), ("text", "boolean", {}),
    ("date", "textarea", {}), ("numeric_range", "select", {"options": "A, B"}),
])
def test_10_13_an_unanswered_field_converts_between_any_supported_types(env, start, target, extra):
    seed = {"options": "Yes, No"} if start == "select" else {}
    if start == "numeric_range":
        seed = {"min_value": 1.0, "max_value": 2.0}
    f = _new_field(env, MAJOR, f"conv_{start}_{target}", start, **seed)
    body = _ok(_as(env, "Admin").put(f"/template-fields/{f['id']}", json={"field_type": target, **extra}))
    assert body["field_type"] == target
    assert (body["options"] is None) == (target not in ("select", "radio"))


def test_select_without_two_options_is_rejected(env):
    f = _new_field(env, MAJOR, "lonely", "text")
    resp = _as(env, "Admin").put(f"/template-fields/{f['id']}", json={"field_type": "select", "options": "Only"})
    assert _code(resp, 400) == "INVALID_OPTIONS"


# ================================================== answered fields: revision, never reinterpret ==

def test_10_13_an_answered_field_changes_format_only_through_a_revision(env):
    client = _as(env, "Admin")
    refused = client.put(f"/template-fields/{READING}", json={"field_type": "select", "options": "Within, Outside"})
    assert _code(refused, 409) == "FIELD_REVISION_REQUIRED"
    assert refused.json()["detail"]["changed"] == ["field_type"]

    new = _ok(client.post(f"/template-fields/{READING}/revise", json={"field_type": "select", "options": "Within, Outside"}))
    old = _get(env, TemplateField, READING)
    assert old.is_deleted and not old.is_active and old.field_type == "number" and old.max_value == 80.03
    assert new["revision_of_field_id"] == READING and new["field_key"] == "bearing_de"
    assert new["parent_field_id"] == HEADING and new["display_order"] == old.display_order
    value = env["db"].query(ChecksheetValue).filter_by(checksheet_id=ANSWERED_SHEET, field_id=READING).one()
    assert value.field_value == "80.02" and value.field.field_type == "number", \
        "the historical answer still reads through its original definition"
    history = _ok(client.get(f"/template-fields/{new['id']}/history"))
    assert [h["id"] for h in history] == [new["id"], READING] and history[1]["answer_count"] == 1


def test_free_text_family_change_stays_in_place_as_before(env):
    body = _ok(_as(env, "Admin").put(f"/template-fields/{CONDITION}", json={"field_type": "radio", "options": "OK, Not OK"}))
    assert body["id"] == CONDITION and body["field_type"] == "radio"


def test_answered_field_key_is_its_stable_identity(env):
    assert _code(_as(env, "Admin").put(f"/template-fields/{READING}", json={"field_key": "x"}), 409) == "FIELD_KEY_LOCKED"


def test_archived_field_cannot_be_edited(env):
    new = _ok(_as(env, "Admin").post(f"/template-fields/{REMARK}/revise", json={"field_label": "Remarks"}))
    assert new["id"] != REMARK
    assert _code(_as(env, "Admin").put(f"/template-fields/{REMARK}", json={"help_text": "x"}), 409) == "FIELD_ARCHIVED"


# =================================================================== 14-15 dropdown options ==

def test_14_adding_and_reordering_options_stays_in_place_but_removing_one_needs_a_revision(env):
    client = _as(env, "Admin")
    body = _ok(client.put(f"/template-fields/{CONDITION}", json={"options": "Not OK, OK, Needs attention"}))
    assert body["id"] == CONDITION and body["options"] == "Not OK, OK, Needs attention"
    assert _code(client.put(f"/template-fields/{CONDITION}", json={"options": "OK, Needs attention"}), 409) \
        == "FIELD_REVISION_REQUIRED"


def test_15_retiring_and_restoring_an_option_never_touches_answers(env):
    client = _as(env, "Admin")
    _ok(client.put(f"/template-fields/{CONDITION}", json={"options": "OK, Not OK, Needs attention"}))
    body = _ok(client.post(f"/template-fields/{CONDITION}/options/retire", json={"option": "Not OK"}))
    assert body["options"] == "OK, Needs attention" and body["retired_options"] == "Not OK"
    value = env["db"].query(ChecksheetValue).filter_by(field_id=CONDITION).one()
    assert value.field_value == "Not OK"
    body = _ok(client.post(f"/template-fields/{CONDITION}/options/restore", json={"option": "Not OK"}))
    assert "Not OK" in body["options"] and body["retired_options"] is None
    _ok(client.post(f"/template-fields/{CONDITION}/options/retire", json={"option": "Needs attention"}))
    assert _code(client.post(f"/template-fields/{CONDITION}/options/retire", json={"option": "OK"}), 400) == "INVALID_OPTIONS"


# ================================================================ 16-17 bounds, units, standards ==

def test_16_numeric_bounds_and_validation_message(env):
    f = _new_field(env, MAJOR, "gap", "number", unit="mm", min_value=1.0, max_value=2.0)
    body = _ok(_as(env, "Admin").put(f"/template-fields/{f['id']}", json={
        "max_value": 2.5, "validation_message": "Gap must be at most 2.5 mm"}))
    assert body["max_value"] == 2.5 and body["max_inclusive"] is True
    field = _get(env, TemplateField, f["id"])
    results = validation_service.validate_checksheet_values([field], {field.id: "2.6"})
    assert results[field.id].status == "FAIL" and results[field.id].reason == "Gap must be at most 2.5 mm"
    assert validation_service.validate_checksheet_values([field], {field.id: "2.5"})[field.id].status == "PASS"
    bad = _as(env, "Admin").put(f"/template-fields/{f['id']}", json={"min_value": 3.0})
    assert _code(bad, 400) == "INVALID_FIELD_CONFIGURATION"


def test_exclusive_limits_are_refused_while_installed_clients_show_limits_as_inclusive(env):
    f = _new_field(env, MAJOR, "gap2", "number", min_value=1.0, max_value=2.0)
    client = _as(env, "Admin")
    assert _code(client.put(f"/template-fields/{f['id']}", json={"max_inclusive": False}), 400) \
        == "CONFIGURATION_NOT_SUPPORTED_BY_INSTALLED_CLIENTS"
    assert _code(client.post("/template-fields/", json={"template_id": MAJOR, "field_key": "gap3", "field_label": "Gap",
                                                        "field_type": "number", "min_value": 1, "min_inclusive": False}), 400) \
        == "CONFIGURATION_NOT_SUPPORTED_BY_INSTALLED_CLIENTS"
    assert _get(env, TemplateField, f["id"]).max_inclusive is True


def test_exclusive_limit_evaluation_is_ready_for_when_clients_support_it():
    field = TemplateField(id=1, field_type="number", min_value=1.0, max_value=2.5, max_inclusive=False,
                          validation_message="Gap must be under 2.5 mm")
    assert validation_service.validate_checksheet_values([field], {1: "2.5"})[1].status == "FAIL"
    assert validation_service.validate_checksheet_values([field], {1: "2.49"})[1].status == "PASS"


def test_a_required_model_scoped_field_is_refused_but_optional_scope_is_fine(env):
    client = _as(env, "Admin")
    f = _new_field(env, MAJOR, "wap7_only", "text", label="WAP-7 only", required=True)
    assert _code(client.put(f"/template-fields/{f['id']}", json={"loco_models": ["WAP-7"]}), 400) \
        == "CONFIGURATION_NOT_SUPPORTED_BY_INSTALLED_CLIENTS"
    _ok(client.put(f"/template-fields/{f['id']}", json={"required": False}))
    assert _ok(client.put(f"/template-fields/{f['id']}", json={"loco_models": ["WAP-7"]}))["loco_models"] == ["WAP7"]
    assert _code(client.put(f"/template-fields/{f['id']}", json={"required": True}), 400) \
        == "CONFIGURATION_NOT_SUPPORTED_BY_INSTALLED_CLIENTS"


def test_an_existing_required_scoped_row_stays_editable_for_other_attributes(env):
    db = env["db"]
    _field(db, 13191, MAJOR, "legacy_scoped", "Legacy scoped", "text", 10, loco_models=["WAG5"])  # required=True
    db.commit()
    # The Dashboard re-sends required (unchanged) with every save.
    body = _ok(_as(env, "Admin").put("/template-fields/13191", json={"help_text": "kept", "required": True}))
    assert body["help_text"] == "kept"


def test_existing_bounds_stay_inclusive(env):
    field = _get(env, TemplateField, READING)
    assert validation_service.validate_checksheet_values([field], {READING: "80.03"})[READING].status == "PASS"


def test_17_changing_an_answered_standard_or_unit_keeps_the_original_for_history(env):
    client = _as(env, "Admin")
    assert _code(client.put(f"/template-fields/{READING}", json={"unit": "in"}), 409) == "FIELD_REVISION_REQUIRED"
    # A heading's standard is inherited by its answered child, so it is protected the same way.
    assert _code(client.put(f"/template-fields/{HEADING}", json={"standard_value": "80.00-80.05 mm"}), 409) \
        == "FIELD_REVISION_REQUIRED"
    new_heading = _ok(client.post(f"/template-fields/{HEADING}/revise", json={"standard_value": "80.00-80.05 mm"}))
    old_heading = _get(env, TemplateField, HEADING)
    assert old_heading.standard_value == "80.00-80.03 mm" and old_heading.is_deleted
    child = _get(env, TemplateField, READING)
    assert child.parent_field_id == new_heading["id"] and child.effective_standard_value() == "80.00-80.05 mm"
    # Presentation edits stay in place on answered fields.
    assert _ok(client.put(f"/template-fields/{READING}", json={"help_text": "Measure at 20 C", "required": False}))["id"] == READING


# =========================================================================== 18-19 groups/scope ==

def test_18_headings_group_checkpoints_and_clone(env):
    group = _new_field(env, MAJOR, "carbon", "group", label="Carbon strip")
    child = _new_field(env, MAJOR, "carbon_thk", "number", label="Thickness", parent_field_id=group["id"], unit="mm")
    clone = _ok(_as(env, "Admin").post(f"/template-fields/{child['id']}/clone", json={"field_key": "carbon_thk_2"}))
    assert clone["parent_field_id"] == group["id"] and clone["unit"] == "mm" and clone["field_label"].endswith("(copy)")
    assert _ok(_as(env, "Admin").put(f"/template-fields/{group['id']}", json={"field_label": "Carbon strips"}))["field_label"] \
        == "Carbon strips"


def test_19_model_scope_and_minor_schedule_are_configurable(env):
    client = _as(env, "Admin")
    body = _ok(client.put(f"/template-fields/{REMARK}", json={"loco_models": ["wap-7", "WAG-9"]}))
    assert body["loco_models"] == ["WAP7", "WAG9"]
    assert _ok(client.put(f"/template-fields/{REMARK}", json={"loco_models": None}))["loco_models"] is None
    body = _ok(client.put(f"/template-fields/{MINOR * 100 + 2}", json={"schedule_label": "IC"}))
    assert body["schedule_variants"] == ["IA0", "IC", "IC0"]


# ====================================================================== 20-22 preview/validate ==

def test_20_preview_shows_what_the_device_receives(env):
    body = _ok(_as(env, "Admin").get(f"/templates/{MINOR}/preview", params={"schedule_variant": "IA"}))
    assert [f["field_key"] for p in body["pages"] for f in p["fields"]] == ["mi_0", "mi_2"]
    assert body["validation"]["valid"] is True


def test_21_validation_blocks_publishing_an_invalid_draft(env):
    client = _as(env, "Admin")
    draft = _ok(client.post("/templates/", json={"template_code": "EMPTY", "equipment_id": 2, "technology": "3_PHASE",
                                                 "template_name": "Empty draft", "as_draft": True}))
    refused = client.post(f"/templates/{draft['id']}/publish")
    assert _code(refused, 409) == "TEMPLATE_INVALID"
    assert "no active checkpoint" in " ".join(refused.json()["detail"]["errors"])
    # A draft cannot be switched on behind publishing's back either.
    assert _code(client.put(f"/templates/{draft['id']}", json={"is_active": True}), 409) == "TEMPLATE_NOT_PUBLISHED"


def test_22_editing_a_new_version_draft_leaves_the_published_one_stable(env):
    client = _as(env, "Admin")
    v2 = _ok(client.post(f"/templates/{MAJOR}/versions"))
    assert v2["version"] == 2 and v2["status"] == "DRAFT" and v2["previous_version_id"] == MAJOR
    v2_condition = env["db"].query(TemplateField).filter_by(template_id=v2["id"], field_key="condition").one()
    _ok(client.put(f"/template-fields/{v2_condition.id}", json={"field_type": "text"}))  # unanswered copy: direct
    assert _get(env, TemplateField, CONDITION).field_type == "select"
    assert _get(env, ChecksheetTemplate, MAJOR).is_active is True
    diff = _ok(client.get(f"/templates/{MAJOR}/compare/{v2['id']}"))
    assert [c["field_key"] for c in diff["changed"]] == ["condition"] and diff["added"] == diff["removed"] == []


# ========================================================= 23-26 history, open visits, packages ==

def test_23_24_publishing_a_version_preserves_answers_approvals_and_the_signed_pdf(env):
    client, db = _as(env, "Admin"), env["db"]
    signed = env["pdf"].read_bytes()
    v2 = _ok(client.post(f"/templates/{MAJOR}/versions"))
    _ok(client.post(f"/templates/{v2['id']}/publish"))
    db.expire_all()
    old, new = db.get(ChecksheetTemplate, MAJOR), db.get(ChecksheetTemplate, v2["id"])
    assert (old.lifecycle_status, old.is_active) == ("ARCHIVED", False)
    assert (new.lifecycle_status, new.is_active) == ("PUBLISHED", True)
    header = db.get(ChecksheetHeader, ANSWERED_SHEET)
    assert header.template_id == MAJOR and header.status == "APPROVED"
    assert {v.field_id: v.field_value for v in header.values} == {READING: "80.02", CONDITION: "Not OK"}
    assert env["pdf"].read_bytes() == signed and header.pdf_path == str(env["pdf"])
    items = resolve_major_checksheet_work(db, M1, "M1-HR", "3_PHASE").equipment_items
    assert [i.template_id for i in items] == [new.id], "exactly one active version resolves - never both"


def test_25_26_an_open_visit_with_a_frozen_package_keeps_its_pinned_version(env):
    client, db = _as(env, "Admin"), env["db"]
    v2 = _ok(client.post(f"/templates/{MINOR}/versions"))
    assert _ok(client.get(f"/templates/{v2['id']}/validation"))["valid"]
    _ok(client.post(f"/templates/{v2['id']}/publish"))
    db.expire_all()
    pinned = frozen_work_package.FrozenPackage(frozen=True, requirements=(frozen_work_package.FrozenRequirement(
        requirement_id=1, workflow_stage_type="SCHEDULE_INSPECTION", template_id=MINOR, applicability_id=None,
        is_required=True, is_active=True, minor_inspection_equipment_id=114),))
    for variant in VARIANTS:
        rows = frozen_work_package.scoped_rows(db, pinned, "3_PHASE", variant, "SCHEDULE_INSPECTION")
        assert [r.template_id for r in rows] == [MINOR], f"open visit keeps v1 on {variant}"
        live = frozen_work_package.scoped_rows(db, frozen_work_package.UNFROZEN, "3_PHASE", variant, "SCHEDULE_INSPECTION")
        assert [r.template_id for r in live] == [v2["id"]], f"new work resolves exactly v2 on {variant}"


def test_versions_are_listed_with_usage(env):
    client = _as(env, "Admin")
    v2 = _ok(client.post(f"/templates/{MAJOR}/versions"))
    usage = _ok(client.get(f"/templates/{MAJOR}/usage"))
    assert usage["checksheets_by_status"] == {"APPROVED": 1}
    assert [(v["version"], v["status"]) for v in usage["versions"]] == [(1, "PUBLISHED"), (2, "DRAFT")]
    assert _code(client.post(f"/templates/{MAJOR}/versions"), 409) == "VERSION_DRAFT_EXISTS"
    assert v2["template_code"] == "T131"


def test_archive_restore_and_safe_delete(env):
    client = _as(env, "Admin")
    assert _code(client.delete(f"/templates/{MAJOR}"), 409) == "TEMPLATE_IN_USE"
    assert _ok(client.post(f"/templates/{MAJOR}/archive"))["status"] == "ARCHIVED"
    restored = _ok(client.post(f"/templates/{MAJOR}/restore"))
    assert restored["status"] == "INACTIVE", "restoring never makes a template live by itself"
    assert _ok(client.put(f"/templates/{MAJOR}", json={"is_active": True}))["status"] == "PUBLISHED"
    draft = _ok(client.post(f"/templates/{MAJOR}/duplicate", json={"template_code": "SCRATCH"}))
    _ok(client.delete(f"/templates/{draft['id']}"))
    assert _get(env, ChecksheetTemplate, draft["id"]) is None


def test_activating_a_second_template_for_the_same_work_is_refused(env):
    client = _as(env, "Admin")
    copy = _ok(client.post(f"/templates/{MAJOR}/duplicate", json={"template_code": "T131-ALT"}))
    refused = client.post(f"/templates/{copy['id']}/publish")
    assert _code(refused, 409) == "TEMPLATE_INVALID"
    assert "Another active template" in " ".join(refused.json()["detail"]["errors"])


# ========================================================================= 27-29 authorization ==

CONFIG_WRITES = [
    ("post", "/template-fields/", {"template_id": MAJOR, "field_key": "x", "field_label": "x", "field_type": "text"}),
    ("put", f"/template-fields/{REMARK}", {"help_text": "x"}),
    ("delete", f"/template-fields/{REMARK}", None),
    ("post", f"/template-fields/{REMARK}/revise", {"field_label": "x"}),
    ("post", f"/template-fields/{CONDITION}/options/retire", {"option": "OK"}),
    ("post", f"/templates/{MAJOR}/duplicate", {"template_code": "X"}),
    ("post", f"/templates/{MAJOR}/versions", None),
    ("post", f"/templates/{MAJOR}/archive", None),
    ("get", f"/templates/{MAJOR}/validation", None),
    ("post", "/equipment/", {"equipment_code": "X", "equipment_name": "X"}),
    ("post", f"/equipment/admin/{EQUIP}/deactivate", None),
    ("post", "/section-equipment-map/", {"section_id": M1, "equipment_id": 2, "technology": "3-Phase"}),
    ("delete", "/section-equipment-map/1", None),
]


@pytest.mark.parametrize("role", ["Technician", "Supervisor"])
@pytest.mark.parametrize("method,path,body", CONFIG_WRITES)
def test_27_29_configuration_is_admin_only(env, role, method, path, body):
    client = _as(env, role)
    resp = getattr(client, method)(path, json=body) if body is not None else getattr(client, method)(path)
    assert resp.status_code == 403, (role, path, resp.text)


def test_28_a_technician_cannot_create_or_edit_templates(env):
    client = _as(env, "Technician")
    assert client.post("/templates/", json={"template_code": "X", "equipment_id": 2, "technology": "3_PHASE",
                                            "template_name": "X"}).status_code == 403
    assert client.put(f"/templates/{MAJOR}", json={"template_name": "X"}).status_code == 403


def test_29_a_supervisor_keeps_template_metadata_editing_but_not_drafts(env):
    client = _as(env, "Supervisor")
    assert _ok(client.put(f"/templates/{MAJOR}", json={"description": "Supervisor note"}))["description"] == "Supervisor note"
    assert client.post("/templates/", json={"template_code": "X", "equipment_id": 2, "technology": "3_PHASE",
                                            "template_name": "X", "as_draft": True}).status_code == 403
    draft = _ok(_as(env, "Admin").post(f"/templates/{MAJOR}/duplicate", json={"template_code": "D1"}))
    assert _as(env, "Supervisor").put(f"/templates/{draft['id']}", json={"template_name": "X"}).status_code == 403
    listed = {t["id"] for t in _ok(_as(env, "Supervisor").get("/templates/"))}
    assert draft["id"] not in listed and MAJOR in listed


# ============================================================ 32-34 Minor, TB/TA, resolution ==

def test_32_minor_revision_keeps_every_variant_filled_and_provenance(env):
    client, db = _as(env, "Admin"), env["db"]
    fid = MINOR * 100
    db.add(ChecksheetHeader(id=7003, locomotive_id=1, section_id=M1, template_id=MINOR, technician_mobile="9000000003", status="APPROVED",
                            work_type="IA", schedule_family="MINOR", schedule_variant="IA", shed_visit_id=501,
                            workflow_stage_type="SCHEDULE_INSPECTION", minor_inspection_equipment_id=114))
    db.flush()
    db.add(ChecksheetValue(checksheet_id=7003, field_id=fid, field_value="OK"))
    db.commit()
    new = _ok(client.post(f"/template-fields/{fid}/revise", json={"field_label": "Check 0 (revised)"}))
    db.expire_all()
    cp = db.query(MinorInspectionCheckpoint).filter_by(template_field_id=new["id"]).one()
    assert (cp.source_serial_no, cp.source_schedule_label, cp.source_page) == ("1", "IA/IB/IC", 1)
    assert sorted(s.schedule_variant for s in cp.schedules) == sorted(VARIANTS)
    for v in VARIANTS:
        offered = [r.template_id for r in resolve_applicable_templates(
            db, technology="3_PHASE", schedule_family="MINOR", schedule_variant=v, workflow_stage_type="SCHEDULE_INSPECTION")]
        assert offered == [MINOR]
    detail = _ok(client.get(f"/templates/{MINOR}/preview", params={"schedule_variant": "IA"}))
    assert [f["id"] for p in detail["pages"] for f in p["fields"]] == [new["id"], MINOR * 100 + 2]


def test_33_a_revised_tbta_field_keeps_its_key_so_test_before_and_after_still_pair(env):
    new = _ok(_as(env, "Admin").post(f"/template-fields/{TB * 100}/revise", json={"min_value": 2.0}))
    assert new["field_key"] == "ir_value"
    db = env["db"]
    db.expire_all()
    tb_answers = {v.field.field_key: v.field_value for v in db.get(ChecksheetHeader, 7002).values}
    ta_keys = {f.field_key for f in db.query(TemplateField).filter_by(template_id=TA, is_deleted=False)}
    assert tb_answers == {"ir_value": "5.5"} and "ir_value" in ta_keys


def test_34_template_resolution_is_unchanged_without_admin_action(env):
    db = env["db"]
    for v in VARIANTS:
        for stage, tid in (("TEST_BEFORE", TB), ("TEST_AFTER", TA), ("SCHEDULE_INSPECTION", MINOR)):
            assert [r.template_id for r in resolve_applicable_templates(
                db, technology="3_PHASE", schedule_family="MINOR", schedule_variant=v, workflow_stage_type=stage)] == [tid]
    assert [i.template_id for i in resolve_major_checksheet_work(db, M1, "M1-HR", "3_PHASE").equipment_items] == [MAJOR]


def test_migration_090_is_additive_and_has_a_guarded_rollback():
    migrations = Path(__file__).resolve().parents[1] / "migrations"
    forward = (migrations / "090_admin_template_lifecycle_and_field_revisions.sql").read_text()
    rollback = (migrations / "090_rollback.sql").read_text()
    statements = [s.strip().upper() for s in forward.split(";")]
    assert not any(s.startswith(("DROP", "DELETE", "UPDATE", "TRUNCATE")) for s in statements)
    assert "DEFAULT 'PUBLISHED'" in forward and "ROLLBACK REFUSED" in rollback


def test_a_legacy_row_breaking_a_newer_rule_can_still_be_edited_when_its_definition_is_unchanged(env):
    db = env["db"]
    _field(db, 13190, MAJOR, "legacy_range", "Legacy range", "numeric_range", 9)  # no bounds: predates the rule
    db.commit()
    body = _ok(_as(env, "Admin").put("/template-fields/13190", json={
        "field_label": "Legacy range", "field_key": "legacy_range", "field_type": "numeric_range",
        "help_text": "now with help"}))
    assert body["help_text"] == "now with help"
    # 276 production number-with-limits fields have no limits; they stay fully editable and publishable.
    assert _ok(_as(env, "Admin").put("/template-fields/13190", json={"field_label": "Renamed"}))["field_label"] == "Renamed"
    report = _ok(_as(env, "Admin").get(f"/templates/{MAJOR}/validation"))
    assert report["valid"] and any("no limits" in w for w in report["warnings"])


# ================================================ open MAJOR visits keep their template version ==
# Major work resolves live (no frozen-package lookup), and Operations Dashboard matches a frozen
# requirement by (stage, template_id). Publishing v2 of a Major template must not switch an open
# visit that started, or was frozen with, v1.

def _major_visit_sheet(db, header_id, visit, template_id, status):
    db.add(ChecksheetHeader(id=header_id, locomotive_id=1, section_id=M1, equipment_id=EQUIP, template_id=template_id,
                            technician_mobile="9000000003", status=status, work_type="TOH", shed_visit_id=visit,
                            schedule_family="MAJOR", schedule_variant="TOH"))
    db.commit()


def _major_items(db, visit):
    return [(i.template_id, i.existing_checksheet_id)
            for i in resolve_major_checksheet_work(db, M1, "M1-HR", "3_PHASE", shed_visit_id=visit).equipment_items]


def test_open_major_visits_keep_the_version_they_started_or_froze(env, monkeypatch):
    client, db = _as(env, "Admin"), env["db"]
    _major_visit_sheet(db, 8101, 801, MAJOR, "DRAFT")      # started on v1, in progress
    _major_visit_sheet(db, 8104, 804, MAJOR, "APPROVED")   # finished on v1
    pinned_v1 = frozen_work_package.FrozenPackage(frozen=True, schedule_family="MAJOR", requirements=(
        frozen_work_package.FrozenRequirement(requirement_id=1, workflow_stage_type=None, template_id=MAJOR,
                                              applicability_id=None, is_required=True, is_active=True,
                                              minor_inspection_equipment_id=None, section_id=M1, equipment_id=EQUIP),))
    packages = {802: pinned_v1}
    monkeypatch.setattr(frozen_work_package, "fetch", lambda visit: packages.get(visit, frozen_work_package.UNFROZEN))

    v2 = _ok(client.post(f"/templates/{MAJOR}/versions"))
    _ok(client.post(f"/templates/{v2['id']}/publish"))
    db.expire_all()

    assert _major_items(db, 801) == [(MAJOR, 8101)], "in-progress visit resumes its v1 draft"
    assert _major_items(db, 802) == [(MAJOR, None)], "frozen visit is offered the version its package pinned"
    assert _major_items(db, 803) == [(v2["id"], None)], "a visit with nothing started or pinned gets v2"
    assert _major_items(db, 804) == [], "a requirement settled on v1 stays settled"


def test_creating_the_pinned_version_stays_allowed_and_others_are_not(env, monkeypatch):
    from app.schemas.checksheet_header import ChecksheetHeaderCreate
    from app.services.checksheet_eligibility_service import assert_major_selection_is_resolved_work

    client, db = _as(env, "Admin"), env["db"]
    pinned_v1 = frozen_work_package.FrozenPackage(frozen=True, schedule_family="MAJOR", requirements=(
        frozen_work_package.FrozenRequirement(requirement_id=1, workflow_stage_type=None, template_id=MAJOR,
                                              applicability_id=None, is_required=True, is_active=True,
                                              minor_inspection_equipment_id=None),))
    monkeypatch.setattr(frozen_work_package, "fetch",
                        lambda visit: pinned_v1 if visit == 802 else frozen_work_package.UNFROZEN)
    v2 = _ok(client.post(f"/templates/{MAJOR}/versions"))
    _ok(client.post(f"/templates/{v2['id']}/publish"))
    db.expire_all()

    def create(visit, template_id):
        return ChecksheetHeaderCreate(locomotive_id=1, section_id=M1, equipment_id=EQUIP, template_id=template_id,
                                      technician_mobile="9000000003", work_type="TOH", shed_visit_id=visit,
                                      schedule_family="MAJOR", schedule_variant="TOH", values=[])

    assert_major_selection_is_resolved_work(db, create(802, MAJOR))          # frozen on v1: allowed
    with pytest.raises(HTTPException):
        assert_major_selection_is_resolved_work(db, create(802, v2["id"]))   # would not satisfy its package
    assert_major_selection_is_resolved_work(db, create(803, v2["id"]))       # unpinned: the live version
    with pytest.raises(HTTPException):
        assert_major_selection_is_resolved_work(db, create(803, MAJOR))


def test_unversioned_templates_never_fetch_a_package(env, monkeypatch):
    calls = []
    monkeypatch.setattr(frozen_work_package, "fetch", lambda visit: calls.append(visit) or frozen_work_package.UNFROZEN)
    _major_visit_sheet(env["db"], 8105, 805, MAJOR, "DRAFT")
    assert _major_items(env["db"], 805) == [(MAJOR, 8105)]
    assert calls == [], "no extra Operations Dashboard call for ordinary (unversioned) templates"


def test_a_revision_affecting_open_checksheets_must_be_acknowledged(env):
    db, client = env["db"], _as(env, "Admin")
    db.add(ChecksheetHeader(id=7009, locomotive_id=1, section_id=M1, equipment_id=EQUIP, template_id=MAJOR,
                            technician_mobile="9000000003", status="DRAFT", work_type="TOH"))
    db.commit()
    refused = client.post(f"/template-fields/{READING}/revise", json={"unit": "in"})
    assert _code(refused, 409) == "OPEN_CHECKSHEETS_AFFECTED"
    assert refused.json()["detail"]["open_checksheet_count"] == 1
    assert _get(env, TemplateField, READING).is_deleted is False, "nothing changed"
    new = _ok(client.post(f"/template-fields/{READING}/revise", json={"unit": "in", "acknowledge_open_checksheets": True}))
    assert new["unit"] == "in"
