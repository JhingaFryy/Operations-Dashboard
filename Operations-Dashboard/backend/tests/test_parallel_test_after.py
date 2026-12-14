"""Parallel Minor Inspection and Test After (BL-DCMS migration 091) - the Operations Dashboard side.

Test After may START once Test Before is satisfied (completed or officially skipped), alongside the
Schedule Inspection, and a started Test After never blocks Start Schedule. Test After still cannot
COMPLETE before the Schedule Inspection is COMPLETED, its completion time is still bounded by the
inspection, and Mark Ready / Shed Out still require both workstreams and every other existing rule.
(The provisional-readings recheck itself is enforced in BL-DCMS; see its tests.)
"""

from datetime import timedelta

import pytest

from app.db import models
from tests.conftest import make_booking
from tests.test_minor_workflow_refinement import (  # noqa: F401 - fixtures
    M1, SHIFT, _now, _post, _reconcile, _shed_in, _skip, _stage, _submit, _visit, env, internal,
)


def _ta_started(client, internal, visit_id, at=None):
    return client.post(f"/api/internal/shed-visits/{visit_id}/stages/TEST_AFTER/started",
                       json={"started_at": (at or _now()).isoformat()}, headers=internal)


def _stage_status(db_session, visit_id, stage):
    return _stage(db_session, visit_id, stage).status


def _tb_done(client, env, visit_id, how):
    if how == "skipped":
        assert _skip(client, env.movement, visit_id, reason="Traffic need").status_code == 200
    else:
        raise AssertionError(how)


def test_test_after_can_start_before_the_inspection(client, db_session, env):
    visit_id = _shed_in(client, env.movement)
    # Test Before still pending: Test After stays locked.
    early = client.post(f"/api/shed-visits/{visit_id}/stages/test-after/start",
                        json={"occurred_at": _now().isoformat()}, headers=env.movement)
    assert early.status_code == 409 and early.json()["detail"]["code"] == "PREVIOUS_STAGE_NOT_COMPLETED"
    _tb_done(client, env, visit_id, "skipped")
    resp = client.post(f"/api/shed-visits/{visit_id}/stages/test-after/start",
                       json={"occurred_at": _now().isoformat()}, headers=env.movement)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "IN_PROGRESS"
    assert _stage_status(db_session, visit_id, "SCHEDULE_INSPECTION") == "PENDING"


def test_a_started_test_after_never_blocks_start_schedule(client, db_session, env, internal):
    visit_id = _shed_in(client, env.movement)
    _tb_done(client, env, visit_id, "skipped")
    assert _ta_started(client, internal, visit_id).json()["status"] == "IN_PROGRESS"   # first TA form in BL
    start = _post(client, env.movement, visit_id, "start-schedule", "started_at", _now())
    assert start.status_code == 200, start.text
    assert _stage_status(db_session, visit_id, "SCHEDULE_INSPECTION") == "IN_PROGRESS"
    assert _stage_status(db_session, visit_id, "TEST_AFTER") == "IN_PROGRESS"


def test_test_after_never_completes_before_the_schedule_inspection(client, db_session, env, internal, mock_bldcms_client):
    visit_id = _shed_in(client, env.movement)
    _tb_done(client, env, visit_id, "skipped")
    assert _post(client, env.movement, visit_id, "start-schedule", "started_at", _now()).status_code == 200
    _ta_started(client, internal, visit_id)
    _submit(mock_bldcms_client, visit_id, "TEST_AFTER", 179, SHIFT)       # even if a form were submitted early
    stages = _reconcile(client, env.movement, visit_id)
    assert stages["TEST_AFTER"]["current_status"] == "IN_PROGRESS"
    assert stages["TEST_AFTER"]["reason"] == "PREVIOUS_STAGE_NOT_COMPLETED"
    manual = client.post(f"/api/shed-visits/{visit_id}/stages/test-after/complete",
                         json={"occurred_at": _now().isoformat()}, headers=env.movement)
    assert manual.status_code == 409
    assert _stage_status(db_session, visit_id, "TEST_AFTER") == "IN_PROGRESS"


@pytest.mark.parametrize("order", ["inspection_first", "test_after_first"])
def test_either_workstream_may_finish_first_and_ready_needs_both(client, db_session, env, internal, mock_bldcms_client, order):
    visit_id = _shed_in(client, env.movement)
    _tb_done(client, env, visit_id, "skipped")
    assert _post(client, env.movement, visit_id, "start-schedule", "started_at", _now()).status_code == 200
    _ta_started(client, internal, visit_id)

    if order == "test_after_first":
        _submit(mock_bldcms_client, visit_id, "TEST_AFTER", 179, SHIFT)
        assert _reconcile(client, env.movement, visit_id)["TEST_AFTER"]["current_status"] == "IN_PROGRESS"
        _submit(mock_bldcms_client, visit_id, "SCHEDULE_INSPECTION", 601, M1)
    else:
        _submit(mock_bldcms_client, visit_id, "SCHEDULE_INSPECTION", 601, M1)
        assert _reconcile(client, env.movement, visit_id)["SCHEDULE_INSPECTION"]["current_status"] == "COMPLETED"
        _submit(mock_bldcms_client, visit_id, "TEST_AFTER", 179, SHIFT)
    _reconcile(client, env.movement, visit_id)
    stages = _reconcile(client, env.movement, visit_id)                  # evidence-ordered: SI then TA
    assert stages["SCHEDULE_INSPECTION"]["current_status"] == "COMPLETED"
    assert stages["TEST_AFTER"]["current_status"] == "COMPLETED"

    # 15/14: Ready still needs Complete Schedule AND Test After.
    not_yet = _post(client, env.movement, visit_id, "mark-ready", "ready_at", _now())
    assert not_yet.status_code == 409 and not_yet.json()["detail"]["code"] == "INSPECTION_NOT_COMPLETED"
    assert _post(client, env.movement, visit_id, "complete-schedule", "completed_at", _now()).status_code == 200
    ready = _post(client, env.movement, visit_id, "mark-ready", "ready_at", _now())
    assert ready.status_code == 200, ready.text
    out = client.post(f"/api/shed-visits/{visit_id}/out", json={"departed_at": _now().isoformat()}, headers=env.movement)
    assert out.status_code == 200, out.text


def test_inspection_complete_but_test_after_pending_is_not_ready(client, db_session, env, mock_bldcms_client):
    visit_id = _shed_in(client, env.movement)
    _tb_done(client, env, visit_id, "skipped")
    assert _post(client, env.movement, visit_id, "start-schedule", "started_at", _now()).status_code == 200
    _submit(mock_bldcms_client, visit_id, "SCHEDULE_INSPECTION", 601, M1)
    _reconcile(client, env.movement, visit_id)
    assert _post(client, env.movement, visit_id, "complete-schedule", "completed_at", _now()).status_code == 200
    resp = _post(client, env.movement, visit_id, "mark-ready", "ready_at", _now())
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "TEST_AFTER_NOT_SATISFIED"
    assert _visit(db_session, visit_id).status == "IN_SHED"


def test_open_defect_bookings_still_block_shed_out_after_parallel_work(client, db_session, env, internal, mock_bldcms_client):
    visit_id = _shed_in(client, env.movement)
    _tb_done(client, env, visit_id, "skipped")
    assert _post(client, env.movement, visit_id, "start-schedule", "started_at", _now()).status_code == 200
    _ta_started(client, internal, visit_id)
    _submit(mock_bldcms_client, visit_id, "SCHEDULE_INSPECTION", 601, M1)
    _reconcile(client, env.movement, visit_id)
    _submit(mock_bldcms_client, visit_id, "TEST_AFTER", 179, SHIFT)
    _reconcile(client, env.movement, visit_id)
    assert _post(client, env.movement, visit_id, "complete-schedule", "completed_at", _now()).status_code == 200
    assert _post(client, env.movement, visit_id, "mark-ready", "ready_at", _now()).status_code == 200
    make_booking(db_session, 6100, visit_id, booking_source="LOG_BOOK", status="OPEN")
    elig = client.get(f"/api/shed-visits/{visit_id}/shed-out-eligibility", headers=env.movement).json()
    assert elig["eligible"] is False and 6100 in [b["booking_id"] for b in elig["booking_blockers"]]
    out = client.post(f"/api/shed-visits/{visit_id}/out", json={"departed_at": _now().isoformat()}, headers=env.movement)
    assert out.status_code == 409


def test_test_after_start_is_recorded_while_the_inspection_is_still_running(client, db_session, env):
    visit_id = _shed_in(client, env.movement)
    _tb_done(client, env, visit_id, "skipped")
    assert _post(client, env.movement, visit_id, "start-schedule", "started_at", _now()).status_code == 200
    # A manual Test After start while the inspection is in progress: previously bounded by (and gated on)
    # the inspection's completion, now valid - Test After runs in parallel.
    start = client.post(f"/api/shed-visits/{visit_id}/stages/test-after/start",
                        json={"occurred_at": _now().isoformat()}, headers=env.movement)
    assert start.status_code == 200, start.text
    assert _visit(db_session, visit_id).inspection_completed_at is None
    # Completion stays gated: no inspection completion yet, so Test After cannot complete.
    done = client.post(f"/api/shed-visits/{visit_id}/stages/test-after/complete",
                       json={"occurred_at": _now().isoformat()}, headers=env.movement)
    assert done.status_code == 409


def test_schedule_inspection_still_needs_test_before(client, db_session, env):
    visit_id = _shed_in(client, env.movement)
    resp = _post(client, env.movement, visit_id, "start-schedule", "started_at", _now())
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "TEST_BEFORE_NOT_SATISFIED"
