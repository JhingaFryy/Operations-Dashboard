"""Engineering gate B3 (BL-DCMS migration 091) - Operations Dashboard's maintenance state and post-recheck
invalidation of Test After evidence.

The maintenance state is complete only when the Schedule Inspection STAGE is COMPLETED and every blocking
defect booking (any source except Test After's own findings) has every assignment ATTENDED - Complete
Schedule alone is not enough. Its digest changes on any physical-maintenance change; a submitted Test After
stamped with an older digest never satisfies its requirement, so Test After stage completion, Mark Ready and
Shed Out all refuse it, and pre-091 (unstamped) Test After is judged exactly as before.
"""

import pytest

from app.services import maintenance_state_service as ms
from tests.conftest import make_assignment, make_booking, set_assignment_status
from tests.test_minor_workflow_refinement import (  # noqa: F401 - fixtures
    M1, SHIFT, _now, _post, _reconcile, _shed_in, _skip, _stage, _submit, _visit, env, internal,
)


def _state(client, internal, visit_id):
    resp = client.get(f"/api/internal/shed-visits/{visit_id}/maintenance-state", headers=internal)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _inspected(client, env, mock, visit_id):
    assert _skip(client, env.movement, visit_id, reason="Traffic need").status_code == 200
    assert _post(client, env.movement, visit_id, "start-schedule", "started_at", _now()).status_code == 200
    _submit(mock, visit_id, "SCHEDULE_INSPECTION", 601, M1, checksheet_id=601)
    assert _reconcile(client, env.movement, visit_id)["SCHEDULE_INSPECTION"]["current_status"] == "COMPLETED"


def _attended_booking(db_session, booking_id, visit_id, source="LOG_BOOK", assignment_id=None):
    make_booking(db_session, booking_id, visit_id, booking_source=source, status="OPEN")
    return make_assignment(db_session, assignment_id or booking_id, booking_id, M1, status="ATTENDED")


def _ta_item(mock, visit_id, digest, status="SUBMITTED"):
    for item in mock.visits.get(visit_id, []):
        if item["workflow_stage_type"] == "TEST_AFTER":
            item.update(status=status, ta_evidence_basis=digest)
            return item
    return mock.add_checksheet(visit_id, checksheet_id=179, template_id=179, section_id=SHIFT, schedule_variant="IB",
                               workflow_stage_type="TEST_AFTER", status=status, ta_evidence_basis=digest)


# ------------------------------------------------------------------------- the physical-work gate --

def test_complete_needs_the_inspection_stage_completed(client, db_session, env, internal, mock_bldcms_client):
    visit_id = _shed_in(client, env.movement)
    assert _skip(client, env.movement, visit_id, reason="Traffic need").status_code == 200
    st = _state(client, internal, visit_id)
    assert st["complete"] is False and "INSPECTION_NOT_COMPLETED" in st["reasons"]
    assert _post(client, env.movement, visit_id, "start-schedule", "started_at", _now()).status_code == 200
    # Complete Schedule recorded with the inspection forms NOT done: still not complete (B3 is not Complete Schedule).
    assert _post(client, env.movement, visit_id, "complete-schedule", "completed_at", _now()).status_code == 200
    st = _state(client, internal, visit_id)
    assert st["complete"] is False and st["inspection_stage_status"] != "COMPLETED"
    _submit(mock_bldcms_client, visit_id, "SCHEDULE_INSPECTION", 601, M1, checksheet_id=601)
    _reconcile(client, env.movement, visit_id)
    st = _state(client, internal, visit_id)
    assert st["complete"] is True and st["digest"].startswith("m1:") and st["reasons"] == []


@pytest.mark.parametrize("source", ["LOG_BOOK", "MANUAL", "TEST_BEFORE", "SCHEDULE_INSPECTION", "SPECIAL_CHECKING"])
def test_an_unattended_blocking_defect_of_any_source_keeps_maintenance_incomplete(
        client, db_session, env, internal, mock_bldcms_client, source):
    visit_id = _shed_in(client, env.movement)
    _inspected(client, env, mock_bldcms_client, visit_id)
    make_booking(db_session, 7100, visit_id, booking_source=source, status="OPEN")
    make_assignment(db_session, 7100, 7100, M1, status="IN_PROGRESS")
    st = _state(client, internal, visit_id)
    assert st["complete"] is False and st["unresolved_booking_ids"] == [7100] and "UNRESOLVED_BOOKINGS" in st["reasons"]


def test_a_booking_without_any_assignment_is_unresolved(client, db_session, env, internal, mock_bldcms_client):
    visit_id = _shed_in(client, env.movement)
    _inspected(client, env, mock_bldcms_client, visit_id)
    make_booking(db_session, 7101, visit_id, booking_source="LOG_BOOK", status="OPEN")
    assert _state(client, internal, visit_id)["unresolved_booking_ids"] == [7101]


def test_test_afters_own_findings_do_not_count(client, db_session, env, internal, mock_bldcms_client):
    # Raised BY the Test After submission; enforced by the Test After stage and Shed Out exactly as before.
    visit_id = _shed_in(client, env.movement)
    _inspected(client, env, mock_bldcms_client, visit_id)
    before = _state(client, internal, visit_id)
    make_booking(db_session, 7102, visit_id, booking_source="TEST_AFTER", status="OPEN")
    after = _state(client, internal, visit_id)
    assert after["complete"] is True and after["digest"] == before["digest"]


def test_bldcms_unreadable_is_never_complete(client, db_session, env, internal, mock_bldcms_client):
    visit_id = _shed_in(client, env.movement)
    _inspected(client, env, mock_bldcms_client, visit_id)
    mock_bldcms_client.unavailable = True
    st = _state(client, internal, visit_id)
    assert st["complete"] is False and st["digest"] is None and "BLDCMS_UNAVAILABLE" in st["reasons"]


# ------------------------------------------------------------------------ the digest: what changes it --

@pytest.mark.parametrize("change", ["reopen", "new_booking", "new_section", "reattend", "inspection_rejected",
                                    "inspection_added"])
def test_every_physical_maintenance_change_changes_the_digest(client, db_session, env, internal, mock_bldcms_client, change):
    visit_id = _shed_in(client, env.movement)
    _inspected(client, env, mock_bldcms_client, visit_id)
    a = _attended_booking(db_session, 7200, visit_id)
    before = _state(client, internal, visit_id)
    assert before["complete"] is True
    if change == "reopen":
        set_assignment_status(db_session, a, "REOPENED")
    elif change == "new_booking":
        _attended_booking(db_session, 7201, visit_id)
    elif change == "new_section":
        make_assignment(db_session, 7202, 7200, SHIFT, status="ATTENDED")
    elif change == "reattend":
        set_assignment_status(db_session, a, "REOPENED")
        a.status, a.attended_at = "ATTENDED", _now()
        db_session.commit()
    elif change == "inspection_rejected":
        mock_bldcms_client.visits[visit_id][0]["status"] = "REJECTED"
    elif change == "inspection_added":
        _submit(mock_bldcms_client, visit_id, "SCHEDULE_INSPECTION", 602, M1, checksheet_id=602)
    assert _state(client, internal, visit_id)["digest"] != before["digest"]


def test_review_progress_of_an_inspection_checksheet_is_not_a_maintenance_change(
        client, db_session, env, internal, mock_bldcms_client):
    visit_id = _shed_in(client, env.movement)
    _inspected(client, env, mock_bldcms_client, visit_id)
    before = _state(client, internal, visit_id)["digest"]
    for status in ("UNDER_REVIEW", "APPROVED"):
        mock_bldcms_client.visits[visit_id][0]["status"] = status
        assert _state(client, internal, visit_id)["digest"] == before


def test_a_rejected_then_resubmitted_inspection_form_never_restores_the_old_digest(
        client, db_session, env, internal, mock_bldcms_client):
    visit_id = _shed_in(client, env.movement)
    _inspected(client, env, mock_bldcms_client, visit_id)
    form = mock_bldcms_client.visits[visit_id][0]
    form["submitted_at"] = "2026-11-23T08:00:00+00:00"
    before = _state(client, internal, visit_id)["digest"]
    form["status"] = "REJECTED"
    form["status"], form["submitted_at"] = "SUBMITTED", "2026-11-23T09:30:00+00:00"   # resubmitted
    assert _state(client, internal, visit_id)["digest"] != before


# --------------------------------------------- invalidation enforced at stage completion, Ready, Shed Out --

def _ta_ready_visit(client, db_session, env, internal, mock):
    """A visit where everything is done and Test After was submitted under the current digest."""
    visit_id = _shed_in(client, env.movement)
    _inspected(client, env, mock, visit_id)
    a = _attended_booking(db_session, 7300, visit_id)
    client.post(f"/api/internal/shed-visits/{visit_id}/stages/TEST_AFTER/started",
                json={"started_at": _now().isoformat()}, headers=internal)
    _ta_item(mock, visit_id, _state(client, internal, visit_id)["digest"])
    return visit_id, a


def test_valid_evidence_completes_test_after_and_allows_ready_and_shed_out(client, db_session, env, internal, mock_bldcms_client):
    visit_id, _ = _ta_ready_visit(client, db_session, env, internal, mock_bldcms_client)
    assert _reconcile(client, env.movement, visit_id)["TEST_AFTER"]["current_status"] == "COMPLETED"
    assert _post(client, env.movement, visit_id, "complete-schedule", "completed_at", _now()).status_code == 200
    assert _post(client, env.movement, visit_id, "mark-ready", "ready_at", _now()).status_code == 200
    out = client.post(f"/api/shed-visits/{visit_id}/out", json={"departed_at": _now().isoformat()}, headers=env.movement)
    assert out.status_code == 200, out.text


def test_invalidated_evidence_never_completes_the_test_after_stage(client, db_session, env, internal, mock_bldcms_client):
    visit_id, _ = _ta_ready_visit(client, db_session, env, internal, mock_bldcms_client)
    _attended_booking(db_session, 7301, visit_id)              # new defect registered and attended after TA
    stages = _reconcile(client, env.movement, visit_id)
    assert stages["TEST_AFTER"]["current_status"] != "COMPLETED"


@pytest.mark.parametrize("change", ["reopen", "new_attended_defect", "inspection_rejected"])
def test_mark_ready_refuses_evidence_invalidated_after_test_after_completed(
        client, db_session, env, internal, mock_bldcms_client, change):
    visit_id, a = _ta_ready_visit(client, db_session, env, internal, mock_bldcms_client)
    assert _reconcile(client, env.movement, visit_id)["TEST_AFTER"]["current_status"] == "COMPLETED"
    assert _post(client, env.movement, visit_id, "complete-schedule", "completed_at", _now()).status_code == 200
    if change == "reopen":
        set_assignment_status(db_session, a, "REOPENED")
    elif change == "new_attended_defect":
        _attended_booking(db_session, 7302, visit_id)
    else:
        mock_bldcms_client.visits[visit_id][0]["status"] = "REJECTED"
    resp = _post(client, env.movement, visit_id, "mark-ready", "ready_at", _now())
    assert resp.status_code == 409, resp.text
    assert "TEST_AFTER_EVIDENCE_INVALIDATED" in resp.text
    assert _visit(db_session, visit_id).status == "IN_SHED"


def test_shed_out_refuses_evidence_invalidated_after_ready(client, db_session, env, internal, mock_bldcms_client):
    visit_id, a = _ta_ready_visit(client, db_session, env, internal, mock_bldcms_client)
    _reconcile(client, env.movement, visit_id)
    assert _post(client, env.movement, visit_id, "complete-schedule", "completed_at", _now()).status_code == 200
    assert _post(client, env.movement, visit_id, "mark-ready", "ready_at", _now()).status_code == 200
    # Re-attended after Ready (an Admin reopen then a new attendance): every booking is attended again, so the
    # booking rule alone would let it go - the stale Test After evidence must not.
    set_assignment_status(db_session, a, "REOPENED")
    a.status, a.attended_at = "ATTENDED", _now()
    db_session.commit()
    elig = client.get(f"/api/shed-visits/{visit_id}/shed-out-eligibility", headers=env.movement).json()
    assert elig["eligible"] is False
    out = client.post(f"/api/shed-visits/{visit_id}/out", json={"departed_at": _now().isoformat()}, headers=env.movement)
    assert out.status_code == 409


def test_revalidated_evidence_unblocks(client, db_session, env, internal, mock_bldcms_client):
    visit_id, a = _ta_ready_visit(client, db_session, env, internal, mock_bldcms_client)
    _attended_booking(db_session, 7303, visit_id)
    assert _reconcile(client, env.movement, visit_id)["TEST_AFTER"]["current_status"] != "COMPLETED"
    _ta_item(mock_bldcms_client, visit_id, _state(client, internal, visit_id)["digest"])   # BL revalidation
    assert _reconcile(client, env.movement, visit_id)["TEST_AFTER"]["current_status"] == "COMPLETED"


def test_unstamped_pre_091_test_after_is_judged_exactly_as_before(client, db_session, env, internal, mock_bldcms_client):
    visit_id = _shed_in(client, env.movement)
    _inspected(client, env, mock_bldcms_client, visit_id)
    client.post(f"/api/internal/shed-visits/{visit_id}/stages/TEST_AFTER/started",
                json={"started_at": _now().isoformat()}, headers=internal)
    _submit(mock_bldcms_client, visit_id, "TEST_AFTER", 179, SHIFT, checksheet_id=179)      # no ta_evidence_basis
    _attended_booking(db_session, 7304, visit_id)
    assert _reconcile(client, env.movement, visit_id)["TEST_AFTER"]["current_status"] == "COMPLETED"


def test_the_bldcms_response_objects_are_never_mutated(db_session):
    items = [{"checksheet_id": 1, "workflow_stage_type": "TEST_AFTER", "status": "SUBMITTED", "ta_evidence_basis": "m1:x"}]
    out = ms.invalidate_stale_test_after(db_session, 999999, items)
    assert out[0]["status"] == ms.EVIDENCE_INVALIDATED and items[0]["status"] == "SUBMITTED"
    assert ms.invalidate_stale_test_after(db_session, 999999, None) is None
    assert ms.invalidate_stale_test_after(db_session, 999999, "not-a-list") == "not-a-list"


# ------------------------------------- BL-DCMS 2026-11-24: Test After submitted provisionally (early) --

def test_a_provisional_test_after_never_completes_the_stage_or_allows_ready(client, db_session, env, internal, mock_bldcms_client):
    visit_id, _ = _ta_ready_visit(client, db_session, env, internal, mock_bldcms_client)
    _ta_item(mock_bldcms_client, visit_id, "provisional")                 # submitted before maintenance was complete
    assert _reconcile(client, env.movement, visit_id)["TEST_AFTER"]["current_status"] != "COMPLETED"
    assert _post(client, env.movement, visit_id, "complete-schedule", "completed_at", _now()).status_code == 200
    resp = _post(client, env.movement, visit_id, "mark-ready", "ready_at", _now())
    # Refused: the provisional Test After never lets the Test After stage complete.
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "TEST_AFTER_NOT_SATISFIED"
    elig = client.get(f"/api/shed-visits/{visit_id}/shed-out-eligibility", headers=env.movement).json()
    assert elig["eligible"] is False
    assert any(c.get("checksheet_status") == "EVIDENCE_PROVISIONAL" for c in elig["checksheet_blockers"])
    # SHIFT Supervisor revalidation after maintenance -> stamped with the current digest -> final.
    _ta_item(mock_bldcms_client, visit_id, _state(client, internal, visit_id)["digest"])
    assert _reconcile(client, env.movement, visit_id)["TEST_AFTER"]["current_status"] == "COMPLETED"
    assert _post(client, env.movement, visit_id, "mark-ready", "ready_at", _now()).status_code == 200


def test_the_provisional_label_is_distinct_from_invalidated(db_session):
    items = [{"checksheet_id": 1, "workflow_stage_type": "TEST_AFTER", "status": "SUBMITTED", "ta_evidence_basis": "provisional"},
             {"checksheet_id": 2, "workflow_stage_type": "TEST_AFTER", "status": "SUBMITTED", "ta_evidence_basis": "m1:old"}]
    out = ms.invalidate_stale_test_after(db_session, 999999, items)
    assert [i["status"] for i in out] == [ms.EVIDENCE_PROVISIONAL, ms.EVIDENCE_INVALIDATED]
