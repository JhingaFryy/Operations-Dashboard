"""Source-generated Minor Inspection templates are fully authorable by Admins.

A template whose checksheet_templates.minor_inspection_equipment_id is set was generated from an
approved performa JSON. That is provenance (`is_source_controlled`, shown as "Source-generated"), not
a lock: Admins add, edit, retype, deactivate/reactivate and archive its fields and manage its
applicability directly. Live edits change the live rows only; the printed provenance
(minor_inspection_checkpoint serial / Sch. label / page) is never rewritten, and history is kept.

Guard rails that remain:
  * source-generated templates are mutated by Admins only (other roles gain nothing);
  * a manually added Minor checkpoint carries NO source provenance and must name its runtime schedule;
  * no edit may leave a Minor requirement active on a variant with nothing to fill (409);
  * a field with saved values is archived, not deleted, and may only change type within
    text / textarea / select / radio;
  * a section holding source-generated templates still cannot be deleted.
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
from app.api import section as section_api
from app.api import template_field as field_api
from app.database.base import Base
from app.database.database import get_db
from app.models.checksheet_header import ChecksheetHeader  # noqa: F401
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
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import (
    ChecksheetFieldValue,
    ChecksheetHeaderCreate,
    ChecksheetStatus,
    ChecksheetStatusUpdate,
)
from app.security.dependencies import get_current_user, require_admin
from app.services import checksheet_template_service, minor_inspection_service
from app.services.checksheet_service import change_checksheet_status, create_checksheet, get_checksheet_detail
from app.services.source_controlled_templates import SOURCE_CONTROLLED_MINOR_TEMPLATE, is_source_controlled_template

BACKEND = Path(__file__).resolve().parents[1]
M1, SHIFT, M6 = 9, 18, 11
MINOR, MAJOR, TBTA, ADHOC = 340, 131, 179, 41
MINOR_VARIANTS = ("IA", "IA0", "IB", "IC", "IC0")
IC_SET = ("IA0", "IC", "IC0")
# Seeded MINOR rows: (serial, printed Sch., runtime variants)
ROWS = [("1", "IA/IB/IC", MINOR_VARIANTS), ("2", "IC", IC_SET), ("3", "IA/IB/IC", MINOR_VARIANTS)]
F0, F1, F2 = MINOR * 100, MINOR * 100 + 1, MINOR * 100 + 2


def _template(db, id, section_id, *, equipment_id=None, minor_equipment_id=None, technology="3_PHASE", fields=3):
    db.add(ChecksheetTemplate(id=id, template_code=f"T{id}", version=1, section_id=section_id,
                              equipment_id=equipment_id, minor_inspection_equipment_id=minor_equipment_id,
                              technology=technology, template_name=f"Template {id}", is_active=True))
    db.flush()
    for n in range(fields):
        field = TemplateField(id=id * 100 + n, template_id=id, field_key=f"f{id}_{n}", field_label=f"T{id} field {n}",
                              field_type="text", display_order=n + 1, page_number=1, is_active=True, required=True)
        db.add(field)
        db.flush()
        if minor_equipment_id is not None:
            serial, label, variants = ROWS[n]
            cp = MinorInspectionCheckpoint(minor_inspection_equipment_id=minor_equipment_id, template_field_id=field.id,
                                           template_id=id, source_serial_no=serial, source_schedule_label=label,
                                           source_page=1, display_order=n + 1, is_active=True)
            db.add(cp)
            db.flush()
            for v in variants:
                db.add(MinorInspectionCheckpointSchedule(checkpoint_id=cp.id, schedule_variant=v))
    db.commit()


@pytest.fixture()
def env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    db.add_all([Section(id=M1, name="M1-HR"), Section(id=SHIFT, name="SHIFT"), Section(id=M6, name="M6-HR")])
    db.add(Equipment(id=1, equipment_code="HRPT", equipment_name="HR Pantograph"))
    users = {
        "Admin": User(employee_id="ADM", name="Admin", mobile="9000000001", email="a@x.test", password_hash="x",
                      role="Admin", is_active=True),
        "Supervisor": User(employee_id="SUP", name="Supervisor", mobile="9000000002", email="s@x.test",
                           password_hash="x", role="Supervisor", is_active=True, section_id=M1),
        "Technician": User(employee_id="TEC", name="Technician", mobile="9000000003", email="t@x.test",
                           password_hash="x", role="Technician", is_active=True, section_id=M1),
    }
    db.add_all(users.values())
    db.add(Locomotive(id=1, loco_number="30476", loco_model="WAP-7", technology="3_PHASE", is_active=True))
    db.add(MinorInspectionEquipment(id=114, section_id=M1, technology="3_PHASE", source_code="FB_PANEL_CUBICLE",
                                    source_code_is_printed=False, name="FB PANEL/ CUBICLE", display_order=1,
                                    is_active=True))
    db.commit()
    _template(db, MINOR, M1, minor_equipment_id=114)
    for v in MINOR_VARIANTS:
        db.add(ChecksheetTemplateApplicability(template_id=MINOR, schedule_family="MINOR", schedule_variant=v,
                                               workflow_stage_type="SCHEDULE_INSPECTION", is_required=True,
                                               is_active=True))
    db.commit()
    _template(db, MAJOR, M1, equipment_id=1)
    _template(db, TBTA, SHIFT)
    _template(db, ADHOC, M6, technology="CONVENTIONAL")

    who = {"user": users["Admin"]}

    def _admin_only():
        if who["user"].role != "Admin":
            raise HTTPException(status_code=403, detail="Admin access required")
        return who["user"]

    app = FastAPI()
    for router in (template_api.router, field_api.router, section_api.router, applicability_api.router):
        app.include_router(router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: who["user"]
    app.dependency_overrides[require_admin] = _admin_only
    yield {"client": TestClient(app), "db": db, "users": users, "who": who}
    db.close()


def _as(env, role):
    env["who"]["user"] = env["users"][role]
    return env["client"]


def _field(env, field_id):
    env["db"].expire_all()
    return env["db"].get(TemplateField, field_id)


def _checkpoint(env, field_id):
    env["db"].expire_all()
    return env["db"].query(MinorInspectionCheckpoint).filter_by(template_field_id=field_id).one_or_none()


def _rendered(env, variant):
    detail = checksheet_template_service.get_template_detail(env["db"], MINOR, schedule_variant=variant)
    return [f["id"] for f in detail["fields"]]


def _count(env, variant):
    env["db"].expire_all()
    return minor_inspection_service.result_checkpoint_count(env["db"], MINOR, variant)


def _payload(template_id, **over):
    payload = {"template_id": template_id, "field_key": "manual_1", "field_label": "Manually added check",
               "field_type": "text", "display_order": 10, "required": True, "page_number": 1}
    payload.update(over)
    return payload


def _ok(resp):
    assert resp.status_code == 200, resp.text
    return resp.json()


def _code(resp, status_code, code):
    assert resp.status_code == status_code, resp.text
    assert resp.json()["detail"]["code"] == code
    assert resp.json()["detail"]["code"] != SOURCE_CONTROLLED_MINOR_TEMPLATE


def _submit(env, variant, visit, values):
    tech = env["users"]["Technician"]
    created = create_checksheet(env["db"], ChecksheetHeaderCreate(
        locomotive_id=1, section_id=M1, template_id=MINOR, work_type=variant, shed_visit_id=visit,
        values=[ChecksheetFieldValue(field_id=f, value=v) for f, v in values.items()], schedule_family="MINOR",
        schedule_variant=variant, workflow_stage_type="SCHEDULE_INSPECTION"), tech)
    change_checksheet_status(env["db"], created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), tech)
    return created["id"]


# ============================================================== 1 / 14: provenance, not a lock ==

def test_01_generated_template_stays_marked_source_generated(env):
    db = env["db"]
    assert is_source_controlled_template(db.get(ChecksheetTemplate, MINOR)) is True
    for other in (MAJOR, TBTA, ADHOC):
        assert is_source_controlled_template(db.get(ChecksheetTemplate, other)) is False
    rows = {t["id"]: t for t in _ok(_as(env, "Admin").get("/templates/"))}
    assert rows[MINOR]["is_source_controlled"] is True and rows[ADHOC]["is_source_controlled"] is False


def test_14_field_list_returns_the_flag_and_untouched_provenance(env):
    fields = {f["id"]: f for f in _ok(_as(env, "Admin").get(f"/template-fields/{MINOR}"))}
    assert all(f["is_source_controlled"] for f in fields.values())
    assert (fields[F1]["source_serial_no"], fields[F1]["source_schedule_label"], fields[F1]["source_page"]) == ("2", "IC", 1)
    assert fields[F1]["schedule_variants"] == list(IC_SET) and fields[F1]["runtime_schedule_label"] == "IC"
    assert fields[F1]["is_manually_added"] is False and fields[F1]["has_checksheet_values"] is False


@pytest.mark.parametrize("migration", sorted(p.name for p in (BACKEND / "migrations").glob("*_seed_*minor_inspection.sql")))
def test_every_minor_seed_marks_its_templates_source_generated(migration):
    body = (BACKEND / "migrations" / migration).read_text()
    insert = body[body.index("INSERT INTO checksheet_templates"):]
    insert = insert[:insert.index(";")]
    assert "minor_inspection_equipment_id" in insert and "e.id" in insert, migration


# ======================================================================== field content edits ==

def test_02_admin_edits_a_label_and_provenance_is_not_rewritten(env):
    body = _ok(_as(env, "Admin").put(f"/template-fields/{F0}", json={"field_label": "Reworded live", "display_order": 7,
                                                                      "page_number": 2, "unit": "mm",
                                                                      "default_value": "OK", "required": False}))
    assert (body["field_label"], body["display_order"], body["page_number"], body["unit"], body["default_value"],
            body["required"]) == ("Reworded live", 7, 2, "mm", "OK", False)
    cp = _checkpoint(env, F0)
    assert (cp.source_serial_no, cp.source_schedule_label, cp.source_page, cp.display_order) == ("1", "IA/IB/IC", 1, 1)


def test_03_text_to_select_with_options(env):
    body = _ok(_as(env, "Admin").put(f"/template-fields/{F0}", json={"field_type": "select",
                                                                      "options": " Normal ,Abnormal "}))
    assert body["field_type"] == "select" and body["options"] == "Normal, Abnormal"   # the 041 representation
    assert _checkpoint(env, F0).source_schedule_label == "IA/IB/IC"


def test_04_select_to_text_drops_stale_options(env):
    client = _as(env, "Admin")
    _ok(client.put(f"/template-fields/{F0}", json={"field_type": "select", "options": "Normal, Abnormal",
                                                   "standard_value": "Normal"}))
    body = _ok(client.put(f"/template-fields/{F0}", json={"field_type": "text"}))
    assert body["field_type"] == "text" and body["options"] is None
    assert body["standard_value"] == "Normal"                                  # generic metadata kept


def test_05_to_08_options_add_remove_rename_reorder(env):
    client = _as(env, "Admin")
    _ok(client.put(f"/template-fields/{F0}", json={"field_type": "select", "options": "Normal, Abnormal"}))
    steps = [("Normal, Abnormal, Not Checked", "add"), ("Normal, Not Checked", "remove"),
             ("Found Normal, Not Checked", "rename"), ("Not Checked, Found Normal", "reorder")]
    for options, _step in steps:
        assert _ok(client.put(f"/template-fields/{F0}", json={"options": options}))["options"] == options


@pytest.mark.parametrize("options", [None, "", "Only one", "Same, Same"])
def test_10_a_select_never_saves_without_a_valid_option_list(env, options):
    resp = _as(env, "Admin").put(f"/template-fields/{F0}", json={"field_type": "select", "options": options})
    assert resp.status_code == 400, resp.text
    assert _field(env, F0).field_type == "text"


def test_10_ordinary_validation_still_applies(env):
    client = _as(env, "Admin")
    assert client.post("/template-fields/", json=_payload(ADHOC, field_type="bogus")).status_code == 422
    resp = client.post("/template-fields/", json=_payload(ADHOC, parent_field_id=F0))
    assert resp.status_code == 400                                             # parent from another template
    resp = client.post("/admin/checksheet-applicability/", json={
        "template_id": MINOR, "schedule_family": "MINOR", "schedule_variant": "IA",
        "workflow_stage_type": "SCHEDULE_INSPECTION", "is_required": True})
    assert resp.status_code == 400                                             # duplicate mapping


# ===================================================================== deactivate / reactivate ==

def test_09_11_12_deactivate_hides_and_uncounts_then_reactivate_restores(env):
    client = _as(env, "Admin")
    assert F0 in _rendered(env, "IA") and _count(env, "IA") == 2

    _ok(client.put(f"/template-fields/{F0}", json={"is_active": False}))
    assert F0 not in _rendered(env, "IA")                                      # 10: does not render
    assert _count(env, "IA") == 1 and _count(env, "IC") == 2                   # 11: not actionable
    assert _checkpoint(env, F0).is_active                                      # provenance untouched

    _ok(client.put(f"/template-fields/{F0}", json={"is_active": True}))
    assert F0 in _rendered(env, "IA") and _count(env, "IA") == 2               # 12: reactivated


def test_an_older_draft_value_for_a_deactivated_field_is_not_a_schedule_violation(env):
    _ok(_as(env, "Admin").put(f"/template-fields/{F0}", json={"is_active": False}))
    # A deactivated but still-scheduled checkpoint is not a schedule violation: nothing is dropped.
    assert minor_inspection_service.ensure_values_within_scope(env["db"], MINOR, "IA", [F0, F2]) == set()
    # An IC-only checkpoint is outside an IA visit's schedule, so its value is dropped instead of
    # being stored. It is reported to the caller, which persists everything except these ids and
    # logs the drop - see tests/test_out_of_schedule_values.py.
    assert minor_inspection_service.ensure_values_within_scope(env["db"], MINOR, "IA", [F1]) == {F1}


# ============================================================================ manual checkpoints ==

def test_13_to_16_manual_checkpoint_has_no_provenance_and_its_chosen_schedule(env):
    body = _ok(_as(env, "Admin").post("/template-fields/", json=_payload(MINOR, schedule_label="IC")))
    new_id = body["id"]
    cp = _checkpoint(env, new_id)
    assert (cp.source_serial_no, cp.source_schedule_label, cp.source_page) == (None, None, None)       # 14
    assert sorted(cp.schedule_variants) == sorted(IC_SET)                                               # 15
    assert body["is_manually_added"] is True and body["is_source_controlled"] is True
    assert body["runtime_schedule_label"] == "IC" and body["source_schedule_label"] is None
    for v in MINOR_VARIANTS:                                                                            # 16
        assert (new_id in _rendered(env, v)) is (v in IC_SET), v
    assert _count(env, "IC") == 4 and _count(env, "IA") == 2


def test_15_a_manual_minor_checkpoint_must_name_its_schedule(env):
    before = env["db"].query(TemplateField).filter_by(template_id=MINOR).count()
    for label in (None, "", "IX", "Monthly"):
        resp = _as(env, "Admin").post("/template-fields/", json=_payload(MINOR, schedule_label=label))
        assert resp.status_code == 400 and resp.json()["detail"]["code"] == "MINOR_SCHEDULE_REQUIRED", resp.text
    env["db"].expire_all()
    assert env["db"].query(TemplateField).filter_by(template_id=MINOR).count() == before


def test_15_all_variant_schedule_is_only_by_explicit_choice(env):
    body = _ok(_as(env, "Admin").post("/template-fields/", json=_payload(MINOR, schedule_label="IA/IB/IC")))
    assert sorted(_checkpoint(env, body["id"]).schedule_variants) == sorted(MINOR_VARIANTS)


def test_runtime_schedule_of_a_generated_row_can_change_without_rewriting_its_printed_label(env):
    _ok(_as(env, "Admin").put(f"/template-fields/{F2}", json={"schedule_label": "IC"}))
    cp = _checkpoint(env, F2)
    assert sorted(cp.schedule_variants) == sorted(IC_SET) and cp.source_schedule_label == "IA/IB/IC"


def test_a_schedule_is_refused_on_a_non_minor_template(env):
    assert _as(env, "Admin").post("/template-fields/", json=_payload(ADHOC, schedule_label="IC")).status_code == 400


# ============================================================================ delete vs archive ==

def test_deleting_a_generated_row_archives_it_and_keeps_its_provenance(env):
    body = _ok(_as(env, "Admin").delete(f"/template-fields/{F2}"))
    assert body["archived"] is True
    field = _field(env, F2)
    assert field is not None and field.is_deleted and not field.is_active
    assert _checkpoint(env, F2).source_serial_no == "3"
    assert F2 not in _rendered(env, "IA")


def test_deleting_an_unused_manual_checkpoint_removes_it_outright(env):
    client = _as(env, "Admin")
    new_id = _ok(client.post("/template-fields/", json=_payload(MINOR, schedule_label="IA/IB/IC")))["id"]
    assert _ok(client.delete(f"/template-fields/{new_id}"))["archived"] is False
    assert _field(env, new_id) is None and _checkpoint(env, new_id) is None


def test_17_19_submitted_values_survive_deactivation_and_archive(env):
    checksheet_id = _submit(env, "IC", 9001, {F0: "Done", F1: "Done", F2: "Done"})
    client = _as(env, "Admin")

    _ok(client.put(f"/template-fields/{F1}", json={"is_active": False}))
    assert _ok(client.delete(f"/template-fields/{F2}"))["archived"] is True    # has values -> archive

    env["db"].expire_all()
    assert env["db"].query(ChecksheetValue).filter_by(checksheet_id=checksheet_id).count() == 3
    detail = get_checksheet_detail(env["db"], checksheet_id, env["users"]["Admin"])
    shown = {v["field_id"]: v["field_value"] for v in detail["values"]}
    assert shown == {F0: "Done", F1: "Done", F2: "Done"}                       # history still readable
    assert _field(env, F2) is not None                                         # never hard-deleted


def test_18_type_change_with_saved_values_stays_inside_the_text_family(env):
    _submit(env, "IA", 9002, {F0: "Done", F2: "Done"})
    client = _as(env, "Admin")

    assert _ok(client.put(f"/template-fields/{F0}", json={"field_type": "select", "options": "Done, Not Done"}))
    assert _ok(client.put(f"/template-fields/{F0}", json={"field_type": "textarea"}))
    # migrations/090: outside the text family an answered field changes type only through a revision
    # (POST /template-fields/{id}/revise), which archives it with its answers - never in place.
    for blocked in ("number", "date", "boolean", "group"):
        _code(client.put(f"/template-fields/{F2}", json={"field_type": blocked}), 409, "FIELD_REVISION_REQUIRED")
    assert _field(env, F2).field_type == "text"
    env["db"].expire_all()
    assert env["db"].query(ChecksheetValue).filter_by(field_id=F0).one().field_value == "Done"


def test_18_type_change_without_values_follows_normal_validation(env):
    body = _ok(_as(env, "Admin").put(f"/template-fields/{F2}", json={"field_type": "number"}))
    assert body["field_type"] == "number"


# ========================================================================= empty requirements ==

def test_20_a_field_edit_cannot_empty_a_minor_requirement(env):
    client = _as(env, "Admin")
    _ok(client.put(f"/template-fields/{F0}", json={"is_active": False}))
    # F2 is now the only IA / IB result: deactivating, archiving, heading-ifying or narrowing it would
    # leave IA and IB with nothing to fill.
    _code(client.put(f"/template-fields/{F2}", json={"is_active": False}), 409, "EMPTY_MINOR_REQUIREMENT")
    _code(client.put(f"/template-fields/{F2}", json={"field_type": "group"}), 409, "EMPTY_MINOR_REQUIREMENT")
    _code(client.put(f"/template-fields/{F2}", json={"schedule_label": "IC"}), 409, "EMPTY_MINOR_REQUIREMENT")
    _code(client.delete(f"/template-fields/{F2}"), 409, "EMPTY_MINOR_REQUIREMENT")
    field = _field(env, F2)
    assert field.is_active and not field.is_deleted and field.field_type == "text"
    assert sorted(_checkpoint(env, F2).schedule_variants) == sorted(MINOR_VARIANTS)


def test_20_applicability_cannot_be_activated_where_nothing_applies(env):
    client = _as(env, "Admin")
    _ok(client.put(f"/template-fields/{F0}", json={"schedule_label": "IC"}))
    rows = {r.schedule_variant: r for r in env["db"].query(ChecksheetTemplateApplicability).filter_by(template_id=MINOR)}
    # Retire IA, narrow the last IA row, then try to bring IA back: refused.
    _ok(client.delete(f"/admin/checksheet-applicability/{rows['IA'].id}"))
    _ok(client.delete(f"/admin/checksheet-applicability/{rows['IB'].id}"))
    _ok(client.put(f"/template-fields/{F2}", json={"schedule_label": "IC"}))
    _code(client.put(f"/admin/checksheet-applicability/{rows['IA'].id}", json={"is_active": True}), 409,
          "EMPTY_MINOR_REQUIREMENT")
    env["db"].expire_all()
    assert env["db"].get(ChecksheetTemplateApplicability, rows["IA"].id).is_active is False


def test_06_07_08_admin_manages_generated_applicability(env):
    client = _as(env, "Admin")
    rows = {r.schedule_variant: r for r in env["db"].query(ChecksheetTemplateApplicability).filter_by(template_id=MINOR)}

    assert _ok(client.put(f"/admin/checksheet-applicability/{rows['IB'].id}", json={"is_required": False}))["is_required"] is False
    assert _ok(client.delete(f"/admin/checksheet-applicability/{rows['IB'].id}"))["is_active"] is False
    created = _ok(client.post("/admin/checksheet-applicability/", json={
        "template_id": MINOR, "schedule_family": "MINOR", "schedule_variant": "IC",
        "workflow_stage_type": "TEST_BEFORE", "is_required": True}))
    assert created["template_id"] == MINOR


def test_a_minor_template_only_maps_to_minor_schedules(env):
    resp = _as(env, "Admin").post("/admin/checksheet-applicability/", json={
        "template_id": MINOR, "schedule_family": "MAJOR", "schedule_variant": "IOH",
        "workflow_stage_type": "SCHEDULE_INSPECTION", "is_required": True})
    assert resp.status_code in (400, 422), resp.text


# ============================================================================ template metadata ==

def test_05_admin_edits_template_metadata(env):
    body = _ok(_as(env, "Admin").put(f"/templates/{MINOR}", json={"template_name": "Renamed live",
                                                                  "description": "live", "is_active": False}))
    assert body["template_name"] == "Renamed live" and body["is_active"] is False
    assert body["is_source_controlled"] is True


def test_a_generated_template_cannot_be_rehomed_or_hard_deleted(env):
    client = _as(env, "Admin")
    _code(client.put(f"/templates/{MINOR}", json={"technology": "CONVENTIONAL"}), 400, "MINOR_TEMPLATE_RELATIONSHIP")
    _code(client.put(f"/templates/{MINOR}", json={"section_id": M6}), 400, "MINOR_TEMPLATE_RELATIONSHIP")
    _code(client.delete(f"/templates/{MINOR}"), 409, "TEMPLATE_HAS_SOURCE_PROVENANCE")
    env["db"].expire_all()
    assert env["db"].get(ChecksheetTemplate, MINOR) is not None


# ============================================================================= role safety (21) ==

@pytest.mark.parametrize("role", ["Supervisor", "Technician"])
def test_21_non_admins_cannot_mutate_a_source_generated_template(env, role):
    client = _as(env, role)
    row = env["db"].query(ChecksheetTemplateApplicability).filter_by(template_id=MINOR).first()
    for resp in (client.post("/template-fields/", json=_payload(MINOR, schedule_label="IC")),
                 client.put(f"/template-fields/{F0}", json={"field_label": "x"}),
                 client.delete(f"/template-fields/{F0}"),
                 client.put(f"/templates/{MINOR}", json={"template_name": "x"}),
                 client.delete(f"/templates/{MINOR}"),
                 client.put(f"/admin/checksheet-applicability/{row.id}", json={"is_required": False}),
                 client.delete(f"/admin/checksheet-applicability/{row.id}")):
        assert resp.status_code == 403, resp.text
    assert _field(env, F0).field_label == f"T{MINOR} field 0"


@pytest.mark.parametrize("role", ["Supervisor", "Technician"])
def test_9_non_admins_cannot_edit_fields_of_any_template(env, role):
    """migrations/090 Admin customization: field configuration is Admin-only on EVERY template. Until
    then the field endpoints admitted any signed-in non-planning account for non-Minor templates,
    although the Dashboard only ever showed Template Fields to Admins."""
    assert _as(env, role).put(f"/template-fields/{ADHOC * 100}", json={"field_label": "same as before"}).status_code == 403


# =============================================================================== section delete ==

def test_22_section_delete_protection_remains(env):
    resp = _as(env, "Admin").delete(f"/sections/{M1}")
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == SOURCE_CONTROLLED_MINOR_TEMPLATE
    env["db"].expire_all()
    assert env["db"].get(Section, M1) is not None


def test_22_a_section_without_generated_templates_is_not_blocked_by_that_rule(env):
    resp = _as(env, "Admin").delete(f"/sections/{M6}")
    if resp.status_code == 409:
        assert resp.json()["detail"].get("code") != SOURCE_CONTROLLED_MINOR_TEMPLATE


# ======================================================================= Major / ad-hoc (12/13) ==

@pytest.mark.parametrize("template_id", [MAJOR, TBTA, ADHOC])
def test_23_major_tbta_and_adhoc_templates_remain_editable(env, template_id):
    client = _as(env, "Admin")
    new_id = _ok(client.post("/template-fields/", json=_payload(template_id, field_key="extra")))["id"]
    assert _ok(client.put(f"/template-fields/{new_id}", json={"field_label": "Edited"}))["field_label"] == "Edited"
    assert _ok(client.put(f"/templates/{template_id}", json={"template_name": "Renamed"}))["template_name"] == "Renamed"
    assert _ok(client.delete(f"/template-fields/{new_id}"))["archived"] is False
    created = _ok(client.post("/template-fields/", json=_payload(template_id, field_key="ok")))
    assert created["is_source_controlled"] is False and created["is_manually_added"] is False


# ========================================================== 2-8 / 15: no 409 for normal Admin CRUD ==

def test_15_no_source_controlled_refusal_for_normal_admin_crud(env):
    client = _as(env, "Admin")
    new_id = _ok(client.post("/template-fields/", json=_payload(MINOR, schedule_label="IA/IB/IC")))["id"]
    _ok(client.put(f"/template-fields/{new_id}", json={"field_label": "edited"}))
    _ok(client.delete(f"/template-fields/{new_id}"))
    _ok(client.put(f"/templates/{MINOR}", json={"template_name": "edited"}))
    row = env["db"].query(ChecksheetTemplateApplicability).filter_by(template_id=MINOR).first()
    _ok(client.put(f"/admin/checksheet-applicability/{row.id}", json={"is_required": True}))
