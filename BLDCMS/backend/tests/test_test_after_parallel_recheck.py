"""Parallel Minor Inspection and Test After - engineering gate B3 with post-recheck invalidation (migration 091).

Access: Test After opens once Test Before is satisfied (completed per BL forms AND Dashboard's stage, or
officially skipped). Readings are final only against Operations Dashboard's CURRENT maintenance state
(inspection stage COMPLETED + every blocking defect attended, fingerprinted by a digest). Provisional or
stale readings need a field-by-field SHIFT Supervisor recheck; submission stamps the evidence digest; any
later maintenance change invalidates it for signing (and, on Dashboard, for Test After completion, Ready and
Shed Out); a confirm-only, audited revalidation restores it without rewriting readings or signatures.
In-memory SQLite, Operations Dashboard monkeypatched - no network, no production data.
"""

from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.activity_log import ActivityLog
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_value import ChecksheetValue
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.minor_inspection import MinorInspectionStageConfiguration
from app.models.notification import Notification  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import ChecksheetFieldValue, ChecksheetHeaderCreate, ChecksheetHeaderUpdate, ChecksheetStatusUpdate
from app.schemas.checksheet_template_applicability import ChecksheetTemplateApplicabilityCreate
from app.services import checksheet_service
from app.services import operations_dashboard_client as client_module
from app.services import test_after_recheck_service as recheck
from app.services.checksheet_template_applicability_service import create_applicability
from app.services.checksheet_work_service import TA_LOCKED_REASON, get_checksheet_work
from app.services.operations_dashboard_client import OperationsDashboardIntegrationError

# The real visit-ownership gate (not conftest's bypass): these tests are about Dashboard's visit state.
pytestmark = pytest.mark.real_visit_ownership

VISIT_ID = 9
INSPECTED_AT = "2026-09-14T10:00:00+05:30"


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
def w(db, monkeypatch):
    shift, m1, ppio = Section(name="SHIFT", code="SHIFT"), Section(name="M1-HR", code="M1-HR"), Section(name="PPIO", code="PPIO")
    db.add_all([shift, m1, ppio])
    db.commit()
    mk = lambda emp, mobile, role, sec, active=True: User(employee_id=emp, name=emp, mobile=mobile, email=f"{emp}@x.com",
                                                           password_hash="x", role=role, is_active=active, section_id=sec)
    users = {"tech": mk("SHIFT1", "9000000001", "Technician", shift.id), "tech2": mk("SHIFT2", "9000000002", "Technician", shift.id),
             "shiftsup": mk("SSUP", "9000000003", "Supervisor", shift.id), "m1sup": mk("M1SUP", "9000000004", "Supervisor", m1.id),
             "ppio": mk("PPIO", "9000000005", "Supervisor", ppio.id), "admin": mk("ADM", "9000000006", "Admin", None),
             "oldsup": mk("OLDS", "9000000007", "Supervisor", shift.id, active=False)}
    loco = Locomotive(loco_number="30476", loco_model="WAP-7", technology="3_PHASE", is_active=True)
    tbta = ChecksheetTemplate(template_code="3PH-TBTA", version=1, section_id=shift.id, equipment_id=None,
                              technology="3_PHASE", template_name="TB / TA", is_active=True)
    inspection = ChecksheetTemplate(template_code="M1-FB", version=1, section_id=m1.id, equipment_id=None,
                                    technology="3_PHASE", template_name="M1-HR FB PANEL", is_active=True)
    db.add_all(list(users.values()) + [loco, tbta, inspection])
    db.add(MinorInspectionStageConfiguration(technology="3_PHASE", all_required_sections_configured=True))
    db.commit()
    f1 = TemplateField(template_id=tbta.id, field_key="insulation", field_label="Insulation", field_type="text", required=True, display_order=1, is_active=True)
    f2 = TemplateField(template_id=tbta.id, field_key="pressure", field_label="Brake pressure", field_type="text", required=True, display_order=2, is_active=True)
    db.add_all([f1, f2])
    db.commit()
    for stage in ("TEST_BEFORE", "TEST_AFTER"):
        create_applicability(db, ChecksheetTemplateApplicabilityCreate(
            template_id=tbta.id, schedule_family="MINOR", schedule_variant="IB", workflow_stage_type=stage, is_required=True))
    create_applicability(db, ChecksheetTemplateApplicabilityCreate(
        template_id=inspection.id, schedule_family="MINOR", schedule_variant="IB",
        workflow_stage_type="SCHEDULE_INSPECTION", is_required=True))
    monkeypatch.setattr(checksheet_service, "record_stage_started", lambda *a, **k: True)
    monkeypatch.setattr(checksheet_service, "reconcile_shed_visit", lambda *a, **k: True)
    return {"db": db, "shift": shift, "m1": m1, "loco": loco, "tbta": tbta, "inspection": inspection, "f1": f1, "f2": f2, **users}


D1, D2 = "m1:" + "a" * 40, "m1:" + "b" * 40


def _maint(monkeypatch, complete=True, digest=D1, reasons=None, unresolved=()):
    state = {"shed_visit_id": VISIT_ID, "complete": complete, "digest": digest,
             "inspection_stage_status": "COMPLETED" if complete else "IN_PROGRESS",
             "unresolved_booking_ids": list(unresolved),
             "reasons": reasons if reasons is not None else ([] if complete else ["INSPECTION_NOT_COMPLETED"])}
    monkeypatch.setattr(client_module, "fetch_maintenance_state", lambda shed_visit_id: dict(state))


def _maint_down(monkeypatch):
    def down(shed_visit_id):
        raise OperationsDashboardIntegrationError("refused")
    monkeypatch.setattr(client_module, "fetch_maintenance_state", down)


def _dash(monkeypatch, maint=None, **fields):
    """The visit Dashboard reports. Unless `maint` says otherwise the maintenance state follows the inspection
    flag: Complete Schedule recorded -> complete under D1 (tests of the B3 difference pass `maint`)."""
    visit = {"shed_visit_id": VISIT_ID, "loco_number": "30476", "schedule_family": "MINOR", "schedule_variant": "IB",
             "status": "IN_SHED", "arrival_at": "2026-09-14T07:30:00+05:30"}
    visit.update(fields)
    monkeypatch.setattr(client_module, "fetch_active_shed_visits", lambda schedule_family=None: [visit])
    if maint is None:
        _maint(monkeypatch, complete=bool(fields.get("inspection_completed")))
    else:
        _maint(monkeypatch, **maint)


def _dash_down(monkeypatch):
    def down(schedule_family=None):
        raise OperationsDashboardIntegrationError("refused")
    monkeypatch.setattr(client_module, "fetch_active_shed_visits", down)
    _maint_down(monkeypatch)


TB_DONE = dict(test_before_status="COMPLETED", test_before_skipped=False)
INSPECTING = dict(inspection_completed=False, inspection_completed_at=None)
INSPECTED = dict(inspection_completed=True, inspection_completed_at=INSPECTED_AT)


def _tb(w, status="SUBMITTED"):
    w["db"].add(ChecksheetHeader(locomotive_id=w["loco"].id, section_id=w["shift"].id, template_id=w["tbta"].id,
                                 technician_mobile="9000000001", work_type="IB", status=status, shed_visit_id=VISIT_ID,
                                 schedule_family="MINOR", schedule_variant="IB", workflow_stage_type="TEST_BEFORE"))
    w["db"].commit()


def _values(w, a="500", b="5.0"):
    return [ChecksheetFieldValue(field_id=w["f1"].id, value=a), ChecksheetFieldValue(field_id=w["f2"].id, value=b)]


def _create_ta(w, status=None, values=None, user=None):
    payload = dict(locomotive_id=w["loco"].id, section_id=w["shift"].id, template_id=w["tbta"].id, work_type="IB",
                   values=values if values is not None else _values(w), shed_visit_id=VISIT_ID, schedule_family="MINOR",
                   schedule_variant="IB", workflow_stage_type="TEST_AFTER")
    if status:
        payload["status"] = status
    return checksheet_service.create_checksheet(w["db"], ChecksheetHeaderCreate(**payload), user or w["tech"])


def _submit(w, cid, user=None):
    return checksheet_service.change_checksheet_status(w["db"], cid, ChecksheetStatusUpdate(status="SUBMITTED"), user or w["tech"])


def _header_row(w, cid):
    w["db"].expire_all()
    return w["db"].get(ChecksheetHeader, cid)


def _fields(w, **over):
    out = [recheck.TestAfterRecheckField(field_id=w["f1"].id, value="500", decision="CONFIRMED"),
           recheck.TestAfterRecheckField(field_id=w["f2"].id, value="5.0", decision="CONFIRMED")]
    for i, (k, v) in enumerate(over.items()):
        pass
    return out


def _logs(w, action):
    w["db"].expire_all()
    return w["db"].query(ActivityLog).filter_by(action=action).all()


def _code(exc):
    d = exc.value.detail
    return d.get("code") if isinstance(d, dict) else d


# ----------------------------------------------------------------- access: Test Before gate (1-7) --

@pytest.mark.parametrize("tb_forms,dash,available", [
    (None, dict(test_before_status="PENDING"), False),                 # 1. Test Before pending
    ("DRAFT", dict(test_before_status="IN_PROGRESS"), False),          # 2. in progress (draft only)
    ("SUBMITTED", dict(test_before_status="IN_PROGRESS"), False),      # forms in, Dashboard stage not completed
    ("SUBMITTED", TB_DONE, True),                                      # 3. completed
    (None, dict(test_before_status="SKIPPED", test_before_skipped=True), True),   # 4-6. officially skipped
])
def test_test_after_opens_exactly_when_test_before_is_satisfied(monkeypatch, w, tb_forms, dash, available):
    if tb_forms:
        _tb(w, tb_forms)
    _dash(monkeypatch, **dash, **INSPECTING)
    work = get_checksheet_work(w["db"], VISIT_ID, w["tech"])
    assert work.test_after.available is available
    if available:
        assert work.test_after.provisional is True and work.test_after.final_submission_note
        assert _create_ta(w)["status"] == "DRAFT"
    else:
        assert work.test_after.locked_reason == TA_LOCKED_REASON
        with pytest.raises(HTTPException) as exc:
            _create_ta(w)
        assert exc.value.status_code == 409 and _code(exc) == "TEST_AFTER_LOCKED"


def test_a_forged_skip_cannot_unlock_test_after(monkeypatch, w):
    # 7. The client can say nothing about Test Before: only Dashboard's state (server-to-server) counts.
    _dash(monkeypatch, test_before_status="PENDING", test_before_skipped=False, **INSPECTING)
    with pytest.raises(HTTPException) as exc:
        _create_ta(w)
    assert _code(exc) == "TEST_AFTER_LOCKED"


@pytest.mark.parametrize("inspection", [dict(INSPECTING), dict(INSPECTED)])
def test_test_after_is_available_whatever_the_inspection_state(monkeypatch, w, inspection):
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **inspection)               # 8-10
    work = get_checksheet_work(w["db"], VISIT_ID, w["tech"])
    assert work.test_after.available is True
    assert work.test_after.provisional is (not inspection["inspection_completed"])


# ---------------------------------------------------------------- provisional readings and submission --

def _assert_provisional(w, cid, out, reason=None):
    """2026-11-24 rule: an early submission succeeds but is PROVISIONAL - stamped, audited with its exact readings,
    and never final (Operations Dashboard never counts it; signing refuses it) until a SHIFT revalidation."""
    h = _header_row(w, cid)
    assert out["status"] == "SUBMITTED" and out["ta_submission_provisional"] is True
    assert h.status == "SUBMITTED" and h.ta_evidence_basis == recheck.PROVISIONAL_EVIDENCE
    logs = [l for l in _logs(w, recheck.ACTION_SUBMITTED_PROVISIONALLY) if l.entity_id == cid]
    assert logs and logs[-1].new_value["values"] == {str(v.field_id): v.field_value for v in
                                                     w["db"].query(ChecksheetValue).filter_by(checksheet_id=cid)}
    if reason:
        assert reason in logs[-1].activity_metadata["reasons"]
    return h


def test_readings_saved_before_the_inspection_are_provisional_and_their_submission_is_provisional(monkeypatch, w):
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **INSPECTING)
    cid = _create_ta(w)["id"]
    assert _header_row(w, cid).ta_provisional_at is not None
    out = _submit(w, cid)                                    # 2026-11-24: allowed before the inspection
    h = _assert_provisional(w, cid, out, "INSPECTION_NOT_COMPLETED")
    assert h.ta_values_basis is None                         # the readings are still not final


def test_create_and_submit_before_the_inspection_is_provisional(monkeypatch, w):
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **INSPECTING)
    out = _create_ta(w, status="SUBMITTED")
    _assert_provisional(w, out["id"], out, "INSPECTION_NOT_COMPLETED")


def test_readings_first_entered_after_the_inspection_need_no_recheck(monkeypatch, w):
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **INSPECTED)
    cid = _create_ta(w)["id"]
    assert _header_row(w, cid).ta_provisional_at is None
    assert _submit(w, cid)["status"] == "SUBMITTED"


def test_an_unverifiable_inspection_state_is_treated_as_provisional(monkeypatch, w):
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **INSPECTED)
    cid = _create_ta(w, values=[])["id"]                      # created after the inspection, empty
    _dash_down(monkeypatch)
    checksheet_service.update_checksheet(w["db"], cid, ChecksheetHeaderUpdate(values=_values(w)), w["tech"])
    assert _header_row(w, cid).ta_provisional_at is not None  # fail closed: unverifiable = provisional
    assert _header_row(w, cid).ta_values_basis is None
    out = _submit(w, cid)                                     # cannot confirm the state: never final
    _assert_provisional(w, cid, out, "OPERATIONS_DASHBOARD_UNAVAILABLE")


def test_editing_provisional_readings_before_the_recheck_preserves_the_originals(monkeypatch, w):
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **INSPECTING)
    cid = _create_ta(w, values=_values(w, "480", "4.8"))["id"]
    _dash(monkeypatch, **TB_DONE, **INSPECTED)
    checksheet_service.update_checksheet(w["db"], cid, ChecksheetHeaderUpdate(values=_values(w, "500", "5.0")), w["tech"])
    (log,) = _logs(w, recheck.ACTION_PROVISIONAL_VALUES_REPLACED)
    assert log.entity_id == cid
    assert log.old_value["values"] == {str(w["f1"].id): "480", str(w["f2"].id): "4.8"}
    assert log.new_value["values"] == {str(w["f1"].id): "500", str(w["f2"].id): "5.0"}
    # Re-saving is never a substitute for the SHIFT Supervisor recheck (no blind confirmation by edit):
    # submitted now, it is provisional even though maintenance is complete.
    assert _header_row(w, cid).ta_values_basis is None
    _assert_provisional(w, cid, _submit(w, cid), "READINGS_PREDATE_CURRENT_MAINTENANCE_STATE")


# ------------------------------------------------------------------------------------ the recheck --

def _provisional(monkeypatch, w):
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **INSPECTING)
    cid = _create_ta(w)["id"]
    _dash(monkeypatch, **TB_DONE, **INSPECTED)
    return cid


def _req(w, f1=("500", "CONFIRMED"), f2=("5.2", "UPDATED"), remarks="Brake pressure re-measured after the brake work"):
    fields = []
    if f1:
        fields.append(recheck.TestAfterRecheckField(field_id=w["f1"].id, value=f1[0], decision=f1[1]))
    if f2:
        fields.append(recheck.TestAfterRecheckField(field_id=w["f2"].id, value=f2[0], decision=f2[1]))
    return recheck.TestAfterRecheckRequest(fields=fields, remarks=remarks)


def test_recheck_is_refused_before_the_inspection_is_complete(monkeypatch, w):
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **INSPECTING)
    cid = _create_ta(w)["id"]
    with pytest.raises(HTTPException) as exc:
        recheck.recheck_test_after(w["db"], cid, _req(w), w["shiftsup"])
    assert exc.value.status_code == 409 and _code(exc) == "MAINTENANCE_NOT_COMPLETE"
    assert "INSPECTION_NOT_COMPLETED" in exc.value.detail["reasons"]


@pytest.mark.parametrize("who", ["tech", "tech2", "m1sup", "ppio", "admin", "oldsup"])
def test_only_an_active_shift_supervisor_may_authorise_the_recheck(monkeypatch, w, who):
    # SHIFT Technicians (even the owner) enter and update draft readings but cannot authorise the recheck.
    cid = _provisional(monkeypatch, w)
    with pytest.raises(HTTPException) as exc:
        recheck.recheck_test_after(w["db"], cid, _req(w), w[who])
    assert exc.value.status_code == 403
    assert _header_row(w, cid).ta_recheck_confirmed_at is None and _logs(w, recheck.ACTION_RECHECK_CONFIRMED) == []


@pytest.mark.parametrize("req_kw,code", [
    (dict(f2=None), "RECHECK_INCOMPLETE"),                          # a provisional reading not reviewed
    (dict(f1=("501", "CONFIRMED")), "RECHECK_DECISION_MISMATCH"),   # "confirmed" but changed
    (dict(f2=("5.0", "UPDATED")), "RECHECK_DECISION_MISMATCH"),     # "updated" but unchanged
])
def test_the_recheck_is_never_a_blind_acknowledgement(monkeypatch, w, req_kw, code):
    cid = _provisional(monkeypatch, w)
    with pytest.raises(HTTPException) as exc:
        recheck.recheck_test_after(w["db"], cid, _req(w, **req_kw), w["shiftsup"])
    assert exc.value.status_code == 422 and _code(exc) == code
    assert _header_row(w, cid).ta_recheck_confirmed_at is None


@pytest.mark.parametrize("who", ["shiftsup"])
def test_a_shift_recheck_reviews_updates_preserves_and_then_allows_submission(monkeypatch, w, who):
    cid = _provisional(monkeypatch, w)
    out = recheck.recheck_test_after(w["db"], cid, _req(w), w[who])
    h = _header_row(w, cid)
    assert h.ta_recheck_confirmed_at is not None and h.ta_recheck_confirmed_by == w[who].id and out["ta_recheck_required"] is False
    values = {v.field_id: v.field_value for v in w["db"].query(ChecksheetValue).filter_by(checksheet_id=cid)}
    assert values == {w["f1"].id: "500", w["f2"].id: "5.2"}
    (log,) = _logs(w, recheck.ACTION_RECHECK_CONFIRMED)
    assert log.old_value["provisional_values"] == {str(w["f1"].id): "500", str(w["f2"].id): "5.0"}   # originals kept
    assert log.new_value["rechecked_values"] == {str(w["f1"].id): "500", str(w["f2"].id): "5.2"}
    assert log.activity_metadata["updated_field_ids"] == [w["f2"].id]
    assert log.activity_metadata["confirmed_field_ids"] == [w["f1"].id]
    assert log.activity_metadata["actor_section_code"] == "SHIFT" and log.user_id == w[who].id
    assert log.activity_metadata["maintenance_digest"] == D1 and log.activity_metadata["previous_values_basis"] is None
    assert h.ta_values_basis == D1
    assert _submit(w, cid)["status"] == "SUBMITTED"
    assert _header_row(w, cid).ta_evidence_basis == D1        # the evidence is stamped at submission


def test_a_retried_recheck_changes_nothing(monkeypatch, w):
    cid = _provisional(monkeypatch, w)
    recheck.recheck_test_after(w["db"], cid, _req(w), w["shiftsup"])
    first = _header_row(w, cid).ta_recheck_confirmed_at
    recheck.recheck_test_after(w["db"], cid, _req(w, f2=("9.9", "UPDATED")), w["shiftsup"])
    assert _header_row(w, cid).ta_recheck_confirmed_at == first
    assert len(_logs(w, recheck.ACTION_RECHECK_CONFIRMED)) == 1
    values = {v.field_id: v.field_value for v in w["db"].query(ChecksheetValue).filter_by(checksheet_id=cid)}
    assert values[w["f2"].id] == "5.2"


def test_recheck_of_a_post_inspection_checksheet_is_not_needed(monkeypatch, w):
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **INSPECTED)
    cid = _create_ta(w)["id"]
    with pytest.raises(HTTPException) as exc:
        recheck.recheck_test_after(w["db"], cid, _req(w), w["shiftsup"])
    assert _code(exc) == "TEST_AFTER_RECHECK_NOT_REQUIRED"


def test_a_rejected_rechecked_checksheet_can_be_corrected_and_resubmitted(monkeypatch, w):
    cid = _provisional(monkeypatch, w)
    recheck.recheck_test_after(w["db"], cid, _req(w), w["shiftsup"])
    _submit(w, cid)
    h = _header_row(w, cid)
    h.status = "REJECTED"
    w["db"].commit()
    assert _submit(w, cid)["status"] == "SUBMITTED"


def _legacy_ta(w, status):
    w["db"].add(ChecksheetHeader(locomotive_id=w["loco"].id, section_id=w["shift"].id, template_id=w["tbta"].id,
                                 technician_mobile="9000000001", work_type="IB", status=status, shed_visit_id=VISIT_ID,
                                 schedule_family="MINOR", schedule_variant="IB", workflow_stage_type="TEST_AFTER"))
    w["db"].commit()
    old = w["db"].query(ChecksheetHeader).filter_by(workflow_stage_type="TEST_AFTER").one()
    for f in (w["f1"], w["f2"]):
        w["db"].add(ChecksheetValue(checksheet_id=old.id, field_id=f.id, field_value="1"))
    w["db"].commit()
    return old


def test_an_open_pre_091_test_after_with_readings_needs_one_recheck(monkeypatch, w):
    # Its readings' maintenance basis is unknown (taken after Complete Schedule, which does not prove the
    # defects were attended): submitted without a recheck it is provisional; after one SHIFT Supervisor
    # recheck it submits final.
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **INSPECTED)
    old = _legacy_ta(w, "REJECTED")
    assert old.ta_provisional_at is None and recheck.recheck_required(old) is True
    recheck.recheck_test_after(w["db"], old.id, _req(w, f1=("1", "CONFIRMED"), f2=("1", "CONFIRMED")), w["shiftsup"])
    h = _header_row(w, old.id)
    assert h.ta_provisional_at is not None and h.ta_recheck_confirmed_at >= h.ta_provisional_at
    out = _submit(w, old.id)
    assert out["status"] == "SUBMITTED" and out["ta_submission_provisional"] is False
    assert _header_row(w, old.id).ta_evidence_basis == D1


@pytest.mark.parametrize("status", ["SUBMITTED", "UNDER_REVIEW", "APPROVED"])
def test_submitted_pre_091_test_after_is_untouched(monkeypatch, w, status):
    # Historical / in-flight submitted rows carry no evidence stamp: no gate re-judges them.
    from app.services import digital_signature_v2_service as sig
    _tb(w)
    _dash(monkeypatch, **TB_DONE, maint=dict(complete=False))
    old = _legacy_ta(w, status)
    assert recheck.evidence_invalidated(old, None) is False
    sig._assert_test_after_evidence(old)                       # no refusal, no Dashboard call needed
    assert old.ta_values_basis is None and old.ta_evidence_basis is None


def test_the_constraint_allows_recheck_state_only_on_test_after(w):
    _tb(w)
    tb = w["db"].query(ChecksheetHeader).filter_by(workflow_stage_type="TEST_BEFORE").one()
    tb.ta_provisional_at = datetime.now(timezone.utc)
    with pytest.raises(Exception):
        w["db"].commit()
    w["db"].rollback()


def test_a_shift_technician_still_edits_draft_readings_but_the_capability_is_supervisor_only(monkeypatch, w):
    cid = _provisional(monkeypatch, w)
    checksheet_service.update_checksheet(w["db"], cid, ChecksheetHeaderUpdate(values=_values(w, "510", "5.1")), w["tech"])
    values = {v.field_id: v.field_value for v in w["db"].query(ChecksheetValue).filter_by(checksheet_id=cid)}
    assert values == {w["f1"].id: "510", w["f2"].id: "5.1"}
    assert [recheck.may_recheck_any(w[u]) for u in ("shiftsup", "tech", "m1sup", "ppio", "admin", "oldsup")] == [
        True, False, False, False, False, False]


# ------------------------------------------------------------------------------- atomicity --

def _state(w, cid):
    w["db"].expire_all()
    h = w["db"].get(ChecksheetHeader, cid)
    values = {v.field_id: v.field_value for v in w["db"].query(ChecksheetValue).filter_by(checksheet_id=cid)}
    logs = w["db"].query(ActivityLog).filter(ActivityLog.entity_id == cid).count()
    return h.ta_recheck_confirmed_at, h.ta_provisional_at is not None, h.ta_values_basis, values, logs


def test_an_audit_write_failure_rolls_the_whole_recheck_back(monkeypatch, w):
    from sqlalchemy import event
    cid = _provisional(monkeypatch, w)
    before = _state(w, cid)

    def refuse_audit(session, ctx, instances):
        if any(isinstance(o, ActivityLog) for o in session.new):
            raise RuntimeError("audit store unavailable")
    event.listen(w["db"], "before_flush", refuse_audit)
    try:
        with pytest.raises(RuntimeError):
            recheck.recheck_test_after(w["db"], cid, _req(w), w["shiftsup"])
    finally:
        event.remove(w["db"], "before_flush", refuse_audit)
    assert _state(w, cid) == before                     # not confirmed, still provisional, originals kept, no log
    assert before[0] is None and before[1] is True
    recheck.recheck_test_after(w["db"], cid, _req(w), w["shiftsup"])   # and it succeeds once the store is back
    assert _state(w, cid)[0] is not None


def _interrupt_new_values(w):
    """Fail the flush that inserts the NEW values - the old values' bulk DELETE has already run inside the
    same transaction by then, so this is a genuine mid-transaction interruption."""
    from sqlalchemy import event

    def interrupt(session, ctx, instances):
        if any(isinstance(o, ChecksheetValue) for o in session.new):
            raise OSError("connection lost mid-transaction")
    event.listen(w["db"], "before_flush", interrupt)
    return lambda: event.remove(w["db"], "before_flush", interrupt)


def test_an_interrupted_recheck_leaves_the_original_readings_in_place(monkeypatch, w):
    cid = _provisional(monkeypatch, w)
    before = _state(w, cid)
    undo = _interrupt_new_values(w)
    try:
        with pytest.raises(OSError):
            recheck.recheck_test_after(w["db"], cid, _req(w), w["shiftsup"])
    finally:
        undo()
    assert _state(w, cid) == before


def test_an_interrupted_edit_of_provisional_readings_keeps_them_and_logs_nothing(monkeypatch, w):
    cid = _provisional(monkeypatch, w)
    before = _state(w, cid)
    undo = _interrupt_new_values(w)
    try:
        with pytest.raises(OSError):
            checksheet_service.update_checksheet(w["db"], cid, ChecksheetHeaderUpdate(values=_values(w, "1", "2")), w["tech"])
    finally:
        undo()
    w["db"].rollback()                                  # what closing the request's session does
    assert _state(w, cid) == before


# ------------------------------------------------------------------- gate B3: physical-work gate --

UNRESOLVED = dict(complete=False, digest=D1, reasons=["UNRESOLVED_BOOKINGS"], unresolved=[71])


def test_complete_schedule_alone_is_not_the_recheck_prerequisite(monkeypatch, w):
    # Complete Schedule recorded (inspection_completed) but a blocking defect is unattended: no recheck,
    # no submission, and the work list still calls the readings provisional.
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **INSPECTING)
    cid = _create_ta(w)["id"]
    _dash(monkeypatch, **TB_DONE, **INSPECTED, maint=UNRESOLVED)
    with pytest.raises(HTTPException) as exc:
        recheck.recheck_test_after(w["db"], cid, _req(w), w["shiftsup"])
    assert exc.value.status_code == 409 and _code(exc) == "MAINTENANCE_NOT_COMPLETE"
    assert exc.value.detail["unresolved_booking_ids"] == [71] and exc.value.detail["reasons"] == ["UNRESOLVED_BOOKINGS"]
    work = get_checksheet_work(w["db"], VISIT_ID, w["tech"])
    assert work.test_after.provisional is True
    # 2026-11-24: submission is allowed, but only provisionally - an unattended defect keeps it non-final.
    _assert_provisional(w, cid, _submit(w, cid), "UNRESOLVED_BOOKINGS")
    assert _header_row(w, cid).ta_recheck_confirmed_at is None


def test_readings_first_entered_with_a_defect_open_are_provisional(monkeypatch, w):
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **INSPECTED, maint=UNRESOLVED)
    cid = _create_ta(w)["id"]
    h = _header_row(w, cid)
    assert h.ta_provisional_at is not None and h.ta_values_basis is None


def test_recheck_and_submission_fail_closed_when_dashboard_is_unreachable(monkeypatch, w):
    cid = _provisional(monkeypatch, w)
    _maint_down(monkeypatch)
    with pytest.raises(HTTPException) as exc:
        recheck.recheck_test_after(w["db"], cid, _req(w), w["shiftsup"])
    assert exc.value.status_code == 503                        # the recheck (finality) still fails closed
    _assert_provisional(w, cid, _submit(w, cid), "OPERATIONS_DASHBOARD_UNAVAILABLE")   # never final


# ------------------------------------------------------------- post-recheck invalidation (draft) --

@pytest.mark.parametrize("change", [
    dict(complete=True, digest=D2),                                            # re-attended / new attended defect / inspection corrected
    dict(complete=False, digest=D2, reasons=["UNRESOLVED_BOOKINGS"], unresolved=[72]),   # defect reopened / new blocking defect
    dict(complete=False, digest=D2, reasons=["INSPECTION_NOT_COMPLETED"]),     # inspection checksheet rejected / added
])
def test_a_maintenance_change_after_the_recheck_makes_the_submission_provisional(monkeypatch, w, change):
    cid = _provisional(monkeypatch, w)
    recheck.recheck_test_after(w["db"], cid, _req(w), w["shiftsup"])
    _maint(monkeypatch, **change)                              # the race: changed between recheck and submit
    if change["complete"]:
        work = get_checksheet_work(w["db"], VISIT_ID, w["tech"])
        assert work.test_after.recheck_required is True
    # The submission still goes through, but provisionally: the recheck was for a state that no longer holds.
    h = _assert_provisional(w, cid, _submit(w, cid))
    assert h.ta_evidence_basis not in (D1, D2)


def test_a_second_recheck_after_a_maintenance_change_is_allowed_and_audited(monkeypatch, w):
    cid = _provisional(monkeypatch, w)
    recheck.recheck_test_after(w["db"], cid, _req(w), w["shiftsup"])
    _maint(monkeypatch, complete=True, digest=D2)
    # Not mistaken for a retry: the basis differs from the current digest.
    recheck.recheck_test_after(w["db"], cid, _req(w, f2=("5.2", "CONFIRMED")), w["shiftsup"])
    logs = _logs(w, recheck.ACTION_RECHECK_CONFIRMED)
    assert [l.activity_metadata["maintenance_digest"] for l in logs] == [D1, D2]
    assert logs[1].activity_metadata["previous_values_basis"] == D1
    assert _submit(w, cid)["status"] == "SUBMITTED" and _header_row(w, cid).ta_evidence_basis == D2


def test_a_technician_edit_after_the_recheck_under_the_same_state_stays_final(monkeypatch, w):
    cid = _provisional(monkeypatch, w)
    recheck.recheck_test_after(w["db"], cid, _req(w), w["shiftsup"])
    checksheet_service.update_checksheet(w["db"], cid, ChecksheetHeaderUpdate(values=_values(w, "505", "5.2")), w["tech"])
    assert _header_row(w, cid).ta_values_basis == D1
    assert _submit(w, cid)["status"] == "SUBMITTED"


def test_a_technician_edit_during_a_reopened_defect_needs_a_new_recheck(monkeypatch, w):
    cid = _provisional(monkeypatch, w)
    recheck.recheck_test_after(w["db"], cid, _req(w), w["shiftsup"])
    _maint(monkeypatch, **UNRESOLVED)
    checksheet_service.update_checksheet(w["db"], cid, ChecksheetHeaderUpdate(values=_values(w, "505", "5.2")), w["tech"])
    assert _header_row(w, cid).ta_values_basis is None
    _maint(monkeypatch, complete=True, digest=D2)
    _assert_provisional(w, cid, _submit(w, cid), "READINGS_PREDATE_CURRENT_MAINTENANCE_STATE")


# ----------------------------------------------------- post-submission invalidation: signing gate --

def _submitted(monkeypatch, w, status="UNDER_REVIEW"):
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **INSPECTED)
    cid = _create_ta(w)["id"]
    _submit(w, cid)
    h = _header_row(w, cid)
    h.status = status
    w["db"].commit()
    return cid


@pytest.mark.parametrize("change,code,http", [
    (dict(complete=True, digest=D2), "TEST_AFTER_EVIDENCE_INVALIDATED", 409),
    (UNRESOLVED, "TEST_AFTER_EVIDENCE_INVALIDATED", 409),
    (None, "OPERATIONS_DASHBOARD_UNAVAILABLE", 503),
])
def test_signing_refuses_invalidated_or_unverifiable_evidence(monkeypatch, w, change, code, http):
    from app.services import digital_signature_v2_service as sig
    cid = _submitted(monkeypatch, w)
    sig._assert_test_after_evidence(_header_row(w, cid))       # valid now
    if change is None:
        _maint_down(monkeypatch)
    else:
        _maint(monkeypatch, **change)
    with pytest.raises(HTTPException) as exc:
        sig._check_completeness(w["db"], _header_row(w, cid))  # the check eligibility / prepare / complete share
    assert exc.value.status_code == http and _code(exc) == code


def test_complete_signature_rechecks_evidence_under_the_row_lock(w):
    # Static guard: the approval write in complete_signature is preceded by a locked re-check of the evidence.
    import inspect
    from app.services import digital_signature_v2_service as sig
    src = inspect.getsource(sig.complete_signature)
    lock, check, write = src.index("with_for_update()"), src.index("_assert_test_after_evidence(header)"), \
        src.index("header.status = ChecksheetStatus.APPROVED.value")
    assert lock < check < write


# -------------------------------------------------------------------------------- revalidation --

def _rv(w, value="500", value2="5.0", decision="CONFIRMED"):
    return recheck.TestAfterRecheckRequest(fields=[
        recheck.TestAfterRecheckField(field_id=w["f1"].id, value=value, decision=decision),
        recheck.TestAfterRecheckField(field_id=w["f2"].id, value=value2, decision="CONFIRMED")],
        remarks="Defect 72 re-attended; readings re-verified")


@pytest.mark.parametrize("status", ["SUBMITTED", "UNDER_REVIEW", "APPROVED"])
def test_revalidation_is_confirm_only_audited_and_touches_no_reading_or_signature(monkeypatch, w, status):
    cid = _submitted(monkeypatch, w, status)
    h = _header_row(w, cid)
    if status == "APPROVED":
        w["db"].add(DigitalSignature(checksheet_id=cid, supervisor_id=w["shiftsup"].id, supervisor_name="SSUP",
                                     supervisor_employee_id="SSUP", certificate_subject="CN=x", certificate_issuer="CN=ca",
                                     certificate_serial_number="1", certificate_thumbprint="t",
                                     certificate_valid_from=datetime(2026, 1, 1, tzinfo=timezone.utc),
                                     certificate_valid_to=datetime(2027, 1, 1, tzinfo=timezone.utc),
                                     signing_timestamp=datetime(2026, 9, 14, tzinfo=timezone.utc), signature_hash="h",
                                     verification_status="VALID", provider="EMBRIDGE"))
        h.pdf_path = "/signed/x.pdf"
        w["db"].commit()
    before_values = {v.field_id: v.field_value for v in w["db"].query(ChecksheetValue).filter_by(checksheet_id=cid)}
    sigs_before = [(s.id, s.signature_hash, s.signing_timestamp) for s in w["db"].query(DigitalSignature).all()]
    _maint(monkeypatch, complete=True, digest=D2)
    for who in ("tech", "m1sup", "admin", "oldsup"):          # SHIFT Supervisors only
        with pytest.raises(HTTPException) as exc:
            recheck.revalidate_test_after(w["db"], cid, _rv(w), w[who])
        assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:                 # a changed reading cannot be slipped in
        recheck.revalidate_test_after(w["db"], cid, _rv(w, value="520", decision="UPDATED"), w["shiftsup"])
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:                 # a "confirmed" reading that differs
        recheck.revalidate_test_after(w["db"], cid, _rv(w, value="520"), w["shiftsup"])
    assert _code(exc) == "RECHECK_DECISION_MISMATCH"
    recheck.revalidate_test_after(w["db"], cid, _rv(w), w["shiftsup"])
    h = _header_row(w, cid)
    assert h.status == status and h.ta_evidence_basis == D2
    assert {v.field_id: v.field_value for v in w["db"].query(ChecksheetValue).filter_by(checksheet_id=cid)} == before_values
    assert [(s.id, s.signature_hash, s.signing_timestamp) for s in w["db"].query(DigitalSignature).all()] == sigs_before
    if status == "APPROVED":
        assert h.pdf_path == "/signed/x.pdf"
    (log,) = _logs(w, recheck.ACTION_REVALIDATED)
    assert log.old_value["evidence_basis"] == D1 and log.new_value["evidence_basis"] == D2
    assert log.old_value["values"] == {str(k): v for k, v in before_values.items()}
    assert log.activity_metadata["signed"] is (status == "APPROVED")
    # a retry changes nothing
    recheck.revalidate_test_after(w["db"], cid, _rv(w), w["shiftsup"])
    assert len(_logs(w, recheck.ACTION_REVALIDATED)) == 1


def test_revalidation_needs_maintenance_complete_again(monkeypatch, w):
    cid = _submitted(monkeypatch, w)
    _maint(monkeypatch, **UNRESOLVED)
    with pytest.raises(HTTPException) as exc:
        recheck.revalidate_test_after(w["db"], cid, _rv(w), w["shiftsup"])
    assert _code(exc) == "MAINTENANCE_NOT_COMPLETE"
    assert _header_row(w, cid).ta_evidence_basis == D1 and _logs(w, recheck.ACTION_REVALIDATED) == []


def test_revalidation_does_not_apply_to_drafts_or_pre_091_rows(monkeypatch, w):
    cid = _provisional(monkeypatch, w)
    with pytest.raises(HTTPException) as exc:
        recheck.revalidate_test_after(w["db"], cid, _rv(w), w["shiftsup"])
    assert _code(exc) == "TEST_AFTER_REVALIDATION_NOT_APPLICABLE"


def test_a_stale_submitted_form_can_still_go_back_through_reject_and_recheck(monkeypatch, w):
    # A reading that really changed after a maintenance change: the existing reject -> correct path, then the
    # recheck (SHIFT Supervisor) under the new state, then resubmission stamps the new evidence.
    cid = _submitted(monkeypatch, w)
    _maint(monkeypatch, complete=True, digest=D2)
    h = _header_row(w, cid)
    h.status = "REJECTED"
    w["db"].commit()
    recheck.recheck_test_after(w["db"], cid, _req(w), w["shiftsup"])   # correct + recheck under the new state
    out = _submit(w, cid)
    assert out["status"] == "SUBMITTED" and out["ta_submission_provisional"] is False
    assert _header_row(w, cid).ta_evidence_basis == D2


# ---------------------------------------------------------------------- what Dashboard is told --

def test_the_integration_index_carries_the_evidence_stamp_for_test_after_only(monkeypatch, w):
    from app.services.integration_service import get_checksheets_for_visit
    cid = _submitted(monkeypatch, w, "SUBMITTED")
    items = {i.checksheet_id: i for i in get_checksheets_for_visit(w["db"], VISIT_ID)}
    assert items[cid].ta_evidence_basis == D1
    assert all(i.ta_evidence_basis is None for k, i in items.items() if k != cid)


def test_the_work_list_flags_invalidated_evidence(monkeypatch, w):
    cid = _submitted(monkeypatch, w, "SUBMITTED")
    assert get_checksheet_work(w["db"], VISIT_ID, w["tech"]).test_after.evidence_invalidated is False
    _maint(monkeypatch, complete=True, digest=D2)
    item = get_checksheet_work(w["db"], VISIT_ID, w["tech"]).test_after
    assert item.evidence_invalidated is True and item.existing_checksheet_id == cid
    assert item.final_submission_note == recheck.EVIDENCE_INVALIDATED_MESSAGE


def test_an_empty_draft_opened_early_is_not_provisional_and_its_first_readings_decide(monkeypatch, w):
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **INSPECTING)
    cid = _create_ta(w, values=[])["id"]                      # opened during the inspection, nothing entered
    checksheet_service.update_checksheet(w["db"], cid, ChecksheetHeaderUpdate(values=[]), w["tech"])
    assert _header_row(w, cid).ta_provisional_at is None
    _dash(monkeypatch, **TB_DONE, **INSPECTED)                # first readings taken after maintenance completed
    checksheet_service.update_checksheet(w["db"], cid, ChecksheetHeaderUpdate(values=_values(w)), w["tech"])
    h = _header_row(w, cid)
    assert h.ta_provisional_at is None and h.ta_values_basis == D1
    assert _submit(w, cid)["status"] == "SUBMITTED"


@pytest.mark.parametrize("failure", ["rejected", "malformed"])
def test_a_refused_or_malformed_maintenance_answer_fails_closed(monkeypatch, w, failure):
    from app.services.operations_dashboard_client import OperationsDashboardRequestRejected
    cid = _provisional(monkeypatch, w)

    def answer(shed_visit_id):
        if failure == "rejected":
            raise OperationsDashboardRequestRejected(422, "unprocessable")
        return ["not", "a", "state"]
    monkeypatch.setattr(client_module, "fetch_maintenance_state", answer)
    with pytest.raises(HTTPException) as exc:
        recheck.recheck_test_after(w["db"], cid, _req(w), w["shiftsup"])
    assert exc.value.status_code == 503
    _assert_provisional(w, cid, _submit(w, cid), "OPERATIONS_DASHBOARD_UNAVAILABLE")


def test_an_empty_form_stamped_earlier_takes_its_first_readings_under_the_current_state(monkeypatch, w):
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **INSPECTED)
    cid = _create_ta(w, values=[])["id"]                      # empty, stamped D1
    _maint(monkeypatch, complete=True, digest=D2)             # maintenance changed before anything was measured
    checksheet_service.update_checksheet(w["db"], cid, ChecksheetHeaderUpdate(values=_values(w)), w["tech"])
    assert _header_row(w, cid).ta_values_basis == D2
    assert _submit(w, cid)["status"] == "SUBMITTED"


# ------------------------------------------- 2026-11-24 rule: submit before inspection, never final early --

def _early(monkeypatch, w):
    """A Test After submitted while the Schedule Inspection is still running (the production case)."""
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **INSPECTING)
    cid = _create_ta(w)["id"]
    _submit(w, cid)
    return cid


def test_an_early_submission_is_never_final_and_cannot_be_signed(monkeypatch, w):
    from app.services import digital_signature_v2_service as sig
    cid = _early(monkeypatch, w)
    _maint(monkeypatch, complete=True, digest=D1)              # even once maintenance is complete
    h = _header_row(w, cid)
    assert recheck.evidence_invalidated(h, {"complete": True, "digest": D1}) is True
    h.status = "UNDER_REVIEW"
    w["db"].commit()
    with pytest.raises(HTTPException) as exc:
        sig._check_completeness(w["db"], _header_row(w, cid))
    assert exc.value.status_code == 409 and _code(exc) == "TEST_AFTER_EVIDENCE_INVALIDATED"
    assert exc.value.detail["provisional"] is True and "PROVISIONALLY" in exc.value.detail["message"]
    item = get_checksheet_work(w["db"], VISIT_ID, w["tech"]).test_after
    assert item.evidence_invalidated is True and item.final_submission_note == recheck.PROVISIONAL_SUBMISSION_MESSAGE


def test_revalidation_finalises_an_early_submission_only_after_maintenance(monkeypatch, w):
    from app.services import digital_signature_v2_service as sig
    cid = _early(monkeypatch, w)
    rv = recheck.TestAfterRecheckRequest(fields=[
        recheck.TestAfterRecheckField(field_id=w["f1"].id, value="500", decision="CONFIRMED"),
        recheck.TestAfterRecheckField(field_id=w["f2"].id, value="5.0", decision="CONFIRMED")], remarks="re-measured")
    with pytest.raises(HTTPException) as exc:                 # inspection still running
        recheck.revalidate_test_after(w["db"], cid, rv, w["shiftsup"])
    assert _code(exc) == "MAINTENANCE_NOT_COMPLETE"
    _maint(monkeypatch, complete=True, digest=D1)
    with pytest.raises(HTTPException) as exc:                 # SHIFT Supervisors only
        recheck.revalidate_test_after(w["db"], cid, rv, w["tech"])
    assert exc.value.status_code == 403
    bad = recheck.TestAfterRecheckRequest(fields=[rv.fields[0]])
    with pytest.raises(HTTPException) as exc:                 # never blind: every reading reviewed
        recheck.revalidate_test_after(w["db"], cid, bad, w["shiftsup"])
    assert _code(exc) == "RECHECK_INCOMPLETE"
    values_before = recheck.current_values(w["db"], cid)
    out = recheck.revalidate_test_after(w["db"], cid, rv, w["shiftsup"])
    h = _header_row(w, cid)
    assert h.ta_evidence_basis == D1 and h.ta_values_basis == D1 and out["ta_submission_provisional"] is False
    assert recheck.current_values(w["db"], cid) == values_before          # nothing rewritten
    (log,) = _logs(w, recheck.ACTION_REVALIDATED)
    assert log.activity_metadata["finalised_provisional_submission"] is True and log.user_id == w["shiftsup"].id
    h.status = "UNDER_REVIEW"
    w["db"].commit()
    sig._check_completeness(w["db"], _header_row(w, cid))   # signing now allowed
    # Original provisional submission stays on record.
    assert [l.entity_id for l in _logs(w, recheck.ACTION_SUBMITTED_PROVISIONALLY)] == [cid]


def test_a_changed_reading_on_an_early_submission_goes_through_reject_correct_recheck(monkeypatch, w):
    cid = _early(monkeypatch, w)
    _maint(monkeypatch, complete=True, digest=D1)
    upd = recheck.TestAfterRecheckRequest(fields=[
        recheck.TestAfterRecheckField(field_id=w["f1"].id, value="520", decision="UPDATED"),
        recheck.TestAfterRecheckField(field_id=w["f2"].id, value="5.0", decision="CONFIRMED")])
    with pytest.raises(HTTPException) as exc:                 # revalidation cannot change a reading
        recheck.revalidate_test_after(w["db"], cid, upd, w["shiftsup"])
    assert exc.value.status_code == 422
    h = _header_row(w, cid)
    h.status = "REJECTED"                                      # the existing supervisor rejection
    w["db"].commit()
    recheck.recheck_test_after(w["db"], cid, upd, w["shiftsup"])
    out = _submit(w, cid)
    assert out["ta_submission_provisional"] is False and _header_row(w, cid).ta_evidence_basis == D1


def test_a_post_maintenance_submission_is_final_exactly_as_before(monkeypatch, w):
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **INSPECTED)
    cid = _create_ta(w)["id"]
    out = _submit(w, cid)
    assert out["ta_submission_provisional"] is False and _header_row(w, cid).ta_evidence_basis == D1
    assert _logs(w, recheck.ACTION_SUBMITTED_PROVISIONALLY) == []


def test_retrying_a_submission_creates_nothing_twice(monkeypatch, w):
    cid = _early(monkeypatch, w)
    again = _submit(w, cid)                                   # a retried submit: idempotent no-op
    assert again["status"] == "SUBMITTED" and again["id"] == cid
    assert len([l for l in _logs(w, recheck.ACTION_SUBMITTED_PROVISIONALLY) if l.entity_id == cid]) == 1
    with pytest.raises(HTTPException) as exc:                 # a duplicate create of the same performa
        _create_ta(w, status="SUBMITTED")
    assert _code(exc) in ("CHECKSHEET_ALREADY_SUBMITTED", "CHECKSHEET_ALREADY_EXISTS")
    assert w["db"].query(ChecksheetHeader).filter_by(workflow_stage_type="TEST_AFTER").count() == 1


def test_a_submission_still_needs_its_mandatory_fields(monkeypatch, w):
    _tb(w)
    _dash(monkeypatch, **TB_DONE, **INSPECTING)
    cid = _create_ta(w, values=[ChecksheetFieldValue(field_id=w["f1"].id, value="500")])["id"]
    with pytest.raises(HTTPException) as exc:
        _submit(w, cid)
    assert exc.value.status_code == 400 and "Missing required" in str(exc.value.detail)
    h = _header_row(w, cid)
    assert h.status == "DRAFT" and h.ta_evidence_basis is None
    assert recheck.current_values(w["db"], cid) == {w["f1"].id: "500"}    # the draft is intact
