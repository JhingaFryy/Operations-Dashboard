"""PPIO centralized planning, Phase 1 (2026-11-26) - the BL-DCMS half.

  * D1: a PPIO Technician holds exactly a PPIO Supervisor's capabilities: web Dashboard, the
    Operations Dashboard handoff, org-wide READS (every section's checksheets and documents), and
    still no checksheet work of any kind. Every other Technician is unchanged.
  * An unplanned visit (Shed In without schedule) offers no work - "Awaiting schedule assignment by
    PPIO." - and refuses creation server-side.
  * Submission re-checks scope: planned, same schedule, an active package requirement; fails closed;
    never touches the draft. Grandfathered rows are not blocked.
"""

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.domain import checksheet_tabs, section_capability as cap
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.locomotive import Locomotive
from app.models import minor_inspection_signoff  # noqa: F401  (tables for the detail read)
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import (
    ChecksheetFieldValue,
    ChecksheetHeaderCreate,
    ChecksheetHeaderUpdate,
    ChecksheetStatus,
    ChecksheetStatusUpdate,
)
from app.security.dependencies import require_supervisor
from app.services import checksheet_service, minor_inspection_service
from app.services import operations_dashboard_client as client_module
from app.services.checksheet_service import (
    authorize_checksheet_access,
    change_checksheet_status,
    create_checksheet,
    get_checksheet_detail,
    get_checksheet_list,
)
from app.services.checksheet_template_applicability_service import resolve_applicable_templates
from app.services.checksheet_work_service import get_checksheet_work
from app.services.visit_schedule_scope import AWAITING_PPIO_MESSAGE
from tests.minor_inspection_fixtures import DATA, seed_section

# Every test here runs the REAL submit-time scope guard (see tests/conftest.py).
pytestmark = pytest.mark.real_submission_scope

STAGES = ("TEST_BEFORE", "SCHEDULE_INSPECTION", "TEST_AFTER")
DAMPERS = "MINSP-M4HR-3PH-DAMPERS_AND_SPHERI_BLOCK"


@pytest.fixture()
def w(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    sections = {n: Section(name=n, code=n) for n in ("SHIFT", "M4-HR", "PPIO", "PPIO-X")}
    sections["PPIO-X"].name = "PPIO Planning (old code)"  # not the PPIO code
    db.add_all(sections.values())
    db.commit()

    def user(i, name, role, section):
        return User(employee_id=f"E{i}", name=name, mobile=f"90000077{i:02d}", email=f"e{i}@x.test",
                    password_hash="x", role=role, is_active=True, section_id=sections[section].id)

    users = {"m4_tech": user(1, "M4 Tech", "Technician", "M4-HR"),
             "m4_tech2": user(2, "M4 Tech 2", "Technician", "M4-HR"),
             "ppio_tech": user(3, "PPIO Tech", "Technician", "PPIO"),
             "ppio_sup": user(4, "PPIO Sup", "Supervisor", "PPIO"),
             "m4_sup": user(5, "M4 Sup", "Supervisor", "M4-HR"),
             "shift_tech": user(6, "Shift Tech", "Technician", "SHIFT"),
             "fake_tech": user(7, "Name-only PPIO", "Technician", "PPIO-X"),
             "admin": user(8, "Admin", "Admin", "SHIFT")}
    users["admin"].section_id = None
    loco = Locomotive(loco_number="30476", loco_model="WAP-7", technology="3_PHASE", is_active=True)
    db.add_all([*users.values(), loco])
    db.commit()
    seed_section(db, DATA / "m4hr_3phase_v1.json", sections["M4-HR"].id, "M4-HR", "MINSP-M4HR-3PH")

    visits, packages, down = {}, {}, {"od": False}

    def active(schedule_family=None):
        if down["od"]:
            raise client_module.OperationsDashboardIntegrationError("down")
        return list(visits.values())

    def frozen(vid):
        if down["od"]:
            raise client_module.OperationsDashboardIntegrationError("down")
        return packages.get(vid, {"shed_visit_id": vid, "frozen": False, "requirements": []})

    monkeypatch.setattr(client_module, "fetch_active_shed_visits", active)
    monkeypatch.setattr(client_module, "fetch_frozen_work_package", frozen)
    yield {"db": db, "s": sections, "u": users, "loco": loco, "visits": visits, "packages": packages, "down": down}
    db.close()


def _visit(w, vid, family="MINOR", variant="IB"):
    w["visits"][vid] = {"shed_visit_id": vid, "loco_number": "30476", "schedule_family": family,
                        "schedule_variant": variant, "status": "IN_SHED", "arrival_at": "2026-11-26T09:00:00+05:30"}


def _freeze(w, vid, variant="IB"):
    _visit(w, vid, variant=variant)
    reqs, n = [], 0
    for stage in STAGES:
        seen = set()
        for row in resolve_applicable_templates(w["db"], "3_PHASE", "MINOR", variant, stage):
            key = row.template.minor_inspection_equipment_id or f"t{row.template_id}"
            if key in seen:
                continue
            seen.add(key)
            n += 1
            reqs.append({"requirement_id": vid * 1000 + n, "workflow_stage_type": stage, "applicability_id": row.id,
                         "template_id": row.template_id, "is_required": row.is_required, "is_active": True,
                         "section_id": row.template.section_id,
                         "minor_inspection_equipment_id": row.template.minor_inspection_equipment_id})
    w["packages"][vid] = {"shed_visit_id": vid, "frozen": True, "package_id": vid,
                          "minor_inspection_configuration_complete": False, "requirements": reqs}
    return w["packages"][vid]


def _dampers(w):
    return w["db"].query(ChecksheetTemplate).filter_by(template_code=DAMPERS).one()


def _payload(w, vid, template, variant="IB", family="MINOR"):
    values = [ChecksheetFieldValue(field_id=cp.template_field_id, value="Done")
              for cp in minor_inspection_service.applicable_checkpoints(w["db"], template.id, variant)
              if cp.field.field_type != "group"]
    return ChecksheetHeaderCreate(
        locomotive_id=w["loco"].id, section_id=w["s"]["M4-HR"].id, template_id=template.id, work_type=variant,
        values=values, shed_visit_id=vid, schedule_family=family, schedule_variant=variant,
        workflow_stage_type="SCHEDULE_INSPECTION")


def _draft(w, vid=500, who="m4_tech"):
    _freeze(w, vid)
    return create_checksheet(w["db"], _payload(w, vid, _dampers(w)), w["u"][who])["id"]


def _submit(w, cid, who="m4_tech"):
    return change_checksheet_status(w["db"], cid, ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), w["u"][who])


def _status(w, cid):
    w["db"].expire_all()
    return w["db"].get(ChecksheetHeader, cid).status


# ------------------------------------------------------------------------------- D1: RBAC --

def test_ppio_membership_is_by_code_and_identical_for_both_roles(w):
    u = w["u"]
    for key in ("ppio_tech", "ppio_sup"):
        assert cap.is_ppio_member(u[key]) and cap.can_read_operations_org_wide(u[key])
        assert cap.can_use_web_dashboard(u[key]) and cap.can_open_operations_dashboard(u[key])
        assert cap.can_manage_locomotives(u[key])
        assert cap.can_perform_checksheet_work(u[key]) is False
        assert checksheet_tabs.allowed_tabs(u[key]) == ("minor", "major", "tbta", "all")
        assert checksheet_tabs.planning_reader(u[key])
        assert require_supervisor(u[key]) is u[key]
    for key in ("m4_tech", "shift_tech", "fake_tech"):
        assert not cap.is_ppio_member(u[key]) and not cap.can_use_web_dashboard(u[key])
        assert not cap.can_open_operations_dashboard(u[key]) and not cap.can_manage_locomotives(u[key])
        assert checksheet_tabs.allowed_tabs(u[key]) == ()
        with pytest.raises(HTTPException):
            require_supervisor(u[key])
    assert cap.can_read_operations_org_wide(u["m4_sup"]) is False
    u["ppio_tech"].is_active = False
    assert not cap.is_ppio_member(u["ppio_tech"]) and not cap.can_use_web_dashboard(u["ppio_tech"])


def test_ppio_technician_reads_every_technicians_checksheets(w):
    cid = _draft(w, who="m4_tech")
    listed = {i["id"] for i in get_checksheet_list(w["db"], current_user=w["u"]["ppio_tech"])["items"]}
    assert cid in listed
    assert get_checksheet_detail(w["db"], cid, w["u"]["ppio_tech"])["id"] == cid
    header = w["db"].get(ChecksheetHeader, cid)
    authorize_checksheet_access(header, w["u"]["ppio_tech"], read_only=True)
    with pytest.raises(HTTPException):
        authorize_checksheet_access(header, w["u"]["ppio_tech"])  # never for a non-read
    # An ordinary Technician still sees only their own.
    assert cid not in {i["id"] for i in get_checksheet_list(w["db"], current_user=w["u"]["m4_tech2"])["items"]}
    with pytest.raises(HTTPException):
        get_checksheet_detail(w["db"], cid, w["u"]["m4_tech2"])


@pytest.mark.parametrize("who", ["ppio_tech", "ppio_sup"])
def test_ppio_performs_no_checksheet_work(w, who):
    cid = _draft(w)
    db, u = w["db"], w["u"][who]
    for call in (lambda: create_checksheet(db, _payload(w, 500, _dampers(w)), u),
                 lambda: checksheet_service.update_checksheet(db, cid, ChecksheetHeaderUpdate(values=[]), u),
                 lambda: checksheet_service.delete_checksheet(db, cid, u),
                 lambda: _submit(w, cid, who),
                 lambda: change_checksheet_status(db, cid, ChecksheetStatusUpdate(status=ChecksheetStatus.APPROVED), u)):
        with pytest.raises(HTTPException) as refused:
            call()
        assert refused.value.status_code == 403
    assert _status(w, cid) == "DRAFT"


# --------------------------------------------------------------------- unplanned visits --

def test_unplanned_visit_offers_no_inspection_work_and_says_why(w):
    _visit(w, 600, family=None, variant=None)
    work = get_checksheet_work(w["db"], 600, w["u"]["m4_tech"])
    assert work.configured is False and work.message == AWAITING_PPIO_MESSAGE
    assert work.test_before is None and work.inspection_items == []
    # Test Before / Test After are independent of PPIO planning (migration 096): SHIFT sees its stage work,
    # never Inspection work, and no schedule is invented for the visit.
    shift = get_checksheet_work(w["db"], 600, w["u"]["shift_tech"])
    assert shift.inspection_items == [] and shift.schedule_family is None and shift.schedule_variant is None
    assert shift.test_before is not None and shift.test_after is not None


@pytest.mark.real_visit_ownership
def test_unplanned_visit_refuses_creation(w):
    _visit(w, 601, family=None, variant=None)
    payload = _payload(w, 601, _dampers(w))
    payload.schedule_family, payload.schedule_variant = None, None
    with pytest.raises(HTTPException) as refused:
        create_checksheet(w["db"], payload, w["u"]["m4_tech"])
    assert refused.value.status_code == 409
    assert refused.value.detail.startswith("Schedule mismatch:") and "PPIO" in refused.value.detail
    assert w["db"].query(ChecksheetHeader).count() == 0


# ------------------------------------------------------------------- submit-time guard --

def test_planned_in_scope_submission_still_succeeds(w):
    cid = _draft(w)
    _submit(w, cid)
    assert _status(w, cid) == "SUBMITTED"


def test_submission_refused_when_requirement_no_longer_active(w):
    cid = _draft(w)
    dampers = _dampers(w)
    for r in w["packages"][500]["requirements"]:
        if r["minor_inspection_equipment_id"] == dampers.minor_inspection_equipment_id:
            r["is_active"] = False
    with pytest.raises(HTTPException) as refused:
        _submit(w, cid)
    assert refused.value.status_code == 409 and refused.value.detail.startswith("Schedule mismatch:")
    assert _status(w, cid) == "DRAFT"  # draft preserved


def test_submission_refused_when_visit_is_unplanned_or_schedule_family_differs(w):
    cid = _draft(w)
    # PPIO Phase 2B: a different FAMILY is never compatible. (A variant change by revision may carry a
    # form as compatible evidence - see tests/test_ppio_phase2b_scope.py.)
    w["visits"][500].update(schedule_family="MAJOR", schedule_variant="TOH")
    with pytest.raises(HTTPException) as refused:
        _submit(w, cid)
    assert refused.value.status_code == 409 and "TOH" in refused.value.detail
    w["visits"][500].update(schedule_family=None, schedule_variant=None)
    with pytest.raises(HTTPException) as refused:
        _submit(w, cid)
    assert refused.value.status_code == 409 and "PPIO" in refused.value.detail
    assert _status(w, cid) == "DRAFT"


def test_submission_fails_closed_when_operations_dashboard_is_down(w):
    cid = _draft(w)
    w["down"]["od"] = True
    with pytest.raises(HTTPException) as refused:
        _submit(w, cid)
    assert refused.value.status_code == 503
    assert _status(w, cid) == "DRAFT"


def test_rejected_checksheet_resubmission_is_guarded_the_same_way(w):
    cid = _draft(w)
    w["db"].get(ChecksheetHeader, cid).status = "REJECTED"
    w["db"].commit()
    _submit(w, cid)
    assert _status(w, cid) == "SUBMITTED"


def test_grandfathered_rows_are_not_blocked(w):
    cid = _draft(w)
    # Visit left the active list (closed): exactly what applied before still applies.
    del w["visits"][500]
    _submit(w, cid)
    assert _status(w, cid) == "SUBMITTED"
    # A visit with no frozen package resolves live, as before.
    cid2 = _draft(w, vid=501)
    del w["packages"][501]
    _submit(w, cid2)
    assert _status(w, cid2) == "SUBMITTED"


def test_optional_and_amc_requirements_do_not_block_submission(w):
    cid = _draft(w)
    dampers = _dampers(w)
    for r in w["packages"][500]["requirements"]:
        if r["minor_inspection_equipment_id"] == dampers.minor_inspection_equipment_id:
            r["is_required"] = False
            r["under_amc"] = True
    _submit(w, cid)
    assert _status(w, cid) == "SUBMITTED"
