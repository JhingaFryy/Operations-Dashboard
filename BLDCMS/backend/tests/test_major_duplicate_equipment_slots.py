"""Major equipment slots that share a performa are separate requirements (migration 036).

MAJOR only. Traction Converter-1/-2, VCU-1/-2, Auxiliary Converter-1/-2&3 (ONE equipment) and
Pantograph-1/-2 (3-Phase and Conventional, each within its own technology) each have their own
equipment and their own template; slot 2's template is a field-for-field copy of slot 1's. HB/SB are
out of scope: legacy template 139 "HB & SB Panel" stays exactly as it is until the authoritative
HB/SB performa arrives. The first part pins the migration itself; the second rebuilds its result in
SQLite - templates copied like the migration does - and pins the behaviour: every slot is its own
work item and its own checksheet instance, for IOH and TOH, with the locomotive model/technology
restrictions intact and no cross-template fields.
"""

import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability  # noqa: F401
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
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
from app.services.checksheet_service import change_checksheet_status, create_checksheet, update_checksheet
from app.services.checksheet_template_service import get_template_detail
from app.services.checksheet_work_service import get_checksheet_work
from app.services.major_requirement_resolver import resolve_major_requirements_for_shed

pytestmark = pytest.mark.real_visit_ownership

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "036_major_duplicate_equipment_slots.sql"
EXPECTED_PAIRS = [
    # (source template, source equipment, slot-1 name, new code, new name, new template code)
    (163, 163, "Traction Converter-1", "SR-2", "Traction Converter-2", "M2HR_SR_2"),
    (161, 161, "VCU-1", "VCU-2", "VCU-2", "M2HR_VCU_2"),
    (162, 162, "Auxiliary Converter-1", "BUR-2&3", "Auxiliary Converter-2&3", "M2HR_BUR_2_3"),
    (131, 130, "Pantograph-1", "HRPT-2", "Pantograph-2", "M1HR_HRPT_2"),
    (130, 140, "Pantograph-1", "PT-2_Conv", "Pantograph-2", "M1HR_PT_CONV_2"),
]


# ======================================================================= the migration ==

def _sql():
    return MIGRATION.read_text()


def _statements(sql):
    return "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))


def test_migration_declares_exactly_the_five_pairs():
    rows = re.findall(
        r"\(\d, (\d+), '[^']+',\s+(\d+), '[^']+',\s+'[^']+',\s+'[^']+', '[^']+',\s+\d+,\s+"
        r"'([^']+)',\s+'([^']+)',\s+'([^']+)',\s+'([^']+)'\)", _sql())
    assert [(int(a), int(b), c, d, e, f) for a, b, c, d, e, f in rows] == EXPECTED_PAIRS
    names = [p[4] for p in EXPECTED_PAIRS]
    assert names.count("Auxiliary Converter-2&3") == 1 and "Auxiliary Converter-3" not in _sql()


def test_migration_leaves_hb_sb_and_legacy_template_139_alone():
    body = _statements(_sql())
    assert not re.search(r"\b(HB|SB)-[12]\b", body)
    assert "M1HR_HB" not in body and "M1HR_SB" not in body
    # 139 appears only in the baseline/verification checksums - never in a write.
    for statement in re.split(r";\s*\n", body):
        if re.match(r"\s*(INSERT|UPDATE)\b", statement):
            assert "139" not in statement, statement
    assert "legacy template/equipment 139 changed" in body


def test_migration_never_deletes_resets_or_touches_minor_or_history():
    body = _statements(_sql())
    assert not re.search(r"^\s*(DELETE|TRUNCATE|DROP|ALTER)\b", body, re.M | re.I)
    assert "setval" not in body.lower() and "restart" not in body.lower()
    assert sorted(set(re.findall(r"^\s*UPDATE\s+(\w+)", body, re.M))) == ["equipment", "template_fields"]
    assert sorted(set(re.findall(r"^\s*INSERT INTO\s+(\w+)", body, re.M))) == [
        "_pair", "checksheet_templates", "equipment", "section_equipment_map", "template_fields"]
    for guard in ("036 already applied", "is not as audited", "differs from its source", "existing templates changed",
                  "existing template fields changed", "checksheet history changed", "Minor equipment changed",
                  "applicability changed"):
        assert guard in body, guard
    assert body.strip().startswith("BEGIN;") and body.strip().endswith("COMMIT;")


# ================================================================ the result, in SQLite ==

M1, M2, M4 = 9, 8, 10
WAP7, WAG9, WAP4 = 115, 116, 117
VISITS = {50: (WAP7, "39066", "TOH", "WAP-7", "3_PHASE"), 51: (WAG9, "31001", "IOH", "WAG9HC", "3_PHASE"),
          52: (WAP4, "22560", "IOH", "WAP-4", "CONVENTIONAL")}


def _fields(db, template_id, spec, parent=None, prefix="f"):
    """spec: list of (label, type, standard, children, active)."""
    for i, (label, ftype, standard, children, active) in enumerate(spec):
        key = f"{prefix}{i}"
        f = TemplateField(template_id=template_id, field_key=key, field_label=label, field_type=ftype,
                          display_order=len(db.query(TemplateField).filter_by(template_id=template_id).all()) + 1,
                          required=ftype != "group", standard_value=standard, is_active=active, page_number=1,
                          parent_field_id=parent)
        db.add(f)
        db.flush()
        _fields(db, template_id, children, f.id, key + "_")


def _clone(db, source_id, new_id, equipment_id, keep=None):
    """What migration 036 does: copy every (or the selected) source field, re-pointing parents by field_key."""
    src = db.get(ChecksheetTemplate, source_id)
    db.add(ChecksheetTemplate(id=new_id, template_code=f"CLONE_{new_id}", version=1, equipment_id=equipment_id,
                              technology=src.technology, template_name=src.template_name, is_active=True))
    db.flush()
    rows = [f for f in db.query(TemplateField).filter_by(template_id=source_id).order_by(TemplateField.id) if keep is None or keep(f)]
    by_key = {}
    for f in rows:
        copy = TemplateField(template_id=new_id, field_key=f.field_key, field_label=f.field_label, field_type=f.field_type,
                             display_order=f.display_order, required=f.required, standard_value=f.standard_value,
                             is_active=True if keep else f.is_active, page_number=f.page_number)
        db.add(copy)
        db.flush()
        by_key[f.field_key] = copy
    for f in rows:
        if f.parent_field_id:
            by_key[f.field_key].parent_field_id = by_key[db.get(TemplateField, f.parent_field_id).field_key].id


def _equipment(db, eq_id, code, name, section, map_tech):
    db.add(Equipment(id=eq_id, equipment_code=code, equipment_name=name, is_active=True))
    db.flush()
    db.add(SectionEquipmentMap(section_id=section, equipment_id=eq_id, technology=map_tech, is_active=True))


def _template(db, tpl_id, eq_id, tech, name, spec):
    db.add(ChecksheetTemplate(id=tpl_id, template_code=f"T{tpl_id}", version=1, equipment_id=eq_id,
                              technology=tech, template_name=name, is_active=True))
    db.flush()
    _fields(db, tpl_id, spec)


GROUPED = [("Visual checks", "group", None, [("Cabinet", "select", "Ok", [], True), ("Cables", "select", "Tight", [], True)], True),
           ("Insulation (MOhm)", "number", ">1", [], True), ("Old point", "text", None, [], False)]


@pytest.fixture()
def w(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    db.add_all([Section(id=M1, name="M1-HR"), Section(id=M2, name="M2-HR"), Section(id=M4, name="M4-HR")])
    users = {name: User(id=i, employee_id=f"T{i}", name=name, mobile=f"90000000{i:02d}", email=None, password_hash="x",
                        role="Technician", is_active=True, section_id=section)
             for i, (name, section) in enumerate((("m1", M1), ("m2", M2), ("m4", M4), ("m2b", M2)), start=1)}
    db.add_all(users.values())
    db.add_all([
        Locomotive(id=WAP7, loco_number="39066", loco_model="WAP-7", technology="3_PHASE", is_active=True),
        Locomotive(id=WAG9, loco_number="31001", loco_model="WAG9HC", technology="3_PHASE", is_active=True),
        Locomotive(id=WAP4, loco_number="22560", loco_model="WAP-4", technology="CONVENTIONAL", is_active=True),
    ])
    db.commit()

    # M2-HR: slot 1 = the existing equipment/template (renamed), slot 2 = a field-for-field copy.
    for eq1, code1, name1, tpl1, eq2, code2, name2, tpl2 in (
        (163, "SR", "Traction Converter-1", 163, 193, "SR-2", "Traction Converter-2", 338),
        (161, "VCU", "VCU-1", 161, 194, "VCU-2", "VCU-2", 339),
        (162, "BUR", "Auxiliary Converter-1", 162, 195, "BUR-2&3", "Auxiliary Converter-2&3", 340),
    ):
        _equipment(db, eq1, code1, name1, M2, "3-Phase")
        _template(db, tpl1, eq1, "3_PHASE", f"Check Sheet for {name1[:-2]}", GROUPED)
        _equipment(db, eq2, code2, name2, M2, "3-Phase")
        _clone(db, tpl1, tpl2, eq2)
    # M1-HR pantographs, per technology.
    _equipment(db, 130, "HRPT", "Pantograph-1", M1, "3-Phase")
    _template(db, 131, 130, "3_PHASE", "Checksheet for HR Pantograph", GROUPED)
    _equipment(db, 196, "HRPT-2", "Pantograph-2", M1, "3-Phase")
    _clone(db, 131, 341, 196)
    _equipment(db, 140, "PT_Conv", "Pantograph-1", M1, "Conventional")
    _template(db, 130, 140, "CONVENTIONAL", "Checksheet for Pantograph", GROUPED[:2])
    _equipment(db, 197, "PT-2_Conv", "Pantograph-2", M1, "Conventional")
    _clone(db, 130, 342, 197)
    # Legacy M1-HR "HB & SB Panel" - out of scope, one equipment, one template, unchanged.
    _equipment(db, 139, "HBSB", "HB & SB Panel", M1, "3-Phase")
    _template(db, 139, 139, "3_PHASE", "Checksheet for HB & SB Panel",
              [(f"{block} Panel TOH & IOH Maintenance Activities", "group", None,
                [("Make", "text", "Noted", [], True)], True) for block in ("HB-1", "HB-2", "SB-1", "SB-2")])
    # M4-HR per-model equipment stays per model.
    _equipment(db, 60, "BF-1", "Bogie Frame-1", M4, "3-Phase")
    _template(db, 61, 60, "3_PHASE", "Checksheet for Bogie Frame-1", GROUPED[:1])
    _equipment(db, 84, "BF-1_P7", "Bogie Frame-1", M4, "3-Phase")
    _template(db, 85, 84, "3_PHASE", "Checksheet for Bogie Frame-1 (WAP-7)", GROUPED[:1])
    db.commit()

    visits = [ActiveShedVisitResponse(shed_visit_id=v, loco_number=n, schedule_family="MAJOR", schedule_variant=var,
                                      status="IN_SHED", arrival_at=datetime(2026, 9, 1, tzinfo=timezone.utc),
                                      locomotive_type=model, technology=tech)
              for v, (_, n, var, model, tech) in VISITS.items()]
    monkeypatch.setattr(service_module, "list_active_shed_visits", lambda db, schedule_family=None: list(visits))
    monkeypatch.setattr(work_module, "list_active_shed_visits", lambda db, schedule_family=None: list(visits))
    yield {"db": db, "users": users}
    db.close()


def _work(w, visit, user):
    items = get_checksheet_work(w["db"], visit, w["users"][user]).major_equipment_items
    return {i.equipment_name: (i.equipment_id, i.template_id, i.existing_checksheet_id) for i in items}


def _payload(visit, tpl, eq, section, values=None):
    loco, _, variant, _, _ = VISITS[visit]
    return ChecksheetHeaderCreate(locomotive_id=loco, section_id=section, template_id=tpl, equipment_id=eq,
                                  work_type=variant, values=values or [], shed_visit_id=visit,
                                  schedule_family="MAJOR", schedule_variant=variant, workflow_stage_type=None)


def _own_values(w, tpl):
    return [ChecksheetFieldValue(field_id=f.id, value="5" if f.field_type == "number" else "OK")
            for f in w["db"].query(TemplateField).filter_by(template_id=tpl, is_active=True) if f.field_type != "group"]


def _rendered(w, tpl):
    fields = get_template_detail(w["db"], tpl, None, section_id=M1, schedule_variant="TOH")["fields"]
    by_id = {f["id"]: f for f in fields}
    assert {f["template_id"] for f in fields} == {tpl}
    return sorted((f["field_key"], f["field_label"], f["field_type"], f["display_order"], f["required"],
                   f["standard_value"], f["page_number"], by_id[f["parent_field_id"]]["field_key"] if f["parent_field_id"] else None)
                  for f in fields)


PAIR_CASES = [
    ("M2-HR pair", "m2", M2, ("Traction Converter-1", 163, 163), ("Traction Converter-2", 193, 338)),
    ("M2-HR pair", "m2", M2, ("VCU-1", 161, 161), ("VCU-2", 194, 339)),
    ("M2-HR pair", "m2", M2, ("Auxiliary Converter-1", 162, 162), ("Auxiliary Converter-2&3", 195, 340)),
    ("M1-HR pair", "m1", M1, ("Pantograph-1", 130, 131), ("Pantograph-2", 196, 341)),
]


@pytest.mark.parametrize("visit", [50, 51], ids=["TOH-WAP7", "IOH-WAG9HC"])
@pytest.mark.parametrize("case", PAIR_CASES, ids=lambda c: c[3][0])
def test_both_members_appear_as_separate_work_items(w, case, visit):
    _, user, _, first, second = case
    work = _work(w, visit, user)
    assert work[first[0]] == (first[1], first[2], None)
    assert work[second[0]] == (second[1], second[2], None)


@pytest.mark.parametrize("case", PAIR_CASES, ids=lambda c: c[3][0])
def test_both_members_have_identical_content(w, case):
    _, _, _, first, second = case
    assert _rendered(w, first[2]) == _rendered(w, second[2])
    assert len(_rendered(w, first[2])) == 4          # the inactive source field is copied inactive, never shown


@pytest.mark.parametrize("case", PAIR_CASES, ids=lambda c: c[3][0])
def test_submitting_one_member_never_satisfies_the_other(w, case):
    _, user, section, first, second = case
    db, tech = w["db"], w["users"][user]
    one = create_checksheet(db, _payload(50, first[2], first[1], section, _own_values(w, first[2])), tech)
    change_checksheet_status(db, one["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), tech)

    work = _work(w, 50, user)
    assert first[0] not in work                        # settled: gone for everyone
    assert work[second[0]] == (second[1], second[2], None)
    with pytest.raises(HTTPException) as exc:           # the settled member cannot be filed twice
        create_checksheet(db, _payload(50, first[2], first[1], section, _own_values(w, first[2])), tech)
    assert exc.value.detail["code"] == "CHECKSHEET_ALREADY_SUBMITTED"

    two = create_checksheet(db, _payload(50, second[2], second[1], section, _own_values(w, second[2])), tech)
    assert (two["equipment_id"], two["template_id"]) == (second[1], second[2]) and two["id"] != one["id"]
    change_checksheet_status(db, two["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), tech)
    assert first[0] not in _work(w, 50, user) and second[0] not in _work(w, 50, user)
    assert db.query(ChecksheetHeader).count() == 2


def test_auxiliary_converter_2_and_3_is_one_equipment(w):
    work = _work(w, 50, "m2")
    assert [n for n in work if n.startswith("Auxiliary Converter")] == ["Auxiliary Converter-1", "Auxiliary Converter-2&3"]
    reqs = resolve_major_requirements_for_shed(w["db"], loco_type="WAP7", technology="3_PHASE").requirements
    assert sorted(r.equipment_name for r in reqs if r.equipment_name.startswith("Auxiliary")) == [
        "Auxiliary Converter-1", "Auxiliary Converter-2&3"]


def test_legacy_hb_and_sb_panel_is_still_one_unchanged_work_item(w):
    work = _work(w, 50, "m1")
    assert work["HB & SB Panel"] == (139, 139, None)
    assert not any(n.startswith(("HB-", "SB-")) for n in work)
    assert set(work) == {"Pantograph-1", "Pantograph-2", "HB & SB Panel"}


def test_technology_and_model_restrictions_are_unchanged(w):
    conventional = _work(w, 52, "m1")
    assert conventional == {"Pantograph-1": (140, 130, None), "Pantograph-2": (197, 342, None)}
    assert set(_work(w, 52, "m2")) == set()                               # no 3-Phase converters on a WAP-4
    assert set(_work(w, 50, "m4")) == {"Bogie Frame-1"} and _work(w, 50, "m4")["Bogie Frame-1"][0] == 84
    assert _work(w, 51, "m4")["Bogie Frame-1"][0] == 60
    three_phase = {r.equipment_id for r in resolve_major_requirements_for_shed(w["db"], loco_type="WAP7", technology="3_PHASE").requirements}
    assert {140, 197}.isdisjoint(three_phase) and {130, 196, 193, 194, 195, 139} <= three_phase


def test_a_field_of_the_other_member_is_refused(w):
    db, tech = w["db"], w["users"]["m2"]
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db, _payload(50, 338, 193, M2, _own_values(w, 163)), tech)
    assert exc.value.detail["code"] == "FIELD_NOT_IN_TEMPLATE"
    created = create_checksheet(db, _payload(50, 338, 193, M2, _own_values(w, 338)), tech)
    with pytest.raises(HTTPException):
        update_checksheet(db, created["id"], ChecksheetHeaderUpdate(values=_own_values(w, 163)), tech)
    # And a member's template can never be filed against the other member's equipment.
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db, _payload(50, 163, 193, M2, _own_values(w, 163)), w["users"]["m2b"])
    assert exc.value.status_code == 400
