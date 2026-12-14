"""Checksheet Builder (migrations/108): one draft document published in one transaction.

Covers Major (new / existing / shared equipment, section-level), Minor (Test Before, Minor Inspection on an
existing and a new slot), nested headings and ordering, clone, new version (history untouched), locomotive
type rules, draft isolation, rollback, duplicate / concurrent publication, authorization (Supervisor scope,
Technician refusal) and Android-facing compatibility of what is published. Same fixture style as
tests/test_admin_customization.py: in-memory SQLite, service + API, no production anything.
"""

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import checksheet_builder as builder_api
from app.api import checksheet_template as template_api
from app.database.base import Base
from app.database.database import get_db
from app.models.activity_log import ActivityLog
from app.models.checksheet_builder_draft import ChecksheetBuilderDraft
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
from app.services import checksheet_builder_service as builder
from app.services import template_lifecycle_service as lifecycle
from app.services.checksheet_template_applicability_service import resolve_applicable_templates
from app.services.major_checksheet_work_service import resolve_major_checksheet_work

M1, M2, SHIFT = 9, 8, 18
PANTO, SHARED, INACTIVE_MAPPED = 1, 2, 3
MAJOR = 131
HEADING, READING, CONDITION = 13100, 13101, 13102
ANSWERED = 7001
SLOT = 114
ANDROID_TYPES = {"text", "number", "numeric_range", "group", "boolean", "checkbox", "select", "radio", "textarea",
                 "date", "datetime"}
# Android 1.13 data/model/TemplateField.kt: properties without a default value (decode fails if absent).
ANDROID_REQUIRED_KEYS = {"id", "template_id", "field_key", "field_label", "field_type", "display_order", "required",
                         "is_active"}


@pytest.fixture()
def env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    db.add_all([Section(id=M1, name="M1-HR", code="M1-HR"), Section(id=M2, name="M2-HR", code="M2-HR"),
                Section(id=SHIFT, name="SHIFT", code="SHIFT")])
    db.add_all([Equipment(id=PANTO, equipment_code="HRPT-1", equipment_name="HR Pantograph"),
                Equipment(id=SHARED, equipment_code="TC-1", equipment_name="Traction Converter"),
                Equipment(id=INACTIVE_MAPPED, equipment_code="OLD-1", equipment_name="Old Panel")])
    db.flush()
    db.add_all([SectionEquipmentMap(id=1, section_id=M1, equipment_id=PANTO, technology="3-Phase", is_active=True),
                SectionEquipmentMap(id=2, section_id=M2, equipment_id=SHARED, technology="3-Phase", is_active=True),
                SectionEquipmentMap(id=3, section_id=M1, equipment_id=INACTIVE_MAPPED, technology="3-Phase",
                                    is_active=False)])
    users = {
        "Admin": User(id=1, employee_id="ADM", name="Admin", mobile="9000000001", password_hash="x", role="Admin",
                      is_active=True),
        "Supervisor": User(id=2, employee_id="SUP", name="Sup", mobile="9000000002", password_hash="x",
                           role="Supervisor", is_active=True, section_id=M1),
        "Technician": User(id=3, employee_id="TEC", name="Tec", mobile="9000000003", password_hash="x",
                           role="Technician", is_active=True, section_id=M1),
    }
    db.add_all(users.values())
    db.add(Locomotive(id=1, loco_number="30001", loco_model="WAP-7", technology="3_PHASE", is_active=True))
    db.add(MinorInspectionEquipment(id=SLOT, section_id=M1, technology="3_PHASE", source_code="FB_PANEL",
                                    source_code_is_printed=False, name="FB PANEL", display_order=1, is_active=True))
    db.flush()
    # An existing Major template with an answered, approved checksheet (history that must never change).
    db.add(ChecksheetTemplate(id=MAJOR, template_code="T131", version=1, equipment_id=PANTO, technology="3_PHASE",
                              template_name="HR Pantograph", is_active=True))
    db.flush()
    for fid, key, label, ftype, order, kw in (
            (HEADING, "bearing", "Bearing seat", "group", 1, {}),
            (READING, "bearing_de", "DE", "number", 2, {"parent_field_id": HEADING, "unit": "mm", "min_value": 80.0,
                                                         "max_value": 80.03}),
            (CONDITION, "condition", "Condition", "select", 3, {"options": "OK, Not OK"})):
        db.add(TemplateField(id=fid, template_id=MAJOR, field_key=key, field_label=label, field_type=ftype,
                             display_order=order, is_active=True, required=ftype != "group", **kw))
        db.flush()
    db.add(ChecksheetHeader(id=ANSWERED, locomotive_id=1, section_id=M1, equipment_id=PANTO, template_id=MAJOR,
                            technician_mobile="9000000003", status="APPROVED", work_type="TOH"))
    db.flush()
    db.add_all([ChecksheetValue(checksheet_id=ANSWERED, field_id=READING, field_value="80.02"),
                ChecksheetValue(checksheet_id=ANSWERED, field_id=CONDITION, field_value="Not OK")])
    db.commit()

    who = {"user": users["Admin"]}

    def _admin_only():
        if who["user"].role != "Admin":
            raise HTTPException(status_code=403, detail="Admin access required")
        return who["user"]

    app = FastAPI()
    app.include_router(builder_api.router)
    app.include_router(template_api.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: who["user"]
    app.dependency_overrides[require_admin] = _admin_only
    yield {"client": TestClient(app), "db": db, "users": users, "who": who}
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


def _fields(*specs):
    out = []
    for n, spec in enumerate(specs):
        f = {"client_id": f"c{n}", "field_label": spec[0], "field_type": spec[1], "required": True}
        f.update(spec[2] if len(spec) > 2 else {})
        out.append(f)
    return out


def _major(**over):
    doc = {"basic": {"name": "Pantograph Overhaul Checks", "schedule_family": "MAJOR", "section_id": M1,
                     "technology": "3_PHASE"},
           "equipment": {"mode": "NEW", "new_code": "PANTO-NEW", "new_name": "Pantograph Base Frame"},
           "template": {"mode": "NEW"},
           "fields": _fields(("Insulator condition", "select", {"options": ["OK", "Cracked"]}),
                             ("Carbon strip thickness", "numeric_range", {"unit": "mm", "min_value": 5, "max_value": 22}),
                             ("Remarks", "textarea", {"required": False}))}
    for k, v in over.items():
        doc[k] = {**doc[k], **v} if isinstance(v, dict) else v
    return doc


def _save(env, doc, role="Admin"):
    return _ok(_as(env, role).post("/admin/checksheet-builder/drafts", json={"document": doc}))


def _publish(env, draft, role="Admin"):
    return _as(env, role).post(f"/admin/checksheet-builder/drafts/{draft['id']}/publish",
                               json={"expected_revision": draft["revision"]})


def _count(env, model, *crit):
    env["db"].expire_all()
    return env["db"].query(model).filter(*crit).count()


# ======================================================================================== Major ==

def test_major_new_equipment_publishes_equipment_mapping_template_and_fields_atomically(env):
    draft = _save(env, _major())
    body = _ok(_publish(env, draft))
    db = env["db"]
    db.expire_all()
    eq = db.query(Equipment).filter(Equipment.equipment_code == "PANTO-NEW").one()
    assert _count(env, SectionEquipmentMap, SectionEquipmentMap.equipment_id == eq.id,
                  SectionEquipmentMap.section_id == M1, SectionEquipmentMap.technology == "3-Phase") == 1
    t = db.get(ChecksheetTemplate, body["template_id"])
    assert (t.equipment_id, t.section_id, t.technology, t.lifecycle_status, t.is_active) == \
        (eq.id, None, "3_PHASE", "PUBLISHED", True)
    assert [f.display_order for f in sorted(t.fields, key=lambda f: f.display_order)] == [1, 2, 3]
    resolved = resolve_major_checksheet_work(db, M1, "M1-HR", "3_PHASE")
    assert t.id in [i.template_id for i in resolved.equipment_items], "the existing Major resolver offers it"
    assert db.get(ChecksheetBuilderDraft, draft["id"]).status == "PUBLISHED"
    actions = {a.action for a in db.query(ActivityLog)}
    assert {"EQUIPMENT_CREATED", "SECTION_EQUIPMENT_MAPPED", "TEMPLATE_PUBLISHED"} <= actions


def test_major_existing_equipment_reuses_its_mapping_and_never_duplicates_it(env):
    doc = _major(equipment={"mode": "EXISTING", "equipment_id": PANTO, "new_code": None, "new_name": None},
                 basic={"maintenance_type": "GC"})
    _ok(_publish(env, _save(env, doc)))
    assert _count(env, SectionEquipmentMap, SectionEquipmentMap.equipment_id == PANTO) == 1


def test_shared_equipment_needs_explicit_admin_confirmation_and_existing_mapping_is_untouched(env):
    doc = _major(equipment={"mode": "EXISTING", "equipment_id": SHARED})
    report = _ok(_as(env, "Admin").post("/admin/checksheet-builder/plan", json=doc))
    assert not report["valid"] and any("already mapped to M2-HR" in e for e in report["errors"])
    assert _code(_publish(env, _save(env, doc)), 409) == "BUILDER_INVALID"
    doc["equipment"]["allow_shared_mapping"] = True
    _ok(_publish(env, _save(env, doc)))
    env["db"].expire_all()
    original = env["db"].get(SectionEquipmentMap, 2)
    assert (original.section_id, original.is_active) == (M2, True), "the other section keeps its mapping"
    assert _count(env, SectionEquipmentMap, SectionEquipmentMap.equipment_id == SHARED) == 2


def test_inactive_mapping_is_never_silently_reactivated(env):
    doc = _major(equipment={"mode": "EXISTING", "equipment_id": INACTIVE_MAPPED})
    report = _ok(_as(env, "Admin").post("/admin/checksheet-builder/plan", json=doc))
    assert any("INACTIVE mapping" in e for e in report["errors"])
    env["db"].expire_all()
    assert env["db"].get(SectionEquipmentMap, 3).is_active is False


@pytest.mark.parametrize("code,name,needle", [("hrpt-1", "Something", "already used"),
                                              ("NEWCODE", "hr  pantograph", "already exists")])
def test_duplicate_equipment_is_detected_by_code_and_by_name(env, code, name, needle):
    report = _ok(_as(env, "Admin").post("/admin/checksheet-builder/plan",
                                        json=_major(equipment={"new_code": code, "new_name": name})))
    assert any(needle in e for e in report["errors"]), report["errors"]


def test_section_level_major_checksheet_has_no_equipment(env):
    body = _ok(_publish(env, _save(env, _major(equipment={"mode": "NONE"}))))
    t = env["db"].get(ChecksheetTemplate, body["template_id"])
    assert (t.equipment_id, t.section_id) == (None, M1)


# ======================================================================================== Minor ==

def test_minor_test_before_publishes_applicability_rows_resolved_by_existing_resolver(env):
    doc = {"basic": {"name": "Shift Pneumatic TB", "schedule_family": "MINOR", "minor_kind": "TEST_BEFORE",
                     "schedule_variants": ["IA", "IB"], "section_id": SHIFT, "technology": "3_PHASE"},
           "equipment": {"mode": "NONE"}, "template": {"mode": "NEW"},
           "fields": _fields(("MR pressure", "number", {"unit": "kg/cm2"}))}
    body = _ok(_publish(env, _save(env, doc)))
    rows = env["db"].query(ChecksheetTemplateApplicability).filter(
        ChecksheetTemplateApplicability.template_id == body["template_id"]).all()
    assert sorted((r.schedule_variant, r.workflow_stage_type, r.is_required) for r in rows) == \
        [("IA", "TEST_BEFORE", True), ("IB", "TEST_BEFORE", True)]
    offered = {r.template_id for r in resolve_applicable_templates(
        env["db"], technology="3_PHASE", schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE")}
    assert body["template_id"] in offered


def _inspection(**basic):
    return {"basic": {"name": "FB Panel Inspection", "schedule_family": "MINOR", "minor_kind": "INSPECTION",
                      "schedule_variants": ["IA", "IC"], "section_id": M1, "technology": "3_PHASE", **basic},
            "equipment": {"mode": "NONE", "slot_mode": "EXISTING", "slot_id": SLOT}, "template": {"mode": "NEW"},
            "fields": _fields(("Panel heading", "group", {}),
                              ("Terminal tightness", "select", {"options": ["OK", "Loose"], "schedule_label": "IA/IB/IC",
                                                                "parent_client_id": "c0"}),
                              ("Insulation", "select", {"options": ["OK", "Not OK"], "schedule_label": "IC"}))}


def test_minor_inspection_on_existing_slot_creates_checkpoints_with_runtime_schedules(env):
    body = _ok(_publish(env, _save(env, _inspection())))
    db = env["db"]
    t = db.get(ChecksheetTemplate, body["template_id"])
    assert t.minor_inspection_equipment_id == SLOT and t.section_id == M1
    cps = db.query(MinorInspectionCheckpoint).filter(MinorInspectionCheckpoint.template_id == t.id).all()
    sched = {cp.template_field_id: sorted(s.schedule_variant for s in db.query(MinorInspectionCheckpointSchedule)
                                          .filter(MinorInspectionCheckpointSchedule.checkpoint_id == cp.id)) for cp in cps}
    labels = {db.get(TemplateField, fid).field_label: v for fid, v in sched.items()}
    assert labels["Terminal tightness"] == ["IA", "IA0", "IB", "IC", "IC0"]
    assert labels["Insulation"] == ["IA0", "IC", "IC0"]
    assert labels["Panel heading"] == labels["Terminal tightness"], "a heading is scheduled wherever its checkpoints are"
    assert all(cp.source_page is None for cp in cps), "manual checkpoints carry no printed provenance"


def test_minor_inspection_on_new_slot_with_locomotive_types(env):
    doc = _inspection(loco_models=["WAP-7", "WAG9HC"])
    doc["equipment"] = {"slot_mode": "NEW", "new_slot_name": "Roof Bar", "new_slot_code": "ROOF_BAR"}
    body = _ok(_publish(env, _save(env, doc)))
    slot = env["db"].query(MinorInspectionEquipment).filter(MinorInspectionEquipment.source_code == "ROOF_BAR").one()
    assert slot.loco_models == ["WAP7", "WAG9HC"]
    assert env["db"].get(ChecksheetTemplate, body["template_id"]).minor_inspection_equipment_id == slot.id


def test_minor_inspection_schedule_with_no_checkpoint_is_refused(env):
    doc = _inspection()
    doc["basic"]["schedule_variants"] = ["IB"]
    doc["fields"] = doc["fields"][:1] + [{**doc["fields"][2]}]  # only an IC checkpoint
    report = _ok(_as(env, "Admin").post("/admin/checksheet-builder/plan", json=doc))
    assert any("No checkpoint applies to IB" in e for e in report["errors"])


# ============================================================================== fields, order ==

def test_nested_headings_are_ordered_parent_first_and_children_contiguous(env):
    fields = _fields(("Top", "text"), ("Group B", "group"), ("Inner", "group", {"parent_client_id": "c1"}),
                     ("Leaf 1", "number", {"parent_client_id": "c2"}), ("Group B child", "text", {"parent_client_id": "c1"}))
    fields = [fields[3], fields[0], fields[4], fields[1], fields[2]]  # scrambled document order
    body = _ok(_publish(env, _save(env, _major(fields=fields))))
    rows = sorted(env["db"].get(ChecksheetTemplate, body["template_id"]).fields, key=lambda f: f.display_order)
    labels = [r.field_label for r in rows]
    assert labels.index("Group B") < labels.index("Inner") < labels.index("Leaf 1")
    by_label = {r.field_label: r for r in rows}
    assert by_label["Leaf 1"].parent_field_id == by_label["Inner"].id
    assert by_label["Inner"].parent_field_id == by_label["Group B"].id
    assert [r.display_order for r in rows] == list(range(1, 6))


def test_duplicate_keys_unsupported_types_and_bad_options_are_refused(env):
    fields = _fields(("A", "text", {"field_key": "k"}), ("B", "text", {"field_key": "k"}), ("C", "signature"),
                     ("D", "select", {"options": ["Only one"]}), ("E", "select", {"options": ["a,b", "c"]}))
    errors = _ok(_as(env, "Admin").post("/admin/checksheet-builder/plan", json=_major(fields=fields)))["errors"]
    assert any("repeated: k" in e for e in errors)
    assert any("'signature' is not supported" in e for e in errors)
    assert any("at least two different options" in e for e in errors)
    assert any("cannot contain a comma" in e for e in errors)


def test_locomotive_type_rules_follow_installed_android_capabilities(env):
    ok = _fields(("Model-specific note", "text", {"required": False, "loco_models": ["WAP7"]}), ("Common", "text"))
    assert _ok(_as(env, "Admin").post("/admin/checksheet-builder/plan", json=_major(fields=ok)))["valid"]
    bad = _fields(("Model-specific required", "text", {"required": True, "loco_models": ["WAP7"]}))
    errors = _ok(_as(env, "Admin").post("/admin/checksheet-builder/plan", json=_major(fields=bad)))["errors"]
    assert any("REQUIRED field cannot be limited" in e for e in errors)


def test_compatibility_notes_for_android_semantics(env):
    fields = _fields(("A", "radio", {"options": ["Y", "N"]}), ("B", "datetime"), ("C", "text", {"default_value": "x"}))
    notes = _ok(_as(env, "Admin").post("/admin/checksheet-builder/plan", json=_major(fields=fields)))["compatibility"]
    assert any("dropdown" in n for n in notes) and any("date only" in n for n in notes) \
        and any("does not pre-fill" in n for n in notes)


def test_plain_number_limits_are_flagged_because_android_1_13_does_not_check_them(env):
    fields = _fields(("Volts", "number", {"min_value": 0, "max_value": 1000}),
                     ("Megger", "numeric_range", {"min_value": 1, "max_value": 100}), ("Count", "number"))
    notes = _ok(_as(env, "Admin").post("/admin/checksheet-builder/plan", json=_major(fields=fields)))["compatibility"]
    flagged = [n for n in notes if "does not check the limits" in n]
    assert len(flagged) == 1 and flagged[0].startswith("Volts")


# ======================================================================== clone and versions ==

def test_clone_copies_fields_into_a_new_template_and_leaves_the_source_untouched(env):
    doc = _ok(_as(env, "Admin").get(f"/admin/checksheet-builder/templates/{MAJOR}/document", params={"mode": "CLONE"}))
    assert all(f["source_field_id"] is None for f in doc["fields"])
    doc["equipment"] = {"mode": "NEW", "new_code": "HRPT-2", "new_name": "HR Pantograph Spare"}
    doc["basic"]["section_id"] = M1
    body = _ok(_publish(env, _save(env, doc)))
    clone = env["db"].get(ChecksheetTemplate, body["template_id"])
    assert clone.template_code != "T131" and len(clone.fields) == 3
    src = env["db"].get(ChecksheetTemplate, MAJOR)
    assert (src.is_active, src.lifecycle_status, len(src.fields)) == (True, "PUBLISHED", 3)


def test_new_version_archives_predecessor_and_keeps_history_on_the_old_rows(env):
    doc = _ok(_as(env, "Admin").get(f"/admin/checksheet-builder/templates/{MAJOR}/document", params={"mode": "NEW_VERSION"}))
    doc["basic"]["section_id"] = M1
    doc["fields"] = [f for f in doc["fields"] if f["field_key"] != "condition"]          # retire one
    for f in doc["fields"]:
        if f["field_key"] == "bearing_de":
            f["max_value"] = 80.05                                                     # edit one
    doc["fields"].append({"client_id": "n1", "field_label": "Torque", "field_type": "number", "required": True})
    body = _ok(_publish(env, _save(env, doc)))
    db = env["db"]
    db.expire_all()
    new = db.get(ChecksheetTemplate, body["template_id"])
    old = db.get(ChecksheetTemplate, MAJOR)
    assert (new.template_code, new.version, new.previous_version_id) == ("T131", 2, MAJOR)
    assert (old.lifecycle_status, old.is_active) == ("ARCHIVED", False)
    assert db.get(TemplateField, READING).max_value == 80.03, "the answered row is never edited"
    assert db.get(TemplateField, CONDITION) is not None
    assert {v.field_value for v in db.query(ChecksheetValue).filter(ChecksheetValue.checksheet_id == ANSWERED)} == \
        {"80.02", "Not OK"}
    assert db.get(ChecksheetHeader, ANSWERED).template_id == MAJOR
    keys = {f.field_key: f for f in new.fields}
    assert "condition" not in keys and keys["bearing_de"].max_value == 80.05 and "torque" in keys


# ===================================================================== drafts and transactions ==

def test_a_draft_writes_no_configuration_row_and_is_invisible_to_resolvers(env):
    before = {m: _count(env, m) for m in (Equipment, SectionEquipmentMap, ChecksheetTemplate, TemplateField)}
    draft = _save(env, _major())
    incomplete = _save(env, {"basic": {"schedule_family": "MAJOR", "section_id": M1}})  # incomplete is allowed
    assert incomplete["status"] == "DRAFT"
    assert {m: _count(env, m) for m in before} == before
    assert [i.template_id for i in resolve_major_checksheet_work(env["db"], M1, "M1-HR", "3_PHASE").equipment_items] == [MAJOR]
    assert draft["status"] == "DRAFT"


def test_failure_mid_publish_rolls_back_everything(env, monkeypatch):
    before = {m: _count(env, m) for m in (Equipment, SectionEquipmentMap, ChecksheetTemplate, TemplateField)}
    draft = _save(env, _major())

    def boom(db, template_id):
        raise RuntimeError("simulated failure after fields were written")
    monkeypatch.setattr(lifecycle, "publish_in_transaction", boom)
    with pytest.raises(RuntimeError):
        builder.publish(env["db"], env["users"]["Admin"], draft["id"], draft["revision"])
    assert {m: _count(env, m) for m in before} == before
    assert env["db"].get(ChecksheetBuilderDraft, draft["id"]).status == "DRAFT"
    assert _count(env, ActivityLog, ActivityLog.action == "TEMPLATE_PUBLISHED") == 0


def test_repeated_publish_returns_the_first_result_and_creates_nothing_twice(env):
    draft = _save(env, _major())
    first = _ok(_publish(env, draft))
    second = _ok(_publish(env, draft))
    assert second == {"draft_id": draft["id"], "template_id": first["template_id"], "already_published": True}
    assert _count(env, Equipment, Equipment.equipment_code == "PANTO-NEW") == 1
    assert _count(env, ChecksheetTemplate, ChecksheetTemplate.equipment_id != None) == 2  # noqa: E711


def test_stale_revision_is_refused(env):
    draft = _save(env, _major())
    updated = _ok(_as(env, "Admin").put(f"/admin/checksheet-builder/drafts/{draft['id']}",
                                        json={"document": _major(basic={"name": "Renamed"}),
                                              "expected_revision": draft["revision"]}))
    assert updated["revision"] == draft["revision"] + 1
    assert _code(_publish(env, draft), 409) == "DRAFT_CHANGED"
    assert _code(_as(env, "Admin").put(f"/admin/checksheet-builder/drafts/{draft['id']}",
                                       json={"document": _major(), "expected_revision": draft["revision"]}), 409) \
        == "DRAFT_CHANGED"


def test_discarded_draft_cannot_be_published(env):
    draft = _save(env, _major())
    _ok(_as(env, "Admin").post(f"/admin/checksheet-builder/drafts/{draft['id']}/discard"))
    assert _code(_publish(env, draft), 409) == "DRAFT_CLOSED"


# =============================================================================== authorization ==

def test_supervisor_drafts_only_in_own_section_and_cannot_publish(env):
    own = _save(env, _major(equipment={"mode": "EXISTING", "equipment_id": PANTO}), role="Supervisor")
    assert _code(_as(env, "Supervisor").post("/admin/checksheet-builder/drafts",
                                             json={"document": _major(basic={"section_id": M2})}), 403) == \
        "SECTION_OUT_OF_SCOPE"
    report = _ok(_as(env, "Supervisor").get(f"/admin/checksheet-builder/drafts/{own['id']}/plan"))
    assert "Publishing (Admin only)" in report["requires_admin"]
    assert _publish(env, own, role="Supervisor").status_code == 403
    other = _save(env, _major(basic={"section_id": M2}), role="Admin")
    assert _as(env, "Supervisor").get(f"/admin/checksheet-builder/drafts/{other['id']}").status_code == 404
    assert [d["id"] for d in _ok(_as(env, "Supervisor").get("/admin/checksheet-builder/drafts"))] == [own["id"]]
    assert [s["id"] for s in _ok(_as(env, "Supervisor").get("/admin/checksheet-builder/options"))["sections"]] == [M1]


def test_supervisor_new_equipment_or_shared_mapping_is_flagged_for_admin(env):
    report = _ok(_as(env, "Supervisor").post("/admin/checksheet-builder/plan", json=_major()))
    assert "Create new equipment" in report["requires_admin"]


@pytest.mark.parametrize("method,path,body", [
    ("get", "/admin/checksheet-builder/options", None), ("get", "/admin/checksheet-builder/equipment", None),
    ("get", "/admin/checksheet-builder/templates", None), ("get", "/admin/checksheet-builder/drafts", None),
    ("post", "/admin/checksheet-builder/plan", {}), ("post", "/admin/checksheet-builder/drafts", {"document": {}}),
    ("post", "/admin/checksheet-builder/drafts/1/publish", {"expected_revision": 1}),
    ("post", "/admin/checksheet-builder/drafts/1/discard", None),
    ("post", "/admin/checksheet-builder/drafts/1/submit", {"expected_revision": 1}),
    ("post", "/admin/checksheet-builder/drafts/1/return", {"expected_revision": 1, "note": "x"})])
def test_technician_is_refused_every_builder_endpoint(env, method, path, body):
    client = _as(env, "Technician")
    resp = getattr(client, method)(path, json=body) if body is not None else getattr(client, method)(path)
    assert resp.status_code == 403


# ============================================================ Supervisor proposal + Admin review ==

def _post(env, role, draft, action, **body):
    return _as(env, role).post(f"/admin/checksheet-builder/drafts/{draft['id']}/{action}", json=body)


def test_supervisor_proposes_new_equipment_and_admin_reviews_returns_edits_and_publishes(env):
    eq_before = _count(env, Equipment)
    # 1. The Supervisor designs the whole checksheet, including NEW equipment, on one page. Nothing is created.
    draft = _save(env, _major(), role="Supervisor")
    assert draft["created_by_name"] == "Sup (Supervisor)" and draft["status"] == "DRAFT"
    report = _ok(_as(env, "Supervisor").get(f"/admin/checksheet-builder/drafts/{draft['id']}/plan"))
    assert report["valid"] and "Create new equipment" in report["requires_admin"]
    assert any(c["kind"] == "create_equipment" for c in report["changes"])
    draft = _ok(_post(env, "Supervisor", draft, "submit", expected_revision=draft["revision"]))
    assert draft["status"] == "SUBMITTED" and draft["submitted_by_name"] == "Sup (Supervisor)"
    assert _count(env, Equipment) == eq_before
    # 2. The Admin finds it by section, sees the author, and returns it with a note.
    listed = _ok(_as(env, "Admin").get("/admin/checksheet-builder/drafts", params={"section_id": M1}))
    assert [(d["id"], d["created_by_name"], d["status"]) for d in listed] == [(draft["id"], "Sup (Supervisor)", "SUBMITTED")]
    assert _ok(_as(env, "Admin").get("/admin/checksheet-builder/drafts", params={"section_id": M2})) == []
    assert _code(_post(env, "Supervisor", draft, "return", expected_revision=draft["revision"], note="x"), 403)
    returned = _ok(_post(env, "Admin", draft, "return", expected_revision=draft["revision"],
                         note="Use the drawing number in the equipment name."))
    assert returned["status"] == "RETURNED" and returned["reviewed_by_name"] == "Admin (Admin)"
    assert _code(_publish(env, returned), 409) == "DRAFT_RETURNED"
    # 3. The Supervisor corrects it (back to DRAFT) and submits again.
    fixed = _major(equipment={"new_name": "Pantograph Base Frame DRG-1234"})
    edited = _ok(_as(env, "Supervisor").put(f"/admin/checksheet-builder/drafts/{draft['id']}",
                                            json={"document": fixed, "expected_revision": returned["revision"]}))
    assert edited["status"] == "DRAFT" and edited["review_note"]  # the note stays visible until resubmitted
    resubmitted = _ok(_post(env, "Supervisor", edited, "submit", expected_revision=edited["revision"]))
    # 4. The Admin edits before publishing (state stays SUBMITTED), then publishes with an audit trail.
    fixed["fields"][2]["help_text"] = "Note any arcing marks."
    admin_edit = _ok(_as(env, "Admin").put(f"/admin/checksheet-builder/drafts/{draft['id']}",
                                           json={"document": fixed, "expected_revision": resubmitted["revision"]}))
    assert admin_edit["status"] == "SUBMITTED" and admin_edit["updated_by_name"] == "Admin (Admin)"
    assert admin_edit["created_by_name"] == "Sup (Supervisor)"
    assert _code(_publish(env, resubmitted), 409) == "DRAFT_CHANGED"  # must publish what was reviewed last
    body = _ok(_publish(env, admin_edit))
    assert _count(env, Equipment, Equipment.equipment_name == "Pantograph Base Frame DRG-1234") == 1
    log = env["db"].query(ActivityLog).filter(ActivityLog.action == "TEMPLATE_PUBLISHED",
                                               ActivityLog.entity_id == body["template_id"]).one()
    assert log.user_id == 1 and log.activity_metadata["draft_author_id"] == 2
    assert log.activity_metadata["submitted_by_id"] == 2
    actions = [a for (a,) in env["db"].query(ActivityLog.action).filter(ActivityLog.entity_type == "checksheet_builder_draft")]
    assert actions.count("BUILDER_DRAFT_SUBMITTED") == 2 and actions.count("BUILDER_DRAFT_RETURNED") == 1
    done = _ok(_as(env, "Admin").get(f"/admin/checksheet-builder/drafts/{draft['id']}"))
    assert done["status"] == "PUBLISHED" and done["published_by_name"] == "Admin (Admin)"


def test_supervisor_can_propose_sharing_equipment_and_only_admin_publishes_it(env):
    doc = _major(equipment={"mode": "EXISTING", "equipment_id": SHARED, "allow_shared_mapping": True})
    draft = _save(env, doc, role="Supervisor")
    report = _ok(_as(env, "Supervisor").get(f"/admin/checksheet-builder/drafts/{draft['id']}/plan"))
    assert report["valid"] and any(r.startswith("Share ") for r in report["requires_admin"])
    assert _count(env, SectionEquipmentMap, SectionEquipmentMap.equipment_id == SHARED,
                  SectionEquipmentMap.section_id == M1) == 0
    assert _publish(env, draft, role="Supervisor").status_code == 403


def test_supervisor_section_filter_cannot_widen_scope_and_return_needs_a_note(env):
    other = _save(env, _major(basic={"section_id": M2}), role="Admin")
    assert _ok(_as(env, "Supervisor").get("/admin/checksheet-builder/drafts", params={"section_id": M2})) == []
    assert _post(env, "Admin", other, "return", expected_revision=other["revision"], note="").status_code == 422
    assert _ok(_as(env, "Admin").get("/admin/checksheet-builder/drafts", params={"status": "DRAFT"}))[0]["id"] == other["id"]


# ========================================================================= locomotive types ==

def test_checksheet_level_locomotive_types_are_reported_as_information_only_when_not_applied(env):
    major = _ok(_as(env, "Admin").post("/admin/checksheet-builder/plan", json=_major(basic={"loco_models": ["WAP7"]})))
    assert any("for information only and are NOT applied" in w and "Major checksheet" in w for w in major["warnings"])
    tb = _ok(_as(env, "Admin").post("/admin/checksheet-builder/plan", json={
        "basic": {"name": "TB X", "schedule_family": "MINOR", "minor_kind": "TEST_BEFORE", "schedule_variants": ["IA"],
                  "section_id": M1, "technology": "3_PHASE", "loco_models": ["WAP7"]},
        "fields": _fields(("Earth fault", "boolean"))}))
    assert any("for information only" in w and "Test Before" in w for w in tb["warnings"])
    new_slot = _ok(_as(env, "Admin").post("/admin/checksheet-builder/plan", json={
        "basic": {"name": "Slot X", "schedule_family": "MINOR", "minor_kind": "INSPECTION", "schedule_variants": ["IA"],
                  "section_id": M1, "technology": "3_PHASE", "loco_models": ["WAP7"]},
        "equipment": {"slot_mode": "NEW", "new_slot_name": "Brand New Unit", "new_slot_code": "BRAND_NEW"},
        "fields": _fields(("Check", "boolean", {"schedule_label": "IA"}))}))
    assert not any("information only" in w for w in new_slot["warnings"])
    assert any("for WAP7" in c["text"] for c in new_slot["changes"])
    scoped = _ok(_as(env, "Admin").post("/admin/checksheet-builder/plan", json=_major(
        fields=_fields(("WAP7 only", "text", {"required": False, "loco_models": ["WAP7"]})))))
    assert any("Android 1.13 still shows them on every locomotive" in c for c in scoped["compatibility"])


# ========================================================================= Android compatibility ==

def test_published_template_reaches_technicians_through_the_existing_template_api(env):
    body = _ok(_publish(env, _save(env, _major())))
    detail = _ok(_as(env, "Technician").get(f"/templates/{body['template_id']}"))
    assert detail["fields"], detail
    for f in detail["fields"]:
        assert ANDROID_REQUIRED_KEYS <= set(f), f
        assert f["field_type"] in ANDROID_TYPES
    select = next(f for f in detail["fields"] if f["field_type"] == "select")
    assert select["options"] == "OK, Cracked", "comma-separated, as every renderer splits it"
    rng = next(f for f in detail["fields"] if f["field_type"] == "numeric_range")
    assert (rng["min_value"], rng["max_value"], rng["unit"]) == (5, 22, "mm")


def test_new_version_of_printed_minor_performa_keeps_provenance_and_retires_instead_of_deleting(env):
    db = env["db"]
    db.add(MinorInspectionEquipment(id=115, section_id=M1, technology="3_PHASE", source_code="VCB",
                                    source_code_is_printed=True, name="VCB", display_order=2, is_active=True))
    db.add(ChecksheetTemplate(id=340, template_code="MI-VCB", version=1, section_id=M1, minor_inspection_equipment_id=115,
                              technology="3_PHASE", template_name="VCB", is_active=True))
    db.flush()
    for n, (label, variants) in enumerate([("IA/IB/IC", ("IA", "IA0", "IB", "IC", "IC0")), ("IC", ("IA0", "IC", "IC0"))]):
        db.add(TemplateField(id=34000 + n, template_id=340, field_key=f"vcb_{n}", field_label=f"VCB check {n}",
                             field_type="select", options="OK, Not OK", display_order=n + 1, is_active=True, required=True))
        db.flush()
        cp = MinorInspectionCheckpoint(minor_inspection_equipment_id=115, template_field_id=34000 + n, template_id=340,
                                       source_serial_no=str(n + 1), source_schedule_label=label, source_page=3,
                                       display_order=n + 1, is_active=True)
        db.add(cp)
        db.flush()
        for v in variants:
            db.add(MinorInspectionCheckpointSchedule(checkpoint_id=cp.id, schedule_variant=v))
    for v in ("IA", "IA0", "IB", "IC", "IC0"):
        db.add(ChecksheetTemplateApplicability(template_id=340, schedule_family="MINOR", schedule_variant=v,
                                               workflow_stage_type="SCHEDULE_INSPECTION", is_required=True, is_active=True))
    db.commit()

    doc = _ok(_as(env, "Admin").get("/admin/checksheet-builder/templates/340/document", params={"mode": "NEW_VERSION"}))
    assert (doc["basic"]["minor_kind"], doc["equipment"]["slot_id"]) == ("INSPECTION", 115)
    assert [f["schedule_label"] for f in doc["fields"]] == ["IA/IB/IC", "IC"]
    doc["fields"] = doc["fields"][:1]                     # drop the printed IC-only checkpoint
    doc["basic"]["schedule_variants"] = ["IA", "IB"]      # and stop offering it on IC
    body = _ok(_publish(env, _save(env, doc)))
    db.expire_all()
    new = db.get(ChecksheetTemplate, body["template_id"])
    dropped = [f for f in new.fields if f.field_key == "vcb_1"]
    assert len(dropped) == 1 and dropped[0].is_active is False, "printed evidence is retired, never deleted"
    kept_cp = db.query(MinorInspectionCheckpoint).filter(MinorInspectionCheckpoint.template_id == new.id,
                                                         MinorInspectionCheckpoint.source_page == 3).count()
    assert kept_cp == 2, "provenance travels with the version"
    active = sorted(r.schedule_variant for r in db.query(ChecksheetTemplateApplicability).filter(
        ChecksheetTemplateApplicability.template_id == new.id, ChecksheetTemplateApplicability.is_active.is_(True)))
    assert active == ["IA", "IB"]
    old = db.get(ChecksheetTemplate, 340)
    assert (old.lifecycle_status, len(old.fields)) == ("ARCHIVED", 2)


def test_one_template_for_both_test_before_and_test_after(env):
    doc = {"basic": {"name": "Bogie & Under Frame TB/TA", "schedule_family": "MINOR",
                     "minor_kind": "TEST_BEFORE_AND_AFTER", "schedule_variants": ["IA", "IC"], "section_id": SHIFT,
                     "technology": "3_PHASE"},
           "equipment": {"mode": "NONE"}, "fields": _fields(("Wheel flange", "text"))}
    body = _ok(_publish(env, _save(env, doc)))
    rows = sorted((r.workflow_stage_type, r.schedule_variant) for r in env["db"].query(ChecksheetTemplateApplicability)
                  .filter(ChecksheetTemplateApplicability.template_id == body["template_id"]))
    assert rows == [("TEST_AFTER", "IA"), ("TEST_AFTER", "IC"), ("TEST_BEFORE", "IA"), ("TEST_BEFORE", "IC")]
    again = _ok(_as(env, "Admin").get(f"/admin/checksheet-builder/templates/{body['template_id']}/document",
                                      params={"mode": "NEW_VERSION"}))
    assert again["basic"]["minor_kind"] == "TEST_BEFORE_AND_AFTER"


def test_legacy_equipment_based_minor_inspection_template_is_left_to_the_existing_pages(env):
    db = env["db"]
    db.add(ChecksheetTemplate(id=322, template_code="MARKER", version=1, equipment_id=PANTO, section_id=M1,
                              technology="3_PHASE", template_name="Marker Light", is_active=True))
    db.flush()
    db.add(ChecksheetTemplateApplicability(template_id=322, schedule_family="MINOR", schedule_variant="IA",
                                           workflow_stage_type="SCHEDULE_INSPECTION", is_required=True, is_active=True))
    db.commit()
    assert _code(_as(env, "Admin").get("/admin/checksheet-builder/templates/322/document", params={"mode": "NEW_VERSION"}),
                 409) == "UNSUPPORTED_TEMPLATE_SHAPE"


def test_version_keeps_existing_model_scoped_required_rows_but_new_ones_are_refused(env):
    db = env["db"]
    db.add(TemplateField(id=13199, template_id=MAJOR, field_key="m7_point", field_label="Model point", field_type="text",
                         display_order=4, is_active=True, required=True, loco_models=["WAP7"]))
    db.add(TemplateField(id=13198, template_id=MAJOR, field_key="condition", field_label="Condition again",
                         field_type="text", display_order=5, is_active=True, required=False))
    db.commit()
    doc = _ok(_as(env, "Admin").get(f"/admin/checksheet-builder/templates/{MAJOR}/document", params={"mode": "NEW_VERSION"}))
    doc["basic"]["section_id"] = M1
    report = _ok(_as(env, "Admin").post("/admin/checksheet-builder/plan", json=doc))
    assert report["valid"], report["errors"]
    assert any("Existing fields share keys" in w for w in report["warnings"])
    doc["fields"].append({"client_id": "x", "field_label": "New scoped", "field_type": "text", "required": True,
                          "loco_models": ["WAP7"], "field_key": "condition"})
    errors = _ok(_as(env, "Admin").post("/admin/checksheet-builder/plan", json=doc))["errors"]
    assert any("REQUIRED field cannot be limited" in e for e in errors)
    assert any("repeated: condition" in e for e in errors)
