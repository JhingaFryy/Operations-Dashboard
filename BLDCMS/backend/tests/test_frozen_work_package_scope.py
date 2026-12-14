"""An existing MINOR visit's frozen Operations Dashboard work package is its checksheet scope.

BL-DCMS used to re-resolve live applicability on every request, so configuration changed while a
visit was open changed that visit: a newly seeded section (M6-HR CONVENTIONAL) appeared in the
technician's work list, and a template deactivated by hand (template 324,
MINSP-M4HR-3PH-DAMPERS_AND_SPHERI_BLOCK, 2026-09-22) vanished from visits whose frozen package still
required it. Now, for a visit with a frozen package, the work list, the Test After gate and
checksheet creation all follow the package; a new visit follows the current configuration.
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
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import (
    ChecksheetFieldValue,
    ChecksheetHeaderCreate,
    ChecksheetStatus,
    ChecksheetStatusUpdate,
)
from app.services import frozen_work_package, minor_inspection_service
from app.services import operations_dashboard_client as client_module
from app.services.checksheet_service import change_checksheet_status, create_checksheet
from app.services.checksheet_template_applicability_service import resolve_applicable_templates
from app.services.checksheet_work_service import compute_test_after_availability, get_checksheet_work
from tests.minor_inspection_fixtures import DATA, seed_section
from tests.pantograph_fixtures import apply_revision

MINOR = ("IA", "IA0", "IB", "IC", "IC0")
STAGES = ("TEST_BEFORE", "SCHEDULE_INSPECTION", "TEST_AFTER")
M6_ADDED = {"IA": 7, "IA0": 7, "IB": 1, "IC": 7, "IC0": 7}
DAMPERS = "MINSP-M4HR-3PH-DAMPERS_AND_SPHERI_BLOCK"


@pytest.fixture()
def w(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    sections = {n: Section(name=n) for n in ("SHIFT", "M1-HR", "M4-HR", "M6-HR")}
    db.add_all(sections.values())
    db.commit()
    users = {n: User(employee_id=f"U{i}", name=n, mobile=f"90000062{i:02d}", email=f"u{i}@x.test", password_hash="x",
                     role="Technician", is_active=True, section_id=sections[n].id)
             for i, n in enumerate(sections)}
    locos = {"CONV": Locomotive(loco_number="22324", loco_model="WAP-4", technology="CONVENTIONAL", is_active=True),
             "3PH": Locomotive(loco_number="30476", loco_model="WAP-7", technology="3_PHASE", is_active=True)}
    tbta = ChecksheetTemplate(template_code="3PH-TBTA", version=1, section_id=sections["SHIFT"].id,
                              technology="3_PHASE", template_name="3 Phase Loco Test Before / Test After", is_active=True)
    db.add_all([*users.values(), *locos.values(), tbta])
    db.commit()
    for v in MINOR:
        for stage in ("TEST_BEFORE", "TEST_AFTER"):
            db.add(ChecksheetTemplateApplicability(template_id=tbta.id, schedule_family="MINOR", schedule_variant=v,
                                                   workflow_stage_type=stage, is_required=True, is_active=True))
    db.commit()
    seed_section(db, DATA / "m4hr_3phase_v1.json", sections["M4-HR"].id, "M4-HR", "MINSP-M4HR-3PH")
    seed_section(db, DATA / "m4hr_conventional_v1.json", sections["M4-HR"].id, "M4-HR", "MINSP-M4HR-CONV",
                 technology="CONVENTIONAL", stage_configuration_row=False, variant_aware_applicability=True)

    visits, packages = {}, {}
    monkeypatch.setattr(client_module, "fetch_active_shed_visits", lambda schedule_family=None: list(visits.values()))
    monkeypatch.setattr(client_module, "fetch_frozen_work_package",
                        lambda vid: packages.get(vid, {"shed_visit_id": vid, "frozen": False, "requirements": []}))
    yield {"db": db, "sections": sections, "users": users, "locos": locos, "tbta": tbta, "visits": visits,
           "packages": packages}
    db.close()


def _seed_m6(w):
    return seed_section(w["db"], DATA / "m6hr_conventional_v1.json", w["sections"]["M6-HR"].id, "M6-HR",
                        "MINSP-M6HR-CONV", technology="CONVENTIONAL", stage_configuration_row=False,
                        variant_aware_applicability=True)


def _visit(w, visit_id, loco, variant, **extra):
    w["visits"][visit_id] = {"shed_visit_id": visit_id, "loco_number": w["locos"][loco].loco_number,
                             "schedule_family": "MINOR", "schedule_variant": variant, "status": "IN_SHED",
                             "arrival_at": "2026-09-22T09:00:00+05:30", **extra}


def _freeze(w, visit_id, loco, variant, configuration_complete=False):
    """What Operations Dashboard snapshots at Shed In: every stage resolved live, one requirement per
    Minor slot (alternative performas collapse), frozen from then on."""
    _visit(w, visit_id, loco, variant)
    technology = w["locos"][loco].technology
    requirements, n = [], 0
    for stage in STAGES:
        seen = set()
        for row in resolve_applicable_templates(w["db"], technology, "MINOR", variant, stage):
            key = row.template.minor_inspection_equipment_id or f"t{row.template_id}"
            if key in seen:
                continue
            seen.add(key)
            n += 1
            requirements.append({"requirement_id": visit_id * 1000 + n, "workflow_stage_type": stage,
                                 "applicability_id": row.id, "template_id": row.template_id,
                                 "is_required": row.is_required, "is_active": True,
                                 "section_id": row.template.section_id,
                                 "minor_inspection_equipment_id": row.template.minor_inspection_equipment_id})
    w["packages"][visit_id] = {"shed_visit_id": visit_id, "frozen": True, "package_id": visit_id,
                               "minor_inspection_configuration_complete": configuration_complete,
                               "requirements": requirements}
    return w["packages"][visit_id]


def _items(w, visit_id, section):
    work = get_checksheet_work(w["db"], visit_id, w["users"][section])
    return work.inspection_items


def _codes(w, visit_id, section):
    return sorted({i.minor_inspection_equipment_code for i in _items(w, visit_id, section)})


def _template(w, code):
    return w["db"].query(ChecksheetTemplate).filter_by(template_code=code).one()


def _create(w, visit_id, section, template, variant, loco):
    db = w["db"]
    values = [ChecksheetFieldValue(field_id=cp.template_field_id, value="Done")
              for cp in minor_inspection_service.applicable_checkpoints(db, template.id, variant)
              if cp.field.field_type != "group"]
    return create_checksheet(db, ChecksheetHeaderCreate(
        locomotive_id=w["locos"][loco].id, section_id=w["sections"][section].id, template_id=template.id,
        work_type=variant, values=values, shed_visit_id=visit_id, schedule_family="MINOR", schedule_variant=variant,
        workflow_stage_type="SCHEDULE_INSPECTION"), w["users"][section])


# ================================================================ OLD VISIT vs NEW VISIT (M6-HR) ==

@pytest.mark.parametrize("variant", MINOR)
def test_old_visit_never_sees_m6hr_and_a_new_visit_does(w, variant):
    old = _freeze(w, 100, "CONV", variant)
    frozen_copy = repr(old)
    m4_before = _codes(w, 100, "M4-HR")
    assert _items(w, 100, "M6-HR") == []

    templates = _seed_m6(w)["templates"]                       # the M6-HR seed lands while the visit is open

    assert _items(w, 100, "M6-HR") == []                       # work list: nothing new for the old visit
    assert _codes(w, 100, "M4-HR") == m4_before                # its own scope is unchanged
    assert repr(w["packages"][100]) == frozen_copy             # the package is never touched
    template = next(t for t in templates.values()
                    if minor_inspection_service.result_checkpoint_count(w["db"], t.id, variant) > 0)
    with pytest.raises(HTTPException) as refused:              # creation: refused, it is not the visit's work
        _create(w, 100, "M6-HR", template, variant, "CONV")
    assert refused.value.detail["code"] == "NOT_IN_FROZEN_WORK_PACKAGE"

    _freeze(w, 200, "CONV", variant)                           # a visit shed in after the seed
    assert len(_items(w, 200, "M6-HR")) == M6_ADDED[variant]
    created = _create(w, 200, "M6-HR", template, variant, "CONV")
    assert created["id"]


def test_old_visit_test_after_gate_ignores_configuration_added_later(w):
    """3_PHASE (it has Test After): a gate computed from the frozen package, not the live stage."""
    pkg = _freeze(w, 300, "3PH", "IB", configuration_complete=True)
    db = w["db"]
    for r in pkg["requirements"]:                              # satisfy exactly the frozen scope
        tpl = db.get(ChecksheetTemplate, r["template_id"])
        if r["workflow_stage_type"] == "TEST_AFTER":
            continue
        db.add(ChecksheetHeader(locomotive_id=w["locos"]["3PH"].id, section_id=tpl.section_id, template_id=tpl.id,
                                technician_mobile="9000006200", work_type="IB", status="SUBMITTED", shed_visit_id=300,
                                schedule_family="MINOR", schedule_variant="IB", workflow_stage_type=r["workflow_stage_type"],
                                minor_inspection_equipment_id=r["minor_inspection_equipment_id"]))
    db.commit()
    assert compute_test_after_availability(db, 300, "3_PHASE", "IB")[0] is True

    # New live configuration: another required 3_PHASE Inspection slot and an incomplete live stage.
    seed_section(db, DATA / "m1hr_3phase_v1.json", w["sections"]["M1-HR"].id, "M1-HR", "MINSP-M1HR-3PH")
    assert compute_test_after_availability(db, 300, "3_PHASE", "IB")[0] is True
    work = get_checksheet_work(db, 300, w["users"]["SHIFT"])
    assert work.test_after.available is True and work.inspection_stage_configuration_complete is True


# =============================================== CONFIG CHANGE AFTER SHED-IN: template-324 incident ==

def test_template_324_shape_pinned_requirement_stays_actionable_for_the_frozen_visit_only(w):
    db = w["db"]
    _freeze(w, 400, "3PH", "IB")
    dampers = _template(w, DAMPERS)
    assert "DAMPERS_AND_SPHERI_BLOCK" in _codes(w, 400, "M4-HR")

    dampers.is_active = False                                  # the manual Dashboard deactivation
    for row in db.query(ChecksheetTemplateApplicability).filter_by(template_id=dampers.id):
        row.is_active = False
    db.commit()

    assert "DAMPERS_AND_SPHERI_BLOCK" in _codes(w, 400, "M4-HR")   # still offered to the frozen visit
    created = _create(w, 400, "M4-HR", dampers, "IB", "3PH")        # ...creatable
    change_checksheet_status(db, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED),
                             w["users"]["M4-HR"])                    # ...and completable
    assert db.get(ChecksheetHeader, created["id"]).status == "SUBMITTED"

    _freeze(w, 401, "3PH", "IB")                               # a visit shed in AFTER the deactivation
    assert "DAMPERS_AND_SPHERI_BLOCK" not in _codes(w, 401, "M4-HR")
    with pytest.raises(HTTPException) as refused:
        _create(w, 401, "M4-HR", dampers, "IB", "3PH")
    assert refused.value.detail["code"] == "NOT_IN_FROZEN_WORK_PACKAGE"
    assert dampers.is_active is False                          # nothing was reactivated globally


def test_pinned_but_unfiled_requirement_still_gates_test_after(w):
    db = w["db"]
    pkg = _freeze(w, 410, "3PH", "IB", configuration_complete=True)
    dampers = _template(w, DAMPERS)
    for r in pkg["requirements"]:
        if r["workflow_stage_type"] == "TEST_AFTER" or r["template_id"] == dampers.id:
            continue
        tpl = db.get(ChecksheetTemplate, r["template_id"])
        db.add(ChecksheetHeader(locomotive_id=w["locos"]["3PH"].id, section_id=tpl.section_id, template_id=tpl.id,
                                technician_mobile="9000006200", work_type="IB", status="SUBMITTED", shed_visit_id=410,
                                schedule_family="MINOR", schedule_variant="IB", workflow_stage_type=r["workflow_stage_type"],
                                minor_inspection_equipment_id=r["minor_inspection_equipment_id"]))
    dampers.is_active = False
    db.commit()
    # Migration 091: Test After access no longer depends on Inspection checksheets (the pinned slot still
    # counts for Operations Dashboard's Inspection completion and readiness, which are unchanged).
    assert compute_test_after_availability(db, 410, "3_PHASE", "IB")[0] is True


def test_a_deactivated_test_after_template_stays_pinned_for_shift(w):
    db = w["db"]
    _freeze(w, 420, "3PH", "IC")
    w["tbta"].is_active = False
    db.commit()
    work = get_checksheet_work(db, 420, w["users"]["SHIFT"])
    assert work.test_before.template_id == w["tbta"].id and work.test_after.template_id == w["tbta"].id


# ===================================================================== per-visit overrides / scope ==

def test_per_visit_overrides_in_the_package_are_honoured(w):
    pkg = _freeze(w, 500, "3PH", "IC", configuration_complete=True)
    dampers = _template(w, DAMPERS)
    for r in pkg["requirements"]:
        if r["template_id"] == dampers.id:
            r["is_active"] = False                              # Pending Checksheets: Deactivated for this visit
    assert "DAMPERS_AND_SPHERI_BLOCK" not in _codes(w, 500, "M4-HR")
    with pytest.raises(HTTPException):
        _create(w, 500, "M4-HR", dampers, "IC", "3PH")


def test_a_visit_without_a_frozen_package_resolves_live(w):
    _visit(w, 600, "CONV", "IC")                               # Shed In could not generate a package
    _seed_m6(w)
    assert len(_items(w, 600, "M6-HR")) == 7


def test_the_frozen_scope_fails_closed_when_dashboard_cannot_answer(w, monkeypatch):
    _freeze(w, 700, "CONV", "IC")

    def down(_vid):
        raise client_module.OperationsDashboardIntegrationError("Could not reach Operations Dashboard.")

    monkeypatch.setattr(client_module, "fetch_frozen_work_package", down)
    with pytest.raises(client_module.OperationsDashboardIntegrationError):
        get_checksheet_work(w["db"], 700, w["users"]["M4-HR"])


def test_alternative_performas_of_a_pinned_slot_stay_offered_and_unpinned_slots_never_are(w):
    db = w["db"]
    seed_section(db, DATA / "m1hr_3phase_v1.json", w["sections"]["M1-HR"].id, "M1-HR", "MINSP-M1HR-3PH")
    apply_revision(db, w["sections"]["M1-HR"].id, technologies=("3_PHASE",))
    pkg = _freeze(w, 800, "3PH", "IC")
    slots = {r["minor_inspection_equipment_id"] for r in pkg["requirements"] if r["minor_inspection_equipment_id"]}
    pantograph = {i.minor_inspection_equipment_code: [] for i in _items(w, 800, "M1-HR")}
    for i in _items(w, 800, "M1-HR"):
        pantograph[i.minor_inspection_equipment_code].append(i.template_id)
    assert len(pantograph["HRPT_PT_1"]) == 7 and len(pantograph["HRPT_PT_2"]) == 7   # one pinned slot, 7 performas

    pt1 = next(r for r in pkg["requirements"] if r["template_id"] in pantograph["HRPT_PT_1"])
    pkg["requirements"].remove(pt1)                             # a package without that slot
    assert "HRPT_PT_1" not in _codes(w, 800, "M1-HR")
    assert len(slots) > 0


# ========================================================================== the HTTP client ==

@pytest.mark.real_frozen_package_client
def test_client_reads_the_frozen_package_endpoint(monkeypatch):
    import httpx

    monkeypatch.setenv("OPERATIONS_DASHBOARD_BASE_URL", "http://od.test")
    monkeypatch.setenv("OPERATIONS_INTERNAL_API_KEY", "k")
    seen = {}

    def fake_request(method, url, headers=None, params=None, json=None, timeout=None):
        seen.update(method=method, url=url, key=headers.get("X-Internal-API-Key"))
        return httpx.Response(200, json={"shed_visit_id": 9, "frozen": True, "minor_inspection_configuration_complete": False,
                                         "requirements": [{"requirement_id": 1, "workflow_stage_type": "SCHEDULE_INSPECTION",
                                                           "applicability_id": 5, "template_id": 324, "is_required": True,
                                                           "is_active": True, "minor_inspection_equipment_id": 7}]},
                              request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, "request", fake_request)
    package = frozen_work_package.fetch(9)
    assert seen == {"method": "GET", "url": "http://od.test/api/internal/shed-visits/9/checksheet-work-package/frozen",
                    "key": "k"}
    assert package.frozen and package.inspection_requirement(7, 999).template_id == 324
    assert frozen_work_package.fetch(None) is frozen_work_package.UNFROZEN
