"""M4-HR Major schedule split: model-exclusive equipment (WAP-5 isolation) and frozen Major packages.

Production shape (backup 2026-11-20): M4-HR's 3-Phase group holds the WAG9HC set as bare codes
(WM, BF-1, WC ...) and the WAP-7 set as "_P7" codes; WAP-5 resolves the bare set. The split
replaces eight combined checksheets per model by 32 split ones:

  * WAG9HC  -> new "_G9" equipment (model-exclusive, decision 1b: WAP-5 must not receive them);
  * WAP-7   -> new "_P7" equipment;
  * WAP-5   -> "_P5" copies of the original combined equipment/templates (identical content);
  * cutover -> the old combined mappings are switched off, the new ones on, in one transaction.

Decision 2a: a Major visit with a frozen work package keeps exactly its packaged requirements, so
the open visits (old combined templates) are never switched to the split ones, while new visits
resolve the split ones. These tests rebuild that shape with one combined checksheet (Wheel
Measurement) split into two, plus unchanged neighbours, a Conventional group and another section.
"""

from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability  # noqa: F401
from app.models.checksheet_value import ChecksheetValue
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
import app.models.minor_inspection_signoff  # noqa: F401  (signoff-mode table for IOH create)
from app.models.notification import Notification  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap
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
from app.schemas.shed_visit import ActiveShedVisitResponse
from app.services import checksheet_service as service_module
from app.services import checksheet_work_service as work_module
from app.services import major_checksheet_work_service as major
from app.services import operations_dashboard_client as client_module
from app.services.checksheet_service import change_checksheet_status, create_checksheet, update_checksheet
from app.services.checksheet_work_service import get_checksheet_work
from app.services.equipment_service import get_all_equipment
from app.services.major_requirement_resolver import resolve_major_requirements_for_shed
from app.services.operations_dashboard_client import OperationsDashboardIntegrationError
from app.services.section_equipment_map_service import equipment_code_matches_locomotive_model

pytestmark = pytest.mark.real_visit_ownership

M4, M1 = 10, 9
# visits: (id, loco number, variant, model, technology)
V_WAP7_OLD, V_WAG9_OLD, V_WAP5, V_WAP4, V_WAG9_NEW, V_WAP7_NEW, V_WAG9_IOH_NEW = 52, 55, 60, 91, 200, 201, 202
LOCOS = [  # (id, number, model)
    (115, "39078", "WAP-7"), (116, "32005", "WAG9HC"), (117, "30001", "WAP-5"), (118, "22542", "WAP-4"),
    (119, "43501", "WAG9HC"), (120, "30758", "WAP-7"), (121, "31999", "WAG9HC"),
]
# M4-HR equipment: (equipment id, code, equipment name, template id, template name, technology, active before cutover)
OLD = [
    (60, "BF-1", "Bogie Frame-1", 61, "Checksheet for Bogie Frame-1", "3-Phase", True),
    (84, "BF-1_P7", "Bogie Frame-1", 85, "Checksheet for Bogie Frame-1 (WAP-7)", "3-Phase", True),
    (65, "WC", "Wheel Checking", 66, "Checksheet for Wheel Checking", "3-Phase", True),
    (66, "WM", "Wheel Measurement", 67, "Checksheet for Wheel Measurement", "3-Phase", True),
    (89, "WM_P7", "Wheel Measurement", 90, "Checksheet for Wheel Measurement (WAP-7)", "3-Phase", True),
    (114, "WS_Conv", "Wheel Set", 140, "Checksheet for Wheel Set", "Conventional", True),
]
NEW = [
    (300, "WM-1_G9", "Wheel Set - 1", 400, "Wheel Set - 1"),
    (301, "WM-2_G9", "Wheel Set - 2", 401, "Wheel Set - 2"),
    (302, "WM-1_P7", "Wheel Set - 1", 402, "Wheel Set - 1 (WAP-7)"),
    (303, "WM-2_P7", "Wheel Set - 2", 403, "Wheel Set - 2 (WAP-7)"),
    (304, "WM_P5", "Wheel Measurement", 404, "Checksheet for Wheel Measurement"),
]
RETIRED = {66, 89}  # combined equipment switched off at cutover
# WM field layout: two wheel-set groups (key, label, type, parent key, min, max) + Remarks.
WM_FIELDS = {
    67: [("wm_wset_1", "Wheel Set-1", "group", None, None, None), ("wm_wset_1_k", "K Value", "number", "wm_wset_1", 317.09, 317.17),
         ("wm_wset_2", "Wheel Set-2", "group", None, None, None), ("wm_wset_2_k", "K Value", "number", "wm_wset_2", 317.09, 317.17)],
    90: [("wm_wset_1", "Wheel Set-1", "group", None, None, None), ("wm_wset_1_k", "K Value", "number", "wm_wset_1", 260.958, 260.992),
         ("wm_wset_2", "Wheel Set-2", "group", None, None, None), ("wm_wset_2_k", "K Value", "number", "wm_wset_2", 260.958, 260.992)],
}
REMARKS = ("final_remarks", "Remarks / Any Other New Material", "textarea", None, None, None)
SPLIT_SOURCE = {400: (67, 1), 401: (67, 2), 402: (90, 1), 403: (90, 2)}

_field_ids: dict[tuple[int, str], int] = {}


def _visit(vid, loco_number, variant, model, technology="3_PHASE"):
    return ActiveShedVisitResponse(
        shed_visit_id=vid, loco_number=loco_number, schedule_family="MAJOR", schedule_variant=variant,
        status="IN_SHED", arrival_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
        locomotive_type=model, technology=technology,
    )


def _add_fields(db, template_id, rows, next_id):
    ids = {}
    for order, (key, label, ftype, parent, lo, hi) in enumerate(rows, start=1):
        fid = next_id + order
        db.add(TemplateField(id=fid, template_id=template_id, field_key=key, field_label=label, field_type=ftype,
                             display_order=order, required=ftype == "number", is_active=True, page_number=1,
                             parent_field_id=ids.get(parent), min_value=lo, max_value=hi))
        db.flush()
        ids[key] = fid
        _field_ids[(template_id, key)] = fid


@pytest.fixture()
def world(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    db.add_all([Section(id=M4, name="M4-HR"), Section(id=M1, name="M1-HR")])
    users = {
        "tech": User(id=1, employee_id="M4TECH", name="Tech", mobile="9000000001", email=None,
                     password_hash="x", role="Technician", is_active=True, section_id=M4),
        "tech2": User(id=2, employee_id="M4TECH2", name="Tech2", mobile="9000000002", email=None,
                      password_hash="x", role="Technician", is_active=True, section_id=M4),
        "m1": User(id=3, employee_id="M1TECH", name="M1", mobile="9000000003", email=None,
                   password_hash="x", role="Technician", is_active=True, section_id=M1),
        "sup": User(id=4, employee_id="M4SUP", name="Sup", mobile="9000000004", email=None,
                    password_hash="x", role="Supervisor", is_active=True, section_id=M4),
    }
    db.add_all(users.values())
    for loco_id, number, model in LOCOS:
        db.add(Locomotive(id=loco_id, loco_number=number, loco_model=model,
                          technology="CONVENTIONAL" if model == "WAP-4" else "3_PHASE", is_active=True))
    db.commit()
    _field_ids.clear()
    for eq_id, code, name, tpl_id, tpl_name, tech, active in OLD:
        db.add(Equipment(id=eq_id, equipment_code=code, equipment_name=name, is_active=True))
        db.flush()
        db.add(SectionEquipmentMap(section_id=M4, equipment_id=eq_id, technology=tech, is_active=active))
        db.add(ChecksheetTemplate(id=tpl_id, template_code=str(tpl_id), version=1, equipment_id=eq_id,
                                  technology="CONVENTIONAL" if tech == "Conventional" else "3_PHASE",
                                  template_name=tpl_name, is_active=True, lifecycle_status="PUBLISHED"))
        db.flush()
        _add_fields(db, tpl_id, WM_FIELDS.get(tpl_id, [("pt", f"{code} point", "text", None, None, None)]) + [REMARKS],
                    tpl_id * 100)
    for eq_id, code, name, tpl_id, tpl_name in NEW:
        db.add(Equipment(id=eq_id, equipment_code=code, equipment_name=name, is_active=True))
        db.flush()
        # No mapping yet: like the cutover SQL, cutover() maps the new equipment (active).
        db.add(ChecksheetTemplate(id=tpl_id, template_code=f"M4HR-{code}", version=1, equipment_id=eq_id,
                                  technology="3_PHASE", template_name=tpl_name, is_active=True,
                                  lifecycle_status="PUBLISHED"))
        db.flush()
        if tpl_id in SPLIT_SOURCE:
            source, n = SPLIT_SOURCE[tpl_id]
            rows = [r for r in WM_FIELDS[source] if r[0].startswith(f"wm_wset_{n}")]
        else:
            rows = WM_FIELDS[67]  # WAP-5 copy of the combined WAG9HC Wheel Measurement
        _add_fields(db, tpl_id, rows + [REMARKS], tpl_id * 100)
    # Another section, no model convention: every model, untouched by the split.
    db.add(Equipment(id=130, equipment_code="HRPT", equipment_name="HR Pantograph", is_active=True))
    db.flush()
    db.add(SectionEquipmentMap(section_id=M1, equipment_id=130, technology="3-Phase", is_active=True))
    db.add(ChecksheetTemplate(id=131, template_code="131", version=1, equipment_id=130, technology="3_PHASE",
                              template_name="Checksheet for HR Pantograph", is_active=True, lifecycle_status="PUBLISHED"))
    db.flush()
    _add_fields(db, 131, [("pt", "HRPT point", "text", None, None, None)], 13100)
    db.commit()

    visits = {
        V_WAP7_OLD: _visit(V_WAP7_OLD, "39078", "TOH", "WAP-7"),
        V_WAG9_OLD: _visit(V_WAG9_OLD, "32005", "TOH", "WAG9HC"),
        V_WAP5: _visit(V_WAP5, "30001", "IOH", "WAP-5"),
        V_WAP4: _visit(V_WAP4, "22542", "TOH", "WAP-4", "CONVENTIONAL"),
        V_WAG9_NEW: _visit(V_WAG9_NEW, "43501", "TOH", "WAG9HC"),
        V_WAP7_NEW: _visit(V_WAP7_NEW, "30758", "TOH", "WAP-7"),
        V_WAG9_IOH_NEW: _visit(V_WAG9_IOH_NEW, "31999", "IOH", "WAG9HC"),
    }
    packages: dict[int, dict] = {}

    def fetch(visit_id):
        return packages.get(visit_id, {"shed_visit_id": visit_id, "frozen": False, "requirements": []})

    monkeypatch.setattr(service_module, "list_active_shed_visits", lambda db, schedule_family=None: list(visits.values()))
    monkeypatch.setattr(work_module, "list_active_shed_visits", lambda db, schedule_family=None: list(visits.values()))
    monkeypatch.setattr(client_module, "fetch_frozen_work_package", fetch)
    monkeypatch.setattr(service_module, "reconcile_shed_visit", lambda *a, **kw: None)
    yield {"db": db, "users": users, "visits": visits, "packages": packages}
    db.close()


# ============================================================================== helpers ==

def cutover(db):
    """Mirrors sql/m4hr_split_cutover.sql: map the new equipment (active), switch the combined ones off."""
    db.query(SectionEquipmentMap).filter(SectionEquipmentMap.equipment_id.in_(RETIRED)).update(
        {"is_active": False}, synchronize_session=False)
    for eq_id, *_ in NEW:
        row = db.query(SectionEquipmentMap).filter(SectionEquipmentMap.equipment_id == eq_id).first()
        if row is None:
            db.add(SectionEquipmentMap(section_id=M4, equipment_id=eq_id, technology="3-Phase", is_active=True))
        else:
            row.is_active = True
    db.commit()


def rollback(db):
    db.query(SectionEquipmentMap).filter(SectionEquipmentMap.equipment_id.in_([n[0] for n in NEW])).update(
        {"is_active": False}, synchronize_session=False)
    db.query(SectionEquipmentMap).filter(SectionEquipmentMap.equipment_id.in_(RETIRED)).update(
        {"is_active": True}, synchronize_session=False)
    db.commit()


def freeze(w, visit_id, *, overrides=None, drop_section=False):
    """The package Operations Dashboard snapshots at Shed In: BL's own requirement resolver, now."""
    visit = w["visits"][visit_id]
    reqs = resolve_major_requirements_for_shed(w["db"], loco_type=visit.locomotive_type, technology=visit.technology).requirements
    rows = []
    for n, r in enumerate(reqs, start=1):
        row = {"requirement_id": visit_id * 100 + n, "workflow_stage_type": None, "template_id": r.template_id,
               "applicability_id": None, "is_required": True, "is_active": True, "under_amc": False,
               "section_id": None if drop_section else r.section_id, "equipment_id": r.equipment_id,
               "maintenance_type": r.maintenance_type, "minor_inspection_equipment_id": None}
        row.update((overrides or {}).get(r.template_id, {}))
        rows.append(row)
    w["packages"][visit_id] = {"shed_visit_id": visit_id, "schedule_family": "MAJOR", "frozen": True, "requirements": rows}
    return rows


def offered(w, visit_id, user="tech"):
    work = get_checksheet_work(w["db"], visit_id, w["users"][user])
    return [(i.equipment_id, i.template_id) for i in work.major_equipment_items]


def snapshot(db, model, technology="3_PHASE"):
    return sorted((r.section_id, r.equipment_id, r.template_id)
                  for r in resolve_major_requirements_for_shed(db, loco_type=model, technology=technology).requirements)


def _payload(tpl, eq, visit, loco, *, section=M4, variant="TOH", values=None):
    return ChecksheetHeaderCreate(
        locomotive_id=loco, section_id=section, template_id=tpl, equipment_id=eq, work_type=variant,
        values=values or [], shed_visit_id=visit, schedule_family="MAJOR", schedule_variant=variant,
        workflow_stage_type=None,
    )


def _wm_values(tpl, n=None, k=None):
    keys = [k_ for (t, k_) in _field_ids if t == tpl and k_.endswith("_k")]
    out = []
    for key in keys:
        val = k if k is not None else ("317.12" if tpl in (67, 400, 401, 404) else "260.97")
        out.append(ChecksheetFieldValue(field_id=_field_ids[(tpl, key)], value=val))
    out.append(ChecksheetFieldValue(field_id=_field_ids[(tpl, "final_remarks")], value=f"remarks {tpl}"))
    return out


def _point_values(tpl):
    return [ChecksheetFieldValue(field_id=_field_ids[(tpl, "pt")], value="OK")]


def _status(w, header_id, status, user):
    return change_checksheet_status(w["db"], header_id, ChecksheetStatusUpdate(status=status), w["users"][user])


def _fill_and_submit(w, tpl, eq, visit, loco, values, variant="TOH"):
    db, tech = w["db"], w["users"]["tech"]
    created = create_checksheet(db, _payload(tpl, eq, visit, loco, variant=variant), tech)
    update_checksheet(db, created["id"], ChecksheetHeaderUpdate(values=values), tech)
    return _status(w, created["id"], ChecksheetStatus.SUBMITTED, "tech")


def _fields(db, tpl):
    rows = db.query(TemplateField).filter(TemplateField.template_id == tpl).order_by(TemplateField.display_order).all()
    by_id = {f.id: f.field_key for f in rows}
    return [(f.field_key, f.field_label, f.field_type, f.required, f.min_value, f.max_value, by_id.get(f.parent_field_id))
            for f in rows]


# ================================================================== model-exclusive rule ==

@pytest.mark.parametrize("code,model,expected", [
    ("WM-1_G9", "WAG9HC", True), ("WM-1_G9", "wag9hc", True), ("WM-1_G9", "WAG9H", True),
    ("WM-1_G9", "WAP-5", False), ("WM-1_G9", "WAP-7", False), ("WM-1_G9", "WAP-4", False), ("WM-1_G9", None, False),
    ("WM_P5", "WAP-5", True), ("WM_P5", "WAP5", True), ("WM_P5", "WAP 5", True),
    ("WM_P5", "WAG9HC", False), ("WM_P5", "WAP-7", False), ("WM_P5", None, False),
    ("WM-1_P7", "WAP-7", True), ("WM-1_P7", "WAG9HC", False), ("WM-1_P7", "WAP-5", False),
])
def test_model_exclusive_suffixes_match_exactly_one_model(world, code, model, expected):
    db = world["db"]
    cutover(db)
    db.add(Equipment(id=999, equipment_code="T-" + code, equipment_name="x", is_active=True))
    db.add(SectionEquipmentMap(section_id=M4, equipment_id=999, technology="3-Phase", is_active=True))
    db.commit()
    assert equipment_code_matches_locomotive_model(db, db.get(Equipment, 999), model) is expected


@pytest.mark.parametrize("model", ["WAG9HC", "WAP-5", "WAP-7", "WAP-4", None])
def test_existing_codes_keep_their_previous_rule(world, model):
    """Bare / _P7 / _Conv codes behave exactly as before for every model (incl. an unknown one)."""
    db = world["db"]
    expected = {
        "BF-1": model in ("WAG9HC", "WAP-5", None), "WC": model in ("WAG9HC", "WAP-5", None),
        "BF-1_P7": model == "WAP-7", "WS_Conv": model == "WAP-4",
    }
    for code, want in expected.items():
        equipment = db.query(Equipment).filter(Equipment.equipment_code == code).one()
        assert equipment_code_matches_locomotive_model(db, equipment, model) is want, (code, model)


# ======================================================= Scenario C - WAP-5 isolation ==

def test_scenario_c_wap5_keeps_identical_combined_checksheets(world):
    db = world["db"]
    before = snapshot(db, "WAP-5")
    assert before == snapshot(db, "WAG9HC")  # today WAP-5 shares the bare WAG9HC set
    cutover(db)
    after = snapshot(db, "WAP-5")
    # Same requirements, Wheel Measurement served by the WAP-5 copy (content identical)...
    assert [(s, e) for s, e, _ in after if e not in (66, 304)] == [(s, e) for s, e, _ in before if e not in (66, 304)]
    assert (M4, 304, 404) in after and (M4, 66, 67) not in after
    assert _fields(db, 404) == _fields(db, 67)
    assert db.get(ChecksheetTemplate, 404).template_name == db.get(ChecksheetTemplate, 67).template_name
    # ...and none of the 32 WAG9HC split checksheets.
    assert not {e for _, e, _ in after} & {300, 301, 302, 303}
    assert {e.equipment_code for e in get_all_equipment(db, section_id=M4, locomotive_id=117)} == {"BF-1", "WC", "WM_P5"}


def test_scenario_c_wap5_visit_work_list_and_create(world):
    db = world["db"]
    cutover(db)
    assert offered(world, V_WAP5) == [(60, 61), (65, 66), (304, 404)]
    created = create_checksheet(db, _payload(404, 304, V_WAP5, 117, variant="IOH"), world["users"]["tech"])
    assert created["template_id"] == 404
    for tpl, eq in ((400, 300), (67, 66)):
        with pytest.raises(HTTPException) as exc:
            create_checksheet(db, _payload(tpl, eq, V_WAP5, 117, variant="IOH"), world["users"]["tech"])
        assert exc.value.status_code == 400


# =================================================== Scenario A - frozen visits keep old forms ==

def test_package_equal_to_live_changes_nothing(world):
    """Before cutover every frozen visit gets exactly what live resolution gave (same order)."""
    db = world["db"]
    for vid in (V_WAP7_OLD, V_WAG9_OLD, V_WAP5, V_WAP4):
        live = offered(world, vid)
        freeze(world, vid)
        assert offered(world, vid) == live, vid
    assert offered(world, V_WAG9_OLD, user="m1") == [(130, 131)]


def test_scenario_a_wag9hc_visit_with_submitted_answers_keeps_old_forms(world):
    db = world["db"]
    freeze(world, V_WAG9_OLD)
    submitted = _fill_and_submit(world, 67, 66, V_WAG9_OLD, 116, _wm_values(67))
    answers_before = sorted((v.field_id, v.field_value) for v in db.query(ChecksheetValue).filter(
        ChecksheetValue.checksheet_id == submitted["id"]))
    cutover(db)
    # WM is settled; the rest of the package stays; no split checksheet appears.
    assert offered(world, V_WAG9_OLD) == [(60, 61), (65, 66)]
    assert sorted((v.field_id, v.field_value) for v in db.query(ChecksheetValue).filter(
        ChecksheetValue.checksheet_id == submitted["id"])) == answers_before
    # Supervisor review of the old form still works on the old template.
    _status(world, submitted["id"], ChecksheetStatus.UNDER_REVIEW, "sup")
    approved = _status(world, submitted["id"], ChecksheetStatus.APPROVED, "sup")
    assert (approved["status"], approved["template_id"]) == ("APPROVED", 67)
    # A split checksheet is refused for this visit.
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db, _payload(400, 300, V_WAG9_OLD, 116), world["users"]["tech"])
    assert exc.value.status_code == 400


def test_scenario_a_wap7_visit_without_answers_completes_on_old_forms(world):
    db = world["db"]
    freeze(world, V_WAP7_OLD)
    cutover(db)
    assert offered(world, V_WAP7_OLD) == [(84, 85), (89, 90)]
    created = create_checksheet(db, _payload(90, 89, V_WAP7_OLD, 115), world["users"]["tech"])
    # Original validation: a WAG9HC K value is outside the old WAP-7 form's own limits.
    saved = update_checksheet(db, created["id"], ChecksheetHeaderUpdate(values=_wm_values(90, k="317.12")),
                              world["users"]["tech"])
    k_status = {v["field_key"]: v.get("validation_status") for v in saved["values"]}
    assert k_status["wm_wset_1_k"] == "FAIL" and k_status["wm_wset_2_k"] == "FAIL"
    saved = update_checksheet(db, created["id"], ChecksheetHeaderUpdate(values=_wm_values(90)), world["users"]["tech"])
    assert {v["field_key"]: v.get("validation_status") for v in saved["values"]}["wm_wset_1_k"] == "PASS"
    assert _status(world, created["id"], ChecksheetStatus.SUBMITTED, "tech")["status"] == "SUBMITTED"
    _fill_and_submit(world, 85, 84, V_WAP7_OLD, 115, _point_values(85))
    assert offered(world, V_WAP7_OLD) == []
    # Every requirement of the frozen package is satisfied by the old templates: same identity
    # (template, section, equipment) Operations Dashboard checks for completion / Ready / Shed Out.
    headers = {(h.template_id, h.section_id, h.equipment_id) for h in db.query(ChecksheetHeader).filter(
        ChecksheetHeader.shed_visit_id == V_WAP7_OLD)}
    package = {(r["template_id"], r["section_id"], r["equipment_id"]) for r in world["packages"][V_WAP7_OLD]["requirements"]
               if r["section_id"] == M4}
    assert package == headers


def test_frozen_visit_never_gets_duplicates_or_new_items(world):
    db = world["db"]
    for vid in (V_WAP7_OLD, V_WAG9_OLD):
        freeze(world, vid)
    cutover(db)
    for vid, retired in ((V_WAP7_OLD, (89, 90)), (V_WAG9_OLD, (66, 67))):
        items = offered(world, vid)
        assert retired in items and len(items) == len(set(items))
        assert not {e for e, _ in items} & {300, 301, 302, 303, 304}


def test_deactivated_and_amc_requirements_stay_excluded(world):
    db = world["db"]
    freeze(world, V_WAG9_OLD, overrides={67: {"is_active": False}, 66: {"under_amc": True}})
    cutover(db)
    assert offered(world, V_WAG9_OLD) == [(60, 61)]
    with pytest.raises(HTTPException):
        create_checksheet(db, _payload(67, 66, V_WAG9_OLD, 116), world["users"]["tech"])


def test_requirement_without_section_snapshot_is_attributed_by_its_equipment(world):
    db = world["db"]
    freeze(world, V_WAG9_OLD, drop_section=True)
    cutover(db)
    assert offered(world, V_WAG9_OLD) == [(60, 61), (65, 66), (66, 67)]
    assert offered(world, V_WAG9_OLD, user="m1") == [(130, 131)]


def test_package_that_cannot_be_read_is_an_explicit_error(world, monkeypatch):
    db = world["db"]
    cutover(db)

    def down(_visit_id):
        raise OperationsDashboardIntegrationError("Dashboard unreachable")

    monkeypatch.setattr(client_module, "fetch_frozen_work_package", down)
    with pytest.raises(OperationsDashboardIntegrationError):
        get_checksheet_work(db, V_WAG9_OLD, world["users"]["tech"])
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db, _payload(400, 300, V_WAG9_OLD, 116), world["users"]["tech"])
    assert exc.value.status_code == 503


def test_inconsistent_package_is_an_explicit_error(world):
    db = world["db"]
    rows = freeze(world, V_WAG9_OLD)
    m4_row = next(r for r in rows if r["section_id"] == M4)
    rows.append(dict(m4_row, requirement_id=9999, template_id=4242, equipment_id=4242))
    cutover(db)
    with pytest.raises(major.FrozenMajorPackageInconsistentError):
        get_checksheet_work(db, V_WAG9_OLD, world["users"]["tech"])
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db, _payload(61, 60, V_WAG9_OLD, 116), world["users"]["tech"])
    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == major.FROZEN_MAJOR_PACKAGE_INCONSISTENT


def test_wrong_equipment_for_packaged_template_is_inconsistent(world):
    db = world["db"]
    rows = freeze(world, V_WAG9_OLD)
    for r in rows:
        if r["template_id"] == 67:
            r["equipment_id"] = 89  # WAP-7's retired equipment, not template 67's own
    cutover(db)
    with pytest.raises(major.FrozenMajorPackageInconsistentError):
        get_checksheet_work(db, V_WAG9_OLD, world["users"]["tech"])


# ============================================================ Scenario B - new visits split ==

@pytest.mark.parametrize("vid,loco,variant", [(V_WAG9_NEW, 119, "TOH"), (V_WAG9_IOH_NEW, 121, "IOH")])
def test_scenario_b_new_wag9hc_visit_gets_split_checksheets(world, vid, loco, variant):
    db = world["db"]
    cutover(db)
    assert offered(world, vid) == [(60, 61), (65, 66), (300, 400), (301, 401)]
    freeze(world, vid)  # the package Dashboard would generate now is the same scope
    assert offered(world, vid) == [(60, 61), (65, 66), (300, 400), (301, 401)]
    # Independent submission: WM-1 done, WM-2 still open; the combined form is refused.
    _fill_and_submit(world, 400, 300, vid, loco, _wm_values(400), variant=variant)
    assert offered(world, vid) == [(60, 61), (65, 66), (301, 401)]
    with pytest.raises(HTTPException):
        create_checksheet(db, _payload(67, 66, vid, loco, variant=variant), world["users"]["tech"])
    # Each split sheet has its own Remarks field.
    remarks = {t: _field_ids[(t, "final_remarks")] for t in (67, 400, 401)}
    assert len(set(remarks.values())) == 3


def test_scenario_b_new_wap7_visit_gets_split_checksheets_with_wap7_standards(world):
    db = world["db"]
    cutover(db)
    assert offered(world, V_WAP7_NEW) == [(84, 85), (302, 402), (303, 403)]
    for tpl, (source, n) in SPLIT_SOURCE.items():
        moved = [f for f in _fields(db, tpl) if f[0] != "final_remarks"]
        assert moved == [f for f in _fields(db, source) if f[0].startswith(f"wm_wset_{n}")]
    assert {f[4:6] for f in _fields(db, 402) if f[0].endswith("_k")} == {(260.958, 260.992)}
    assert {f[4:6] for f in _fields(db, 400) if f[0].endswith("_k")} == {(317.09, 317.17)}


def test_snapshot_per_model_after_cutover_and_rollback(world):
    db = world["db"]
    before = {m: snapshot(db, m) for m in ("WAG9HC", "WAP-7", "WAP-5")}
    before_conv = snapshot(db, "WAP-4", "CONVENTIONAL")
    cutover(db)
    m4 = lambda rows: {e for s, e, _ in rows if s == M4}
    assert m4(snapshot(db, "WAG9HC")) == {60, 65, 300, 301}
    assert m4(snapshot(db, "WAP-7")) == {84, 302, 303}
    assert m4(snapshot(db, "WAP-5")) == {60, 65, 304}
    assert snapshot(db, "WAP-4", "CONVENTIONAL") == before_conv
    for m in ("WAG9HC", "WAP-7", "WAP-5"):
        assert [r for r in snapshot(db, m) if r[0] == M1] == [r for r in before[m] if r[0] == M1]
    rollback(db)
    assert {m: snapshot(db, m) for m in ("WAG9HC", "WAP-7", "WAP-5")} == before


def test_conventional_visit_is_unchanged(world):
    db = world["db"]
    before = offered(world, V_WAP4)
    freeze(world, V_WAP4)
    cutover(db)
    assert offered(world, V_WAP4) == before == [(114, 140)]


# ======================================== sections not restructured keep today's behaviour ==

def test_unrestructured_section_with_package_drift_resolves_live_as_today(world):
    """Production packages already differ from live configuration for unrelated reasons (a section
    configured after Shed In, a template deactivated by hand). Those sections were never scoped and are
    not now: only a section whose packaged equipment was switched off is scoped to the package."""
    db = world["db"]
    rows = freeze(world, V_WAG9_OLD)
    world["packages"][V_WAG9_OLD]["requirements"] = [r for r in rows if r["template_id"] not in (66, 131)]
    db.get(ChecksheetTemplate, 61).is_active = False  # packaged BF-1 template deactivated by hand
    db.commit()
    assert offered(world, V_WAG9_OLD) == [(65, 66), (66, 67)]  # live: WC still offered, BF-1 not added
    assert offered(world, V_WAG9_OLD, user="m1") == [(130, 131)]  # M1 not in package, still live
    cutover(db)
    # M4-HR is now restructured for this visit: exactly its package (BF-1 pinned, WM old, no WC, no split).
    assert offered(world, V_WAG9_OLD) == [(60, 61), (66, 67)]
    assert offered(world, V_WAG9_OLD, user="m1") == [(130, 131)]


def test_new_visit_frozen_after_cutover_is_never_scoped_back(world):
    db = world["db"]
    cutover(db)
    freeze(world, V_WAG9_NEW)
    assert offered(world, V_WAG9_NEW) == [(60, 61), (65, 66), (300, 400), (301, 401)]
    rollback(db)
    # After a data rollback the split equipment is switched off again: a visit frozen on it keeps it.
    assert offered(world, V_WAG9_NEW) == [(60, 61), (65, 66), (300, 400), (301, 401)]
    assert offered(world, V_WAG9_IOH_NEW) == [(60, 61), (65, 66), (66, 67)]


def test_package_is_fetched_only_for_a_section_with_switched_off_equipment(world, monkeypatch):
    """migrations/090 rule: ordinary Major work makes no Operations Dashboard package call."""
    db = world["db"]
    calls = []
    real = client_module.fetch_frozen_work_package
    monkeypatch.setattr(client_module, "fetch_frozen_work_package", lambda v: calls.append(v) or real(v))
    offered(world, V_WAG9_OLD)
    offered(world, V_WAG9_OLD, user="m1")
    assert calls == []  # before cutover no section has a switched-off mapping
    cutover(db)
    offered(world, V_WAG9_OLD, user="m1")
    assert calls == []  # M1-HR untouched by the split: still no call
    offered(world, V_WAG9_OLD)
    assert calls == [V_WAG9_OLD]  # M4-HR (restructured) consults the visit's package


def test_resolve_major_endpoint_reads_one_configuration_snapshot(world, monkeypatch):
    """Concurrency (cutover during a Shed In): the endpoint OD freezes packages from takes one snapshot first.
    On PostgreSQL that is a REPEATABLE READ transaction (rehearsed in release/tests/concurrency_cutover.py);
    on SQLite it is a no-op and the answer is unchanged."""
    from app.api import integration
    from app.services import major_requirement_resolver

    calls = []
    real = major_requirement_resolver.use_one_configuration_snapshot
    monkeypatch.setattr(integration, "use_one_configuration_snapshot", lambda db: calls.append(db) or real(db))
    db = world["db"]
    answer = integration.resolve_major_requirements(loco_type="WAG9HC", db=db)
    assert calls == [db]
    assert sorted((r.equipment_id, r.template_id) for r in answer.requirements) == \
        sorted((r.equipment_id, r.template_id) for r in resolve_major_requirements_for_shed(db, loco_type="WAG9HC", technology="3_PHASE").requirements)
