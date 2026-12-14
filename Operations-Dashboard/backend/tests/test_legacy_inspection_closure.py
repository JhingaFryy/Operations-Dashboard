"""One-time legacy Minor Inspection documentation closure (2026-11-24).

Admin + password + engineering approval + authority + evidence + per-visit confirmation; Minor, open, Shed In
strictly before 2026-11-20 00:00 IST. Completes ONLY the Inspection stage (server time) with one audit event;
pending checksheets keep their real status; Test Before, Test After B3, defects, Ready and Shed Out unchanged.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.db import models
from app.services.event_formatting import format_visit_event
from tests.conftest import auth_header, hash_password, make_assignment, make_booking
from tests.test_minor_workflow_refinement import (  # noqa: F401 - fixtures
    M1, SHIFT, _now, _post, _reconcile, _shed_in, _skip, _stage, _submit, _visit, env, internal,
)

PASSWORD = "correct-horse-battery"
BASE = "/api/admin/legacy-inspection-closure"
HISTORIC = datetime(2026, 11, 10, 2, 0, tzinfo=timezone.utc)
CUTOFF = datetime(2026, 11, 19, 18, 30, tzinfo=timezone.utc)          # 2026-11-20 00:00 IST
FIELDS = {"engineering_approval_reference": "CWE/MINOR/LEGACY/2026-11/07", "authority_name": "Test Authority",
          "authority_designation": "Sr. Section Engineer (Maintenance)",
          "evidence_reference": "Paper inspection register vol 4 p.12-19",
          "reason": "Physical Minor Inspection confirmed complete; digital documentation backlog from before go-live"}


@pytest.fixture()
def adm(db_session):
    db_session.add(models.User(id=501, employee_id="ENGADM", name="Engineering Admin", mobile="9000000501",
                               role="Admin", is_active=True, password_hash=hash_password(PASSWORD)))
    db_session.commit()
    return auth_header("ENGADM", "Admin", 501)


def _historic(client, env, mock, arrival=HISTORIC, loco="30476"):
    """Shed In before the cutoff, Test Before skipped, schedule started, the M1-HR Inspection form left DRAFT."""
    v = _shed_in(client, env.movement, loco=loco, arrival=arrival)
    assert _skip(client, env.movement, v, reason="Traffic need").status_code == 200
    assert _post(client, env.movement, v, "start-schedule", "started_at", _now()).status_code == 200
    _submit(mock, v, "SCHEDULE_INSPECTION", 601, M1, status="DRAFT", checksheet_id=601)
    return v


def _preview(client, adm, v):
    r = client.get(f"{BASE}/{v}", headers=adm)
    assert r.status_code == 200, r.text
    return r.json()


def _close(client, adm, v, token=None, **over):
    token = token or _preview(client, adm, v)["preview_token"]
    body = {"password": PASSWORD, "preview_token": token, "confirmation": f"CLOSE VISIT {v}", **FIELDS, **over}
    return client.post(f"{BASE}/{v}", json=body, headers=adm)


def _events(db_session, v):
    db_session.expire_all()
    return [e for e in db_session.query(models.ShedVisitEvent).filter_by(shed_visit_id=v).all()
            if (e.event_data or {}).get("action") == "LEGACY_INSPECTION_CLOSURE"]


def _reqs(db_session, v):
    return sorted((r.id, r.workflow_stage_type, r.is_required, r.is_active) for r in
                  db_session.query(models.ShedVisitChecksheetRequirement).join(models.ShedVisitChecksheetPackage)
                  .filter(models.ShedVisitChecksheetPackage.shed_visit_id == v))


def _ta(mock, v, basis, status="SUBMITTED"):
    mock.add_checksheet(v, checksheet_id=179, template_id=179, section_id=SHIFT, schedule_variant="IB",
                        workflow_stage_type="TEST_AFTER", status=status, ta_evidence_basis=basis)


def _state(client, internal, v):
    return client.get(f"/api/internal/shed-visits/{v}/maintenance-state", headers=internal).json()


# ====================================================================== eligible + audited closure ==

def test_eligible_historical_visit_is_previewed_and_closed_with_a_durable_audit(client, db_session, env, adm, mock_bldcms_client):
    v = _historic(client, env, mock_bldcms_client)
    before_reqs, before_items = _reqs(db_session, v), [dict(i) for i in mock_bldcms_client.visits[v]]
    assert _reconcile(client, env.movement, v)["SCHEDULE_INSPECTION"]["reason"] == "REQUIRED_CHECKSHEETS_PENDING"

    p = _preview(client, adm, v)
    assert p["eligible"] is True and p["reasons"] == []
    assert p["stages"] == {"TEST_BEFORE": "SKIPPED", "SCHEDULE_INSPECTION": "IN_PROGRESS", "TEST_AFTER": "PENDING"}
    assert [x["status"] for x in p["pending_inspection_checksheets"]] == ["DRAFT"]
    allv = client.get(f"{BASE}/candidates", headers=adm).json()
    assert allv["total"] == 1 and allv["eligible"] == 1 and allv["visits"][0]["shed_visit_id"] == v
    assert _stage(db_session, v, "SCHEDULE_INSPECTION").status == "IN_PROGRESS"         # previews write nothing

    t0 = datetime.now(timezone.utc)
    r = _close(client, adm, v)
    assert r.status_code == 200, r.text
    si = _stage(db_session, v, "SCHEDULE_INSPECTION")
    assert si.status == "COMPLETED" and si.completed_by == 501
    assert si.completed_at.replace(tzinfo=timezone.utc) >= t0 - timedelta(seconds=1)   # server time, not backdated
    assert "Legacy documentation closure" in si.completion_remarks
    assert _stage(db_session, v, "TEST_AFTER").status == "PENDING"
    assert _reqs(db_session, v) == before_reqs                                         # requirements untouched
    assert mock_bldcms_client.visits[v] == before_items                                 # checksheet still DRAFT
    [e] = _events(db_session, v)
    d = e.event_data
    assert e.event_type == "MANUAL_CORRECTION" and e.created_by == 501 and e.remarks == FIELDS["reason"]
    for k, val in FIELDS.items():
        assert d[k] == val
    assert d["actor_employee_id"] == "ENGADM" and d["cutoff"] == "2026-11-20 00:00:00 Asia/Kolkata"
    assert d["accepted_requirement_ids"] and d["pending_inspection_checksheets"][0]["status"] == "DRAFT"
    assert "password" not in str(d).lower()
    s = format_visit_event(e, names={501: "Engineering Admin"}).sentence
    assert "legacy documentation closure by Engineering Admin" in s and FIELDS["engineering_approval_reference"] in s
    v_ = _visit(db_session, v)
    assert v_.status != "READY" and v_.ready_at is None and v_.departed_at is None and v_.inspection_completed_at is None


def test_a_visit_frozen_without_full_configuration_can_be_closed_and_the_093_guard_is_untouched(
        client, db_session, env, adm, mock_bldcms_client):
    mock_bldcms_client.minor_inspection_configuration_complete = False
    v = _historic(client, env, mock_bldcms_client)
    mock_bldcms_client.minor_inspection_configuration_complete = True
    mock_bldcms_client.minor_inspection_configured_section_ids = [M1, 11]                    # 11 never packaged
    p = _preview(client, adm, v)
    assert p["eligible"] is True and p["missing_historical_configuration"] == ["11"]
    assert _close(client, adm, v).status_code == 200
    body = client.post(f"/api/shed-visits/{v}/checksheet-work-package/refresh", headers=env.movement).json()
    assert body["minor_inspection_configuration_complete_after"] is False                    # guard still refuses
    assert body["inspection_sections_not_in_package"] == [11]
    assert _stage(db_session, v, "SCHEDULE_INSPECTION").status == "COMPLETED"


# ============================================================================== ineligible / refused ==

@pytest.mark.parametrize("arrival", [CUTOFF, CUTOFF + timedelta(days=1)])
def test_a_visit_shed_in_on_or_after_the_cutoff_is_refused(client, db_session, env, adm, mock_bldcms_client, arrival):
    v = _historic(client, env, mock_bldcms_client, arrival=arrival)
    assert "SHED_IN_ON_OR_AFTER_CUTOFF" in _preview(client, adm, v)["reasons"]
    r = _close(client, adm, v)
    assert r.status_code == 409 and "SHED_IN_ON_OR_AFTER_CUTOFF" in r.json()["detail"]["reasons"]
    assert client.get(f"{BASE}/candidates", headers=adm).json()["total"] == 0
    assert _stage(db_session, v, "SCHEDULE_INSPECTION").status != "COMPLETED"


def test_one_second_before_the_cutoff_is_eligible(client, db_session, env, adm, mock_bldcms_client):
    v = _historic(client, env, mock_bldcms_client, arrival=CUTOFF - timedelta(seconds=1))
    assert _preview(client, adm, v)["eligible"] is True


def test_a_major_visit_is_refused(client, db_session, env, adm, mock_bldcms_client):
    v = _historic(client, env, mock_bldcms_client)
    visit = db_session.get(models.ShedVisit, v)
    visit.schedule_family = "MAJOR"
    db_session.commit()
    assert client.get(f"{BASE}/{v}", headers=adm).json()["detail"]["code"] == "NOT_A_MINOR_VISIT"
    assert _close(client, adm, v, token="x" * 24).json()["detail"]["code"] == "NOT_A_MINOR_VISIT"


@pytest.mark.parametrize("field", list(FIELDS))
@pytest.mark.parametrize("value", ["", "  "])
def test_missing_engineering_authorisation_or_evidence_is_refused(client, db_session, env, adm, mock_bldcms_client, field, value):
    v = _historic(client, env, mock_bldcms_client)
    assert _close(client, adm, v, **{field: value}).status_code == 422
    assert _events(db_session, v) == [] and _stage(db_session, v, "SCHEDULE_INSPECTION").status == "IN_PROGRESS"


def test_unauthorised_users_wrong_password_confirmation_and_forged_or_stale_previews_are_refused(
        client, db_session, env, adm, mock_bldcms_client):
    v = _historic(client, env, mock_bldcms_client)
    token = _preview(client, adm, v)["preview_token"]
    body = {"password": PASSWORD, "preview_token": token, "confirmation": f"CLOSE VISIT {v}", **FIELDS}
    assert client.get(f"{BASE}/{v}", headers=env.movement).status_code == 403
    assert client.get(f"{BASE}/candidates", headers=env.movement).status_code == 403
    assert client.post(f"{BASE}/{v}", json=body, headers=env.movement).status_code == 403
    assert client.post(f"{BASE}/{v}", json=body).status_code in (401, 403)
    assert _close(client, adm, v, token=token, password="wrong-password").status_code == 401
    assert _close(client, adm, v, token=token, confirmation="CLOSE VISIT 999").status_code == 422
    assert _close(client, adm, v, token=token, confirmation="yes").status_code == 422
    assert client.post(f"{BASE}/{v}", json={**body, "eligible": True}, headers=adm).status_code == 422   # extra field
    forged = _close(client, adm, v, token="0" * 24)
    assert forged.status_code == 409 and forged.json()["detail"]["code"] == "PREVIEW_OUT_OF_DATE"
    mock_bldcms_client.visits[v][0]["status"] = "REJECTED"                  # the reviewed form moved on
    stale = _close(client, adm, v, token=token)
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "PREVIEW_OUT_OF_DATE"
    assert _events(db_session, v) == [] and _stage(db_session, v, "SCHEDULE_INSPECTION").status == "IN_PROGRESS"


def test_a_duplicate_closure_is_refused(client, db_session, env, adm, mock_bldcms_client):
    v = _historic(client, env, mock_bldcms_client)
    assert _close(client, adm, v).status_code == 200
    p = _preview(client, adm, v)
    assert {"ALREADY_CLOSED_BY_LEGACY_CLOSURE", "INSPECTION_ALREADY_COMPLETED"} <= set(p["reasons"])
    assert _close(client, adm, v, token=p["preview_token"]).status_code == 409
    assert len(_events(db_session, v)) == 1


def test_test_before_must_already_be_satisfied(client, db_session, env, adm, mock_bldcms_client):
    v = _shed_in(client, env.movement, arrival=HISTORIC)                    # Test Before neither done nor skipped
    _submit(mock_bldcms_client, v, "SCHEDULE_INSPECTION", 601, M1, status="DRAFT", checksheet_id=601)
    assert "TEST_BEFORE_NOT_SATISFIED" in _preview(client, adm, v)["reasons"]
    assert _close(client, adm, v).status_code == 409


def test_nothing_outstanding_uses_the_normal_reconciliation(client, db_session, env, adm, mock_bldcms_client):
    v = _shed_in(client, env.movement, arrival=HISTORIC)
    assert _skip(client, env.movement, v, reason="Traffic need").status_code == 200
    _submit(mock_bldcms_client, v, "SCHEDULE_INSPECTION", 601, M1, checksheet_id=601)      # SUBMITTED
    assert "NOTHING_OUTSTANDING_USE_NORMAL_RECONCILIATION" in _preview(client, adm, v)["reasons"]


# ================================================================================ defects + B3 + gates ==

def test_an_unattended_inspection_finding_blocks_closure(client, db_session, env, adm, mock_bldcms_client):
    v = _historic(client, env, mock_bldcms_client)
    make_booking(db_session, 7300, v, booking_source="SCHEDULE_INSPECTION", status="OPEN")
    make_assignment(db_session, 7300, 7300, M1, status="IN_PROGRESS")
    p = _preview(client, adm, v)
    assert "INSPECTION_FINDINGS_NOT_ATTENDED" in p["reasons"] and p["outstanding_defects"][0]["booking_id"] == 7300
    assert _close(client, adm, v).status_code == 409


def test_other_outstanding_defects_still_block_test_after_finalisation_and_shed_out(
        client, db_session, env, adm, mock_bldcms_client, internal):
    v = _historic(client, env, mock_bldcms_client)
    make_booking(db_session, 7400, v, booking_source="LOG_BOOK", status="OPEN")
    make_assignment(db_session, 7400, 7400, M1, status="OPEN")
    assert _close(client, adm, v).status_code == 200                       # a Log Book defect is not an Inspection finding
    st = _state(client, internal, v)
    assert st["complete"] is False and st["unresolved_booking_ids"] == [7400]   # B3: Test After cannot be final
    elig = client.get(f"/api/shed-visits/{v}/shed-out-eligibility", headers=env.movement).json()
    assert elig["eligible"] is False and [b["booking_id"] for b in elig["booking_blockers"]] == [7400]


def test_b3_after_closure_final_test_after_completes_but_provisional_or_stale_evidence_never_does(
        client, db_session, env, adm, mock_bldcms_client, internal):
    v = _historic(client, env, mock_bldcms_client)
    assert _state(client, internal, v)["complete"] is False
    _ta(mock_bldcms_client, v, "provisional")                              # submitted before the closure
    assert _close(client, adm, v).status_code == 200
    st = _state(client, internal, v)
    assert st["complete"] is True and st["inspection_stage_status"] == "COMPLETED" and st["digest"].startswith("m1:")
    assert _reconcile(client, env.movement, v)["TEST_AFTER"]["current_status"] != "COMPLETED"   # provisional
    mock_bldcms_client.visits[v][-1]["ta_evidence_basis"] = "m1:stale-digest"
    assert _reconcile(client, env.movement, v)["TEST_AFTER"]["current_status"] != "COMPLETED"   # stale evidence
    mock_bldcms_client.visits[v][-1]["ta_evidence_basis"] = st["digest"]                         # SHIFT revalidated
    assert _reconcile(client, env.movement, v)["TEST_AFTER"]["current_status"] == "COMPLETED"


def test_a_later_change_to_an_inspection_form_invalidates_test_after_evidence(
        client, db_session, env, adm, mock_bldcms_client, internal):
    v = _historic(client, env, mock_bldcms_client)
    assert _close(client, adm, v).status_code == 200
    digest = _state(client, internal, v)["digest"]
    mock_bldcms_client.visits[v][0]["status"] = "SUBMITTED"                # the legacy form submitted afterwards
    assert _state(client, internal, v)["digest"] != digest                 # B3 treats it as a maintenance change


def test_ready_and_shed_out_stay_gated_and_nothing_is_automatic(client, db_session, env, adm, mock_bldcms_client, internal):
    v = _historic(client, env, mock_bldcms_client)
    r = _post(client, env.movement, v, "complete-schedule", "completed_at", _now())
    assert r.status_code == 200
    ready = _post(client, env.movement, v, "mark-ready", "ready_at", _now())
    assert ready.status_code == 409                                          # control: no closure, nothing passes
    assert _close(client, adm, v).status_code == 200
    ready = _post(client, env.movement, v, "mark-ready", "ready_at", _now())
    assert ready.status_code == 409                                          # Test After still outstanding
    elig = client.get(f"/api/shed-visits/{v}/shed-out-eligibility", headers=env.movement).json()
    assert elig["eligible"] is False and "TEST_AFTER" in {b["stage_type"] for b in elig["stage_blockers"]}
    assert all(b["workflow_stage_type"] != "SCHEDULE_INSPECTION" for b in elig["checksheet_blockers"])
    _ta(mock_bldcms_client, v, _state(client, internal, v)["digest"])
    assert _reconcile(client, env.movement, v)["TEST_AFTER"]["current_status"] == "COMPLETED"
    assert _visit(db_session, v).status != "READY"                           # never automatic
    ready = _post(client, env.movement, v, "mark-ready", "ready_at", _now())
    assert ready.status_code == 200, ready.text                              # authorised Ready by the Supervisor
    elig = client.get(f"/api/shed-visits/{v}/shed-out-eligibility", headers=env.movement).json()
    assert elig["eligible"] is True and _visit(db_session, v).status != "CLOSED"   # Shed Out remains a human action


def test_the_checksheet_gate_counts_closed_rows_separately_and_never_as_satisfied(client, db_session, env, adm, mock_bldcms_client):
    from app.services.checksheet_requirement_completion_service import evaluate_requirement_completion
    v = _historic(client, env, mock_bldcms_client)
    assert _close(client, adm, v).status_code == 200
    visit = _visit(db_session, v)
    c = evaluate_requirement_completion(db_session, mock_bldcms_client, visit)
    assert c.legacy_closed == 1 and c.satisfied == 0
    assert [b.workflow_stage_type for b in c.blockers] == ["TEST_AFTER"]     # Test After row still blocks
    raw = evaluate_requirement_completion(db_session, mock_bldcms_client, visit, honour_legacy_closure=False)
    assert {b.workflow_stage_type for b in raw.blockers} == {"SCHEDULE_INSPECTION", "TEST_AFTER"}


def test_a_dba_revocation_restores_the_gate_and_reads_plainly(client, db_session, env, adm, mock_bldcms_client):
    from app.services.checksheet_requirement_completion_service import evaluate_requirement_completion
    v = _historic(client, env, mock_bldcms_client)
    assert _close(client, adm, v).status_code == 200
    now = _now()
    e = models.ShedVisitEvent(shed_visit_id=v, event_type="MANUAL_CORRECTION", source="SYSTEM", event_time=now,
                              created_at=now, remarks="evidence found incomplete on audit",
                              event_data={"action": "LEGACY_INSPECTION_CLOSURE_REVOKED"})
    db_session.add(e)
    db_session.commit()
    c = evaluate_requirement_completion(db_session, mock_bldcms_client, _visit(db_session, v))
    assert c.legacy_closed == 0 and "SCHEDULE_INSPECTION" in {b.workflow_stage_type for b in c.blockers}
    assert format_visit_event(e, names={}).sentence.startswith("Legacy Inspection closure revoked")


def test_a_visit_with_an_unstamped_pre_b3_test_after_is_held_for_an_engineering_decision(client, db_session, env, adm, mock_bldcms_client):
    v = _historic(client, env, mock_bldcms_client)
    mock_bldcms_client.add_checksheet(v, checksheet_id=179, template_id=179, section_id=SHIFT, schedule_variant="IB",
                                      workflow_stage_type="TEST_AFTER", status="APPROVED")      # no ta_evidence_basis
    p = _preview(client, adm, v)
    assert p["reasons"] == ["PRE_B3_TEST_AFTER_NEEDS_ENGINEERING_DECISION"] and p["unstamped_test_after"] == [179]
    assert _close(client, adm, v).status_code == 409
    assert _stage(db_session, v, "SCHEDULE_INSPECTION").status != "COMPLETED"
