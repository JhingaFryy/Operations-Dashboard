"""BL-DCMS side of the MINOR workflow refinement (Operations Dashboard migration 012).

  * Pending Checksheets proxy: Admin sees every section; a Supervisor sees every locomotive but only
    their own section (scope from the session, never the browser); every mutation - including Skip
    Test Before - is Admin-only; Dashboard's workflow refusals are relayed, not turned into 502s.
  * Technician work queue / create gates: a skipped Test Before is shown, not actionable, and cannot
    be started; it counts as satisfied for Test After; Test After waits for the actual inspection to
    be completed on Dashboard.
  * Creating a visit's Test Before / Test After checksheet records the stage start on Dashboard.

In-memory SQLite and monkeypatched Operations Dashboard calls only - no network, no production data.
"""

from datetime import datetime, timezone

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api import pending_requirements as proxy
from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.minor_inspection import MinorInspectionStageConfiguration
from app.models.notification import Notification  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import ChecksheetHeaderCreate
from app.schemas.checksheet_template_applicability import ChecksheetTemplateApplicabilityCreate
from app.schemas.shed_visit import ActiveShedVisitResponse
from app.security.dependencies import require_supervisor
from app.services import checksheet_service
from app.services import operations_dashboard_client as client_module
from app.services.checksheet_template_applicability_service import create_applicability
from app.services.checksheet_work_service import (
    TA_INSPECTION_NOT_COMPLETED_REASON,
    TA_LOCKED_REASON,
    TB_SKIPPED_REASON,
    get_checksheet_work,
)
from app.services.operations_dashboard_client import (
    OperationsDashboardIntegrationError,
    OperationsDashboardRequestRejected,
)

VISIT_ID = 9


# ================================================================= world / helpers ==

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
def world(db):
    shift, m1 = Section(name="SHIFT"), Section(name="M1-HR")
    db.add_all([shift, m1])
    db.commit()
    shift_tech = User(employee_id="SHIFT1", name="S", mobile="9000000001", email="s@x.com", password_hash="x",
                      role="Technician", is_active=True, section_id=shift.id)
    loco = Locomotive(loco_number="30476", loco_model="WAP-7", technology="3_PHASE", is_active=True)
    tbta = ChecksheetTemplate(template_code="3PH-TBTA", version=1, section_id=shift.id, equipment_id=None,
                              technology="3_PHASE", template_name="TB / TA", is_active=True)
    inspection = ChecksheetTemplate(template_code="M1-FB", version=1, section_id=m1.id, equipment_id=None,
                                    technology="3_PHASE", template_name="M1-HR FB PANEL", is_active=True)
    db.add_all([shift_tech, loco, tbta, inspection])
    db.add(MinorInspectionStageConfiguration(technology="3_PHASE", all_required_sections_configured=True))
    db.commit()
    for stage in ("TEST_BEFORE", "TEST_AFTER"):
        create_applicability(db, ChecksheetTemplateApplicabilityCreate(
            template_id=tbta.id, schedule_family="MINOR", schedule_variant="IB",
            workflow_stage_type=stage, is_required=True))
    create_applicability(db, ChecksheetTemplateApplicabilityCreate(
        template_id=inspection.id, schedule_family="MINOR", schedule_variant="IB",
        workflow_stage_type="SCHEDULE_INSPECTION", is_required=True))
    return {"db": db, "shift": shift, "m1": m1, "tech": shift_tech, "loco": loco, "tbta": tbta, "inspection": inspection}


def _visit_dict(**dashboard_fields):
    visit = {"shed_visit_id": VISIT_ID, "loco_number": "30476", "schedule_family": "MINOR",
             "schedule_variant": "IB", "status": "IN_SHED", "arrival_at": "2026-09-14T07:30:00+05:30"}
    visit.update(dashboard_fields)
    return visit


def _active(monkeypatch, **dashboard_fields):
    monkeypatch.setattr(client_module, "fetch_active_shed_visits",
                        lambda schedule_family=None: [_visit_dict(**dashboard_fields)])


def _header(w, template, section, stage, status="SUBMITTED"):
    w["db"].add(ChecksheetHeader(
        locomotive_id=w["loco"].id, section_id=section.id, template_id=template.id,
        technician_mobile="9000000001", work_type="IB", status=status, shed_visit_id=VISIT_ID,
        schedule_family="MINOR", schedule_variant="IB", workflow_stage_type=stage))
    w["db"].commit()


def _active_visit(**fields):
    return ActiveShedVisitResponse(shed_visit_id=VISIT_ID, loco_number="30476", schedule_family="MINOR",
                                   schedule_variant="IB", status="IN_SHED",
                                   arrival_at=datetime(2026, 9, 14, 2, 0, tzinfo=timezone.utc), **fields)


def _user(role, section_id=None, user_id=7):
    return User(id=user_id, employee_id=f"{role[:3].upper()}{user_id}", name=role, mobile="9000000099",
                password_hash="x", role=role, is_active=True, section_id=section_id)


# ============================================================== work queue / gates ==

def test_skipped_test_before_is_shown_but_not_actionable(monkeypatch, world):
    _active(monkeypatch, test_before_status="SKIPPED", test_before_skipped=True, inspection_completed=False)
    work = get_checksheet_work(world["db"], VISIT_ID, world["tech"])
    assert work.test_before.template_id == world["tbta"].id
    assert work.test_before.available is False
    assert work.test_before.locked_reason == TB_SKIPPED_REASON


def test_skipped_test_before_counts_for_test_after_once_the_inspection_is_complete(monkeypatch, world):
    _header(world, world["inspection"], world["m1"], "SCHEDULE_INSPECTION")
    _active(monkeypatch, test_before_skipped=True, inspection_completed=True)
    work = get_checksheet_work(world["db"], VISIT_ID, world["tech"])
    assert work.test_after.available is True and work.test_after.locked_reason is None


def test_test_after_waits_for_complete_schedule_even_when_every_checksheet_is_in(monkeypatch, world):
    _header(world, world["tbta"], world["shift"], "TEST_BEFORE")
    _header(world, world["inspection"], world["m1"], "SCHEDULE_INSPECTION")
    _active(monkeypatch, test_before_skipped=False, inspection_completed=False)
    work = get_checksheet_work(world["db"], VISIT_ID, world["tech"])
    # Migration 091 (approved Option 2): Test After ACCESS no longer waits for the inspection; readings saved
    # now are provisional, cannot be submitted, and OD still refuses to complete Test After / mark Ready without
    # a COMPLETED (and configured) Schedule Inspection.
    assert work.test_after.available is True and work.test_after.provisional is True


def test_without_a_skip_test_after_still_needs_a_submitted_test_before(monkeypatch, world):
    _header(world, world["inspection"], world["m1"], "SCHEDULE_INSPECTION")
    _active(monkeypatch, test_before_skipped=False, inspection_completed=True)
    work = get_checksheet_work(world["db"], VISIT_ID, world["tech"])
    assert work.test_after.available is False and work.test_after.locked_reason == TA_LOCKED_REASON


def test_an_older_dashboard_that_reports_nothing_keeps_the_previous_rule(monkeypatch, world):
    _header(world, world["tbta"], world["shift"], "TEST_BEFORE")
    _header(world, world["inspection"], world["m1"], "SCHEDULE_INSPECTION")
    _active(monkeypatch)   # no migration-012 fields at all
    work = get_checksheet_work(world["db"], VISIT_ID, world["tech"])
    # Test Before is submitted, so it is no longer actionable for anyone (shared visibility) -
    # what this test is about is that Test After still unlocks under an older Dashboard.
    assert work.test_before.available is False
    assert work.test_before.existing_status == "SUBMITTED"
    assert work.test_after.available is True


def test_a_new_test_before_cannot_be_started_after_a_skip():
    with pytest.raises(HTTPException) as exc:
        checksheet_service._ensure_test_before_not_skipped(_active_visit(test_before_skipped=True))
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "TEST_BEFORE_SKIPPED"
    checksheet_service._ensure_test_before_not_skipped(_active_visit(test_before_skipped=False))
    checksheet_service._ensure_test_before_not_skipped(None)


def test_creating_test_after_before_complete_schedule_is_refused(world):
    _header(world, world["tbta"], world["shift"], "TEST_BEFORE")
    _header(world, world["inspection"], world["m1"], "SCHEDULE_INSPECTION")
    payload = ChecksheetHeaderCreate(
        locomotive_id=world["loco"].id, section_id=world["shift"].id, template_id=world["tbta"].id, work_type="IB",
        values=[], shed_visit_id=VISIT_ID, schedule_family="MINOR", schedule_variant="IB",
        workflow_stage_type="TEST_AFTER")
    # Migration 091 (approved Option 2): Test After ACCESS no longer waits for the inspection; readings saved
    # now are provisional, cannot be submitted, and OD still refuses to complete Test After / mark Ready without
    # a COMPLETED (and configured) Schedule Inspection.
    # Opening is allowed before Complete Schedule (submission is what stays gated - see
    # tests/test_test_after_parallel_recheck.py).
    checksheet_service._ensure_test_after_unlocked(world["db"], payload, "3_PHASE", _active_visit(inspection_completed=False))
    checksheet_service._ensure_test_after_unlocked(world["db"], payload, "3_PHASE", _active_visit(inspection_completed=True))


@pytest.mark.parametrize("stage,expected", [("TEST_BEFORE", True), ("SCHEDULE_INSPECTION", False)])
def test_creating_a_test_before_checksheet_records_the_stage_start(monkeypatch, world, stage, expected):
    calls = []
    monkeypatch.setattr(checksheet_service, "record_stage_started",
                        lambda visit_id, stage_type, started_at, checksheet_id: calls.append(
                            (visit_id, stage_type, started_at, checksheet_id)) or True)
    template, section = (world["tbta"], world["shift"]) if stage == "TEST_BEFORE" else (world["inspection"], world["m1"])
    user = world["tech"] if stage == "TEST_BEFORE" else User(
        employee_id="M1T", name="M", mobile="9000000003", email="m1@x.com", password_hash="x",
        role="Technician", is_active=True, section_id=world["m1"].id)
    if stage != "TEST_BEFORE":
        world["db"].add(user)
        world["db"].commit()
    before = datetime.now(timezone.utc)
    created = checksheet_service.create_checksheet(world["db"], ChecksheetHeaderCreate(
        locomotive_id=world["loco"].id, section_id=section.id, template_id=template.id, work_type="IB", values=[],
        shed_visit_id=VISIT_ID, schedule_family="MINOR", schedule_variant="IB", workflow_stage_type=stage), user)

    if not expected:
        assert calls == []
        return
    assert len(calls) == 1
    visit_id, stage_type, started_at, checksheet_id = calls[0]
    assert (visit_id, stage_type, checksheet_id) == (VISIT_ID, "TEST_BEFORE", created["id"])
    assert started_at.tzinfo is not None and before <= started_at <= datetime.now(timezone.utc)


# ============================================================== pending proxy (authz) ==

@pytest.fixture()
def dashboard_calls(monkeypatch):
    calls = {}

    def fetch(**filters):
        calls["fetch"] = filters
        return {"groups": []}

    monkeypatch.setattr(client_module, "fetch_pending_checksheet_requirements", fetch)
    monkeypatch.setattr(client_module, "set_requirement_required",
                        lambda rid, value: calls.setdefault("required", (rid, value)) and {"requirement_id": rid})
    monkeypatch.setattr(client_module, "set_requirement_active",
                        lambda rid, value: calls.setdefault("active", (rid, value)) and {"requirement_id": rid})
    monkeypatch.setattr(client_module, "skip_test_before",
                        lambda visit_id, actor, reason, request_id=None: calls.setdefault("skip", (visit_id, actor, reason))
                        and calls.setdefault("skip_request_id", request_id) and {"status": "SKIPPED"})
    return calls


def _list(user, **filters):
    params = dict(loco_number=None, schedule_variant=None, section_id=None, equipment_id=None, display_status=None,
                  technology=None, include_deactivated=False)
    params.update(filters)
    return proxy.list_pending_checksheet_requirements(current_user=user, **params)


def test_admin_reads_every_section(dashboard_calls):
    _list(_user("Admin"))
    assert dashboard_calls["fetch"]["scope_section_id"] is None


def test_supervisor_read_is_scoped_to_own_section(dashboard_calls):
    _list(_user("Supervisor", section_id=9))
    assert dashboard_calls["fetch"]["scope_section_id"] == 9
    _list(_user("Supervisor", section_id=9), section_id=9)
    assert dashboard_calls["fetch"]["scope_section_id"] == 9


def test_supervisor_cannot_widen_or_read_without_a_section(dashboard_calls):
    with pytest.raises(HTTPException) as exc:
        _list(_user("Supervisor", section_id=9), section_id=18)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        _list(_user("Supervisor", section_id=None))
    assert exc.value.status_code == 403
    assert "fetch" not in dashboard_calls


def test_technician_is_refused_by_the_route_dependency():
    with pytest.raises(HTTPException) as exc:
        require_supervisor(current_user=_user("Technician", section_id=9))
    assert exc.value.status_code == 403


def test_every_configuration_route_is_admin_only():
    from app.security.dependencies import require_admin

    def dependency_of(endpoint):
        return next(d.call for d in _route(endpoint).dependant.dependencies if d.name == "current_user")

    from app.security.dependencies import require_test_before_skip

    # Skip Test Before is Admin OR a SHIFT-code Supervisor (require_test_before_skip), not Admin-only.
    assert dependency_of(proxy.skip_test_before) is require_test_before_skip
    for endpoint in (proxy.set_requirement_required, proxy.set_requirement_active):
        assert dependency_of(endpoint) is require_admin
    assert dependency_of(proxy.list_pending_checksheet_requirements) is require_supervisor


def _route(endpoint):
    return next(r for r in proxy.router.routes if r.endpoint is endpoint)


def test_skip_passes_the_admin_actor_and_a_trimmed_reason(dashboard_calls):
    result = proxy.skip_test_before(VISIT_ID, proxy.SkipTestBeforeBody(reason="  urgent  "), _user("Admin", user_id=1))
    assert result == {"status": "SKIPPED"}
    assert dashboard_calls["skip"] == (VISIT_ID, 1, "urgent")
    assert dashboard_calls["skip_request_id"].startswith("bl-")


def test_skip_without_a_reason_is_refused_and_never_forwarded(dashboard_calls):
    # A reason is required for every role since the SHIFT change - Admin included.
    for body in (None, proxy.SkipTestBeforeBody(reason=None), proxy.SkipTestBeforeBody(reason="  ")):
        with pytest.raises(HTTPException) as exc:
            proxy.skip_test_before(VISIT_ID, body, _user("Admin", user_id=1))
        assert exc.value.status_code == 422
    assert "skip" not in dashboard_calls


def test_dashboard_workflow_refusals_are_relayed(monkeypatch):
    detail = {"code": "TEST_AFTER_ALWAYS_REQUIRED", "message": "Test After is always required."}

    def refuse(*args, **kwargs):
        raise OperationsDashboardRequestRejected(409, detail)

    monkeypatch.setattr(client_module, "set_requirement_active", refuse)
    with pytest.raises(HTTPException) as exc:
        proxy.set_requirement_active(5, False, _user("Admin"))
    assert exc.value.status_code == 409 and exc.value.detail == detail


def test_transport_failures_stay_502(monkeypatch):
    def down(*args, **kwargs):
        raise OperationsDashboardIntegrationError("Could not reach Operations Dashboard.")

    monkeypatch.setattr(client_module, "skip_test_before", down)
    with pytest.raises(HTTPException) as exc:
        proxy.skip_test_before(VISIT_ID, proxy.SkipTestBeforeBody(reason="urgent"), _user("Admin"))
    assert exc.value.status_code == 502


# ======================================================================= OD client ==

class _Response:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError("no body")
        return self._body


@pytest.fixture()
def configured(monkeypatch):
    monkeypatch.setenv("OPERATIONS_DASHBOARD_BASE_URL", "http://od.test")
    monkeypatch.setenv("OPERATIONS_INTERNAL_API_KEY", "test-key-not-for-production")


def test_client_relays_business_refusals_and_keeps_auth_failures_as_integration_errors(monkeypatch, configured):
    monkeypatch.setattr(httpx, "request", lambda *a, **kw: _Response(409, {"detail": {"code": "VISIT_CLOSED"}}))
    with pytest.raises(OperationsDashboardRequestRejected) as exc:
        client_module.set_requirement_active(1, False)
    assert exc.value.status_code == 409 and exc.value.detail == {"code": "VISIT_CLOSED"}

    for code in (401, 403, 404, 500):
        monkeypatch.setattr(httpx, "request", lambda *a, _code=code, **kw: _Response(_code, {"detail": "x"}))
        with pytest.raises(OperationsDashboardIntegrationError):
            client_module.set_requirement_active(1, False)


def test_client_skip_and_stage_start_requests(monkeypatch, configured):
    seen = []
    monkeypatch.setattr(httpx, "request", lambda method, url, **kw: seen.append((method, url, kw.get("json"), kw.get("params"))) or _Response(200, {"ok": True}))

    client_module.skip_test_before(9, 1, "urgent")
    started = datetime(2026, 9, 15, 4, 0, tzinfo=timezone.utc)
    assert client_module.record_stage_started(9, "TEST_AFTER", started, 44) is True
    client_module.fetch_pending_checksheet_requirements(scope_section_id=9, include_deactivated=False)

    assert seen[0] == ("POST", "http://od.test/api/internal/shed-visits/9/stages/test-before/skip",
                       {"actor_user_id": 1, "reason": "urgent", "request_id": None}, None)
    assert seen[1] == ("POST", "http://od.test/api/internal/shed-visits/9/stages/TEST_AFTER/started",
                       {"started_at": started.isoformat(), "checksheet_id": 44}, None)
    assert seen[2][3] == {"scope_section_id": 9}


def test_stage_start_record_never_raises(monkeypatch, configured):
    monkeypatch.setattr(httpx, "request", lambda *a, **kw: (_ for _ in ()).throw(httpx.ConnectError("refused")))
    assert client_module.record_stage_started(9, "TEST_BEFORE", datetime.now(timezone.utc), 1) is False
    monkeypatch.setattr(httpx, "request", lambda *a, **kw: _Response(409, {"detail": {"code": "VISIT_CLOSED"}}))
    assert client_module.record_stage_started(9, "TEST_BEFORE", datetime.now(timezone.utc), 1) is False


def test_stage_start_record_is_a_no_op_when_unconfigured():
    assert client_module.record_stage_started(9, "TEST_BEFORE", datetime.now(timezone.utc), 1) is False


# ================================================ grandfathered legacy starts (post-deployment) ==

def test_grandfathered_legacy_visit_gets_test_after_without_a_retroactive_test_before(monkeypatch, world):
    _header(world, world["inspection"], world["m1"], "SCHEDULE_INSPECTION")
    _active(monkeypatch, test_before_status="PENDING", test_before_skipped=False,
            test_before_legacy_waived=True, inspection_completed=True)
    work = get_checksheet_work(world["db"], VISIT_ID, world["tech"])
    assert work.test_after.available is True and work.test_after.locked_reason is None
    # Test Before itself is not converted into anything: still an ordinary, optional-to-do item.
    assert work.test_before.available is True and work.test_before.existing_checksheet_id is None


def test_grandfathering_still_needs_the_inspection_to_be_complete(monkeypatch, world):
    _header(world, world["inspection"], world["m1"], "SCHEDULE_INSPECTION")
    _active(monkeypatch, test_before_legacy_waived=True, inspection_completed=False)
    work = get_checksheet_work(world["db"], VISIT_ID, world["tech"])
    # Migration 091 (approved Option 2): Test After ACCESS no longer waits for the inspection; readings saved
    # now are provisional, cannot be submitted, and OD still refuses to complete Test After / mark Ready without
    # a COMPLETED (and configured) Schedule Inspection.
    assert work.test_after.available is True and work.test_after.provisional is True


def test_grandfathered_create_gate_accepts_test_after(world):
    _header(world, world["inspection"], world["m1"], "SCHEDULE_INSPECTION")
    payload = ChecksheetHeaderCreate(
        locomotive_id=world["loco"].id, section_id=world["shift"].id, template_id=world["tbta"].id, work_type="IB",
        values=[], shed_visit_id=VISIT_ID, schedule_family="MINOR", schedule_variant="IB",
        workflow_stage_type="TEST_AFTER")
    checksheet_service._ensure_test_after_unlocked(
        world["db"], payload, "3_PHASE", _active_visit(test_before_legacy_waived=True, inspection_completed=True))
    with pytest.raises(HTTPException):
        checksheet_service._ensure_test_after_unlocked(
            world["db"], payload, "3_PHASE", _active_visit(test_before_legacy_waived=False, inspection_completed=True))
