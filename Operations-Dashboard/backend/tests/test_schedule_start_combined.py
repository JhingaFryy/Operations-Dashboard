"""Test Before -> Schedule Inspection: one rule, one action, both pages consistent.

The failure: Shed Movement offered "Start Schedule" from the phase alone (Spare IA) while the
Workflow page showed Test Before In Progress with "Complete Test Before", and starting the
inspection took separate actions on separate pages, each writing only its own record (the phase,
or the SCHEDULE_INSPECTION stage). These tests pin services/schedule_start_service.py.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.db import models
from tests.conftest import ensure_section, make_movement_supervisor_headers, make_true_admin_headers

SHIFT, M1 = 18, 9
TB_TEMPLATES = (474, 509, 510)          # Bogie & Under Frame, Pneumatic, Electric (as on visit 113)


@pytest.fixture()
def env(client, db_session, mock_loco_client, mock_bldcms_client):
    ensure_section(db_session, id=SHIFT, code="SHIFT", name="SHIFT")
    ensure_section(db_session, id=M1, code="M1-HR", name="M1-HR")
    movement = make_movement_supervisor_headers(db_session)
    admin = make_true_admin_headers(db_session)
    mock_loco_client.add_locomotive("41642", loco_type="WAP7")
    mock_bldcms_client.minor_inspection_configuration_complete = True
    for template in TB_TEMPLATES:
        mock_bldcms_client.add_applicability(technology="WAP7", schedule_variant="IA", workflow_stage_type="TEST_BEFORE",
                                             section_id=SHIFT, template_id=template, template_name=f"TB {template}")
    mock_bldcms_client.add_applicability(technology="WAP7", schedule_variant="IA", workflow_stage_type="SCHEDULE_INSPECTION",
                                         section_id=M1, template_id=201)
    mock_bldcms_client.add_applicability(technology="WAP7", schedule_variant="IA", workflow_stage_type="TEST_AFTER",
                                         section_id=SHIFT, template_id=474)
    arrival = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(hours=6)
    resp = client.post("/api/shed-visits/in", headers=movement, json={
        "loco_number": "41642", "arrival_at": arrival.isoformat(), "schedule_family": "MINOR",
        "schedule_variant": "IA", "arrival_condition": "WORKING", "log_book_bookings": []})
    assert resp.status_code == 200, resp.text
    visit_id = resp.json()["id"]
    package = db_session.query(models.ShedVisitChecksheetPackage).filter_by(shed_visit_id=visit_id).one()
    return {"movement": movement, "admin": admin, "visit_id": visit_id, "arrival": arrival,
            "requirements": list(package.requirements), "bl": mock_bldcms_client}


def _at(env, hours):
    return env["arrival"] + timedelta(hours=hours)


def _submit_tb(env, templates=TB_TEMPLATES):
    for req in env["requirements"]:
        if req.workflow_stage_type == "TEST_BEFORE" and req.template_id in templates:
            env["bl"].add_checksheet(env["visit_id"], checksheet_id=req.id, template_id=req.template_id,
                                     section_id=req.section_id_snapshot, workflow_stage_type="TEST_BEFORE",
                                     status="SUBMITTED")


def _start_tb(client, env, hours=1):
    resp = client.post(f"/api/shed-visits/{env['visit_id']}/stages/test-before/start", headers=env["admin"],
                       json={"occurred_at": _at(env, hours).isoformat()})
    assert resp.status_code == 200, resp.text


def _readiness(client, env):
    resp = client.get(f"/api/shed-visits/{env['visit_id']}/schedule-start", headers=env["movement"])
    assert resp.status_code == 200, resp.text
    return resp.json()


def _begin(client, env, hours, headers=None):
    return client.post(f"/api/shed-visits/{env['visit_id']}/schedule-start", headers=headers or env["movement"],
                       json={"started_at": _at(env, hours).isoformat()})


def _list_row(client, env):
    rows = client.get("/api/shed-visits/current", headers=env["movement"]).json()
    return next(r for r in rows if r["id"] == env["visit_id"])


def _workflow(client, env):
    resp = client.get(f"/api/shed-visits/{env['visit_id']}/workflow", headers=env["admin"])
    assert resp.status_code == 200, resp.text
    return resp.json()


def _snapshot(db_session, visit_id):
    """Everything this transition may write - compared before/after a refused request."""
    db_session.expire_all()
    visit = db_session.get(models.ShedVisit, visit_id)
    stages = {s.stage_type: (s.status, s.started_at, s.completed_at, s.completed_by, s.started_by)
              for s in db_session.query(models.ShedVisitStage).filter_by(shed_visit_id=visit_id)}
    events = db_session.query(models.ShedVisitEvent).filter_by(shed_visit_id=visit_id).count()
    return visit.schedule_started_at, stages, events


def _aware(value):
    return value if value is None or value.tzinfo else value.replace(tzinfo=timezone.utc)


# -------------------------------------------------------------- incomplete Test Before blocks --

def test_incomplete_test_before_blocks_on_both_pages_and_names_what_is_missing(client, db_session, env):
    _start_tb(client, env)
    _submit_tb(env, templates=(474, 509))                     # Electric Testing outstanding, as on 113

    row = _list_row(client, env)
    assert row["display_label"] == "Spare IA"
    assert row["available_actions"] == []
    assert row["schedule_start"]["state"] == "TEST_BEFORE_INCOMPLETE"
    assert row["schedule_start"]["action"] is None

    readiness = _readiness(client, env)
    assert readiness["state"] == "BLOCKED" and readiness["action"] is None
    assert readiness["blockers"][0]["code"] == "REQUIRED_CHECKSHEETS_PENDING"
    assert readiness["missing_checksheets"] == ["TB 510"]
    assert "TB 510" in readiness["blockers"][0]["message"]


def test_refused_start_changes_nothing(client, db_session, env):
    _start_tb(client, env)
    _submit_tb(env, templates=(474, 509))
    before = _snapshot(db_session, env["visit_id"])

    resp = _begin(client, env, 3)
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "TEST_BEFORE_NOT_READY"
    assert _snapshot(db_session, env["visit_id"]) == before

    # The legacy entry points refuse the same visit just as consistently.
    legacy = client.post(f"/api/shed-visits/{env['visit_id']}/start-schedule", headers=env["movement"],
                         json={"started_at": _at(env, 3).isoformat()})
    assert legacy.status_code == 409 and legacy.json()["detail"]["code"] == "TEST_BEFORE_NOT_SATISFIED"
    stage_start = client.post(f"/api/shed-visits/{env['visit_id']}/stages/schedule-inspection/start",
                              headers=env["admin"], json={"occurred_at": _at(env, 3).isoformat()})
    assert stage_start.status_code == 409 and stage_start.json()["detail"]["code"] == "PREVIOUS_STAGE_NOT_COMPLETED"
    assert _snapshot(db_session, env["visit_id"]) == before


def test_bldcms_outage_refuses_and_changes_nothing(client, db_session, env):
    _start_tb(client, env)
    _submit_tb(env)
    before = _snapshot(db_session, env["visit_id"])
    env["bl"].unavailable = True
    assert _readiness(client, env)["blockers"][0]["code"] == "BLDCMS_UNAVAILABLE"
    resp = _begin(client, env, 3)
    assert resp.status_code == 409 and resp.json()["detail"]["reason"] == "BLDCMS_UNAVAILABLE"
    assert _snapshot(db_session, env["visit_id"]) == before


def test_a_later_validation_failure_rolls_back_test_before_completion(client, db_session, env):
    """Test Before WOULD complete, but the start time is in the future: nothing is written - Test
    Before is not left completed with the inspection unstarted."""
    _start_tb(client, env)
    _submit_tb(env)
    before = _snapshot(db_session, env["visit_id"])
    future = datetime.now(timezone.utc) + timedelta(hours=2)
    resp = client.post(f"/api/shed-visits/{env['visit_id']}/schedule-start", headers=env["movement"],
                       json={"started_at": future.isoformat()})
    assert resp.status_code == 422, resp.text
    assert _snapshot(db_session, env["visit_id"]) == before


# ------------------------------------------------------------------- one combined action ------

def test_eligible_test_before_completes_and_starts_inspection_in_one_action(client, db_session, env):
    _start_tb(client, env)
    _submit_tb(env)
    readiness = _readiness(client, env)
    assert readiness["state"] == "READY_TO_COMPLETE_TEST_BEFORE_AND_START"
    assert readiness["action"] == "COMPLETE_TEST_BEFORE_AND_START_SCHEDULE_INSPECTION"
    assert readiness["action_label"] == "Complete Test Before & Start Schedule Inspection"

    resp = _begin(client, env, 3)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["outcome"] == "STARTED" and body["test_before_completed"] is True
    assert body["readiness"]["state"] == "STARTED" and body["readiness"]["action"] is None

    db_session.expire_all()
    started = _at(env, 3)
    visit = db_session.get(models.ShedVisit, env["visit_id"])
    tb = db_session.query(models.ShedVisitStage).filter_by(shed_visit_id=env["visit_id"], stage_type="TEST_BEFORE").one()
    si = db_session.query(models.ShedVisitStage).filter_by(shed_visit_id=env["visit_id"], stage_type="SCHEDULE_INSPECTION").one()
    assert tb.status == "COMPLETED" and _aware(tb.completed_at) == started and tb.completed_by is not None
    assert si.status == "IN_PROGRESS" and _aware(si.started_at) == started and si.started_by is not None
    assert _aware(visit.schedule_started_at) == started
    events = db_session.query(models.ShedVisitEvent).filter_by(shed_visit_id=env["visit_id"], event_type="SCHEDULE_STARTED").all()
    assert len(events) == 1
    assert events[0].event_data["action"] == "COMPLETE_TEST_BEFORE_AND_START_SCHEDULE_INSPECTION"
    assert events[0].event_data["test_before_completed"] is True

    # Both pages, refreshed, agree.
    row = _list_row(client, env)
    workflow = _workflow(client, env)
    assert row["operational_phase"] == "SCHEDULE_IN_PROGRESS" and row["display_label"] == "IA In Progress"
    assert row["schedule_start"]["state"] == "STARTED"
    assert row["available_actions"] == ["COMPLETE_SCHEDULE"]
    assert workflow["schedule_started_at"] == row["schedule_started_at"]
    stages = {s["stage_type"]: s for s in workflow["stages"]}
    assert stages["TEST_BEFORE"]["status"] == "COMPLETED"
    assert stages["SCHEDULE_INSPECTION"]["status"] == "IN_PROGRESS"


def test_already_completed_test_before_is_not_rewritten(client, db_session, env):
    _start_tb(client, env)
    _submit_tb(env)
    # Evidence-driven automatic completion, as BL-DCMS triggers it on submission.
    client.post(f"/api/shed-visits/{env['visit_id']}/reconcile-checksheet-stages", headers=env["admin"])
    db_session.expire_all()
    tb = db_session.query(models.ShedVisitStage).filter_by(shed_visit_id=env["visit_id"], stage_type="TEST_BEFORE").one()
    assert tb.status == "COMPLETED"
    completed_at, completed_by = tb.completed_at, tb.completed_by

    row = _list_row(client, env)
    # Code kept as START_SCHEDULE (stale-tab compatible); the precise action and label are here:
    assert row["available_actions"] == ["START_SCHEDULE"]
    assert row["schedule_start"]["action"] == "START_SCHEDULE_INSPECTION"
    assert row["schedule_start"]["action_label"] == "Start Schedule Inspection"
    assert _readiness(client, env)["action"] == "START_SCHEDULE_INSPECTION"

    started = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    resp = client.post(f"/api/shed-visits/{env['visit_id']}/schedule-start", headers=env["movement"],
                       json={"started_at": started.isoformat()})
    assert resp.status_code == 200, resp.text
    assert resp.json()["test_before_completed"] is False
    db_session.expire_all()
    tb = db_session.query(models.ShedVisitStage).filter_by(shed_visit_id=env["visit_id"], stage_type="TEST_BEFORE").one()
    assert (tb.completed_at, tb.completed_by) == (completed_at, completed_by)


def test_findings_do_not_hold_test_before_open(client, db_session, env):
    """Existing rule kept: open Test Before findings stay open for their sections (and Shed Out),
    but do not block leaving Test Before."""
    _start_tb(client, env)
    _submit_tb(env)
    tb_stage = db_session.query(models.ShedVisitStage).filter_by(shed_visit_id=env["visit_id"], stage_type="TEST_BEFORE").one()
    from tests.conftest import make_assignment, make_booking

    make_booking(db_session, 7001, env["visit_id"], stage_id=tb_stage.id, booking_source="TEST_BEFORE",
                 description="Open finding")
    make_assignment(db_session, 7001, 7001, M1, status="OPEN")
    assert _begin(client, env, 3).status_code == 200
    db_session.expire_all()
    assert db_session.get(models.Booking, 7001).status == "OPEN"        # untouched, still outstanding


# --------------------------------------------------------------- retries and double-clicks ----

def test_repeated_requests_do_not_duplicate_transitions_or_events(client, db_session, env):
    _start_tb(client, env)
    _submit_tb(env)
    assert _begin(client, env, 3).json()["outcome"] == "STARTED"
    after_first = _snapshot(db_session, env["visit_id"])

    again = _begin(client, env, 4)                            # double-click / retry, different minute
    assert again.status_code == 200 and again.json()["outcome"] == "ALREADY_STARTED"
    assert again.json()["test_before_completed"] is False
    assert _snapshot(db_session, env["visit_id"]) == after_first

    # The workflow page's legacy start is a no-op now, not an error.
    legacy = client.post(f"/api/shed-visits/{env['visit_id']}/stages/schedule-inspection/start",
                         headers=env["admin"], json={"occurred_at": _at(env, 4).isoformat()})
    assert legacy.status_code == 200 and legacy.json()["status"] == "IN_PROGRESS"
    assert _snapshot(db_session, env["visit_id"]) == after_first


# ------------------------------------------------------------------- legacy entry points ------

def test_legacy_start_schedule_starts_the_stage_too(client, db_session, env):
    _start_tb(client, env)
    _submit_tb(env)
    client.post(f"/api/shed-visits/{env['visit_id']}/reconcile-checksheet-stages", headers=env["admin"])
    resp = client.post(f"/api/shed-visits/{env['visit_id']}/start-schedule", headers=env["movement"],
                       json={"started_at": datetime.now(timezone.utc).replace(second=0, microsecond=0).isoformat()})
    assert resp.status_code == 200, resp.text
    assert resp.json()["available_actions"] == ["COMPLETE_SCHEDULE"]
    stages = {s["stage_type"]: s["status"] for s in _workflow(client, env)["stages"]}
    assert stages["SCHEDULE_INSPECTION"] == "IN_PROGRESS"


def test_legacy_stage_start_starts_the_phase_too(client, db_session, env):
    _start_tb(client, env)
    _submit_tb(env)
    client.post(f"/api/shed-visits/{env['visit_id']}/reconcile-checksheet-stages", headers=env["admin"])
    resp = client.post(f"/api/shed-visits/{env['visit_id']}/stages/schedule-inspection/start", headers=env["admin"],
                       json={"occurred_at": datetime.now(timezone.utc).replace(second=0, microsecond=0).isoformat()})
    assert resp.status_code == 200, resp.text
    row = _list_row(client, env)
    assert row["operational_phase"] == "SCHEDULE_IN_PROGRESS"
    assert len([e for e in db_session.query(models.ShedVisitEvent).filter_by(
        shed_visit_id=env["visit_id"], event_type="SCHEDULE_STARTED")]) == 1


# ------------------------------------------- visits with only half their start recorded ------
# Production has 17 such visits from the old code (read-only check, 22 Oct 2026): 15 with the
# schedule started but the SCHEDULE_INSPECTION stage PENDING (each with exactly one SCHEDULE_STARTED
# event), 2 with the stage IN_PROGRESS but no schedule start (no event). Nothing bulk-updates them;
# these pin what an authorized user's action does to each kind.

def _tb_completed(client, db_session, env):
    _start_tb(client, env)
    _submit_tb(env)
    client.post(f"/api/shed-visits/{env['visit_id']}/reconcile-checksheet-stages", headers=env["admin"])
    db_session.expire_all()
    tb = db_session.query(models.ShedVisitStage).filter_by(shed_visit_id=env["visit_id"], stage_type="TEST_BEFORE").one()
    assert tb.status == "COMPLETED"
    return _aware(tb.completed_at)


def _phase_started_stage_pending(client, db_session, env):
    """Mismatch 1 as the old Start Schedule left it: schedule_started_at + its one event, stage PENDING."""
    _tb_completed(client, db_session, env)
    started = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    visit = db_session.get(models.ShedVisit, env["visit_id"])
    visit.schedule_started_at = started
    db_session.add(models.ShedVisitEvent(shed_visit_id=visit.id, event_type="SCHEDULE_STARTED", event_time=started,
                                         source="DASHBOARD", event_data={}, created_at=datetime.now(timezone.utc)))
    db_session.commit()
    return started


def _stage_started_phase_missing(client, db_session, env):
    """Mismatch 2 as the old Start Schedule Inspection left it: stage IN_PROGRESS, no schedule start."""
    _tb_completed(client, db_session, env)
    started = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    si = db_session.query(models.ShedVisitStage).filter_by(shed_visit_id=env["visit_id"], stage_type="SCHEDULE_INSPECTION").one()
    si.status, si.started_at = "IN_PROGRESS", started
    db_session.commit()
    return started


def _state(db_session, env):
    db_session.expire_all()
    visit = db_session.get(models.ShedVisit, env["visit_id"])
    si = db_session.query(models.ShedVisitStage).filter_by(shed_visit_id=env["visit_id"], stage_type="SCHEDULE_INSPECTION").one()
    tb = db_session.query(models.ShedVisitStage).filter_by(shed_visit_id=env["visit_id"], stage_type="TEST_BEFORE").one()
    events = db_session.query(models.ShedVisitEvent).filter_by(shed_visit_id=env["visit_id"], event_type="SCHEDULE_STARTED").all()
    return visit, si, tb, events


def test_phase_started_stage_pending_offers_a_fill_with_the_recorded_start(client, db_session, env):
    started = _phase_started_stage_pending(client, db_session, env)
    row = _list_row(client, env)
    assert row["display_label"] == "IA In Progress"
    assert row["available_actions"] == ["START_SCHEDULE", "COMPLETE_SCHEDULE"]          # visible, usable
    assert row["schedule_start"]["fills"] == "SCHEDULE_INSPECTION_STAGE"
    assert row["schedule_start"]["action_label"] == "Record Missing Inspection Start"
    readiness = _readiness(client, env)
    assert readiness["action"] == "START_SCHEDULE_INSPECTION" and readiness["fills"] == "SCHEDULE_INSPECTION_STAGE"
    assert datetime.fromisoformat(readiness["existing_start_at"]) == started


@pytest.mark.parametrize("entry", ["schedule-start", "start-schedule", "stages/schedule-inspection/start"])
def test_phase_started_stage_pending_fills_only_the_stage(client, db_session, env, entry):
    """Every entry point (the new action, and both legacy endpoints an old browser tab may call)."""
    started = _phase_started_stage_pending(client, db_session, env)
    _, _, tb_before, _ = _state(db_session, env)
    tb_snapshot = (tb_before.status, tb_before.completed_at, tb_before.completed_by)
    other_time = (started - timedelta(hours=1)).isoformat()                   # operator time is NOT used
    body = {"occurred_at": other_time} if entry.startswith("stages/") else {"started_at": other_time}
    headers = env["admin"] if entry.startswith("stages/") else env["movement"]
    resp = client.post(f"/api/shed-visits/{env['visit_id']}/{entry}", headers=headers, json=body)
    assert resp.status_code == 200, resp.text

    visit, si, tb, events = _state(db_session, env)
    assert _aware(visit.schedule_started_at) == started                       # preserved
    assert si.status == "IN_PROGRESS" and _aware(si.started_at) == started    # filled with the same start
    assert (tb.status, tb.completed_at, tb.completed_by) == tb_snapshot       # untouched
    assert len(events) == 1                                                   # no second SCHEDULE_STARTED
    again = _begin(client, env, 5)
    assert again.status_code == 200 and again.json()["outcome"] == "ALREADY_STARTED"
    assert len(_state(db_session, env)[3]) == 1


def test_stage_started_phase_missing_offers_a_fill_with_the_recorded_start(client, db_session, env):
    started = _stage_started_phase_missing(client, db_session, env)
    row = _list_row(client, env)
    assert row["display_label"] == "Spare IA"
    assert row["available_actions"] == ["START_SCHEDULE"]                               # visible, usable
    assert row["schedule_start"]["fills"] == "SCHEDULE_START"
    assert row["schedule_start"]["action_label"] == "Record Missing Inspection Start"
    assert datetime.fromisoformat(_readiness(client, env)["existing_start_at"]) == started


@pytest.mark.parametrize("entry", ["schedule-start", "start-schedule", "stages/schedule-inspection/start"])
def test_stage_started_phase_missing_fills_only_the_schedule_start(client, db_session, env, entry):
    started = _stage_started_phase_missing(client, db_session, env)
    other_time = (started - timedelta(hours=1)).isoformat()
    body = {"occurred_at": other_time} if entry.startswith("stages/") else {"started_at": other_time}
    headers = env["admin"] if entry.startswith("stages/") else env["movement"]
    resp = client.post(f"/api/shed-visits/{env['visit_id']}/{entry}", headers=headers, json=body)
    assert resp.status_code == 200, resp.text

    visit, si, _, events = _state(db_session, env)
    assert si.status == "IN_PROGRESS" and _aware(si.started_at) == started   # preserved
    assert _aware(visit.schedule_started_at) == started                      # filled with the same start
    assert len(events) == 1                                                  # the one event it never had
    assert _aware(events[0].event_time) == started
    assert events[0].event_data["filled_from"] == "SCHEDULE_INSPECTION"      # audit: copied, not entered
    again = _begin(client, env, 5)
    assert again.status_code == 200 and again.json()["outcome"] == "ALREADY_STARTED"
    assert len(_state(db_session, env)[3]) == 1
    row = _list_row(client, env)
    assert row["display_label"] == "IA In Progress" and row["schedule_start"]["state"] == "STARTED"


def test_a_fill_still_enforces_the_test_before_prerequisite(client, db_session, env):
    """Stage IN_PROGRESS but Test Before incomplete (its checksheets not in): every entry point
    refuses, and nothing changes."""
    _start_tb(client, env)
    si = db_session.query(models.ShedVisitStage).filter_by(shed_visit_id=env["visit_id"], stage_type="SCHEDULE_INSPECTION").one()
    si.status, si.started_at = "IN_PROGRESS", datetime.now(timezone.utc).replace(second=0, microsecond=0)
    db_session.commit()
    before = _snapshot(db_session, env["visit_id"])
    assert _list_row(client, env)["available_actions"] == []
    now = datetime.now(timezone.utc).isoformat()
    refused = [
        client.post(f"/api/shed-visits/{env['visit_id']}/schedule-start", headers=env["movement"], json={"started_at": now}),
        client.post(f"/api/shed-visits/{env['visit_id']}/start-schedule", headers=env["movement"], json={"started_at": now}),
        client.post(f"/api/shed-visits/{env['visit_id']}/stages/schedule-inspection/start", headers=env["admin"], json={"occurred_at": now}),
    ]
    assert [r.status_code for r in refused] == [409, 409, 409], [r.text for r in refused]
    assert _snapshot(db_session, env["visit_id"]) == before


def test_a_grandfathered_visit_fills_under_the_existing_waiver(client, db_session, env):
    """Schedule started while Test Before was not done is, by the existing rule, a schedule started
    under the old workflow (workflow_common.test_before_legacy_waived): Test Before is waived for
    it, so filling its stage is allowed - consistent with what the Workflow page already permits.
    Test Before itself is left exactly as it is."""
    _start_tb(client, env)
    started = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    visit = db_session.get(models.ShedVisit, env["visit_id"])
    visit.schedule_started_at = started
    db_session.commit()
    resp = client.post(f"/api/shed-visits/{env['visit_id']}/schedule-start", headers=env["movement"],
                       json={"started_at": started.isoformat()})
    assert resp.status_code == 200, resp.text
    visit, si, tb, events = _state(db_session, env)
    assert _aware(si.started_at) == started and tb.status == "IN_PROGRESS" and tb.completed_at is None
    assert len(events) == 0                                    # the old start's event is not invented


# ------------------------------------------------------------- permissions and families -------

def test_starting_needs_movement_permission_reading_does_not(client, db_session, env):
    """Authorization is the existing one: any Dashboard user may read what is needed; only a
    locomotive-movement Supervisor may start (require_loco_movement, as for Start Schedule)."""
    from tests.conftest import make_section_supervisor_headers

    _start_tb(client, env)
    _submit_tb(env)
    section_supervisor = make_section_supervisor_headers(db_session, user_id=55, section_id=M1)
    assert client.get(f"/api/shed-visits/{env['visit_id']}/schedule-start", headers=section_supervisor).status_code == 200
    before = _snapshot(db_session, env["visit_id"])
    assert _begin(client, env, 3, headers=section_supervisor).status_code == 403
    assert _snapshot(db_session, env["visit_id"]) == before


def test_major_visits_keep_start_schedule(client, db_session, mock_loco_client, mock_bldcms_client):
    ensure_section(db_session, id=SHIFT, code="SHIFT", name="SHIFT")
    movement = make_movement_supervisor_headers(db_session)
    mock_loco_client.add_locomotive("30634", loco_type="WAG9HC")
    mock_bldcms_client.add_major_requirement(loco_type="WAG9HC")
    arrival = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(hours=3)
    resp = client.post("/api/shed-visits/in", headers=movement, json={
        "loco_number": "30634", "arrival_at": arrival.isoformat(), "schedule_family": "MAJOR",
        "schedule_variant": "TOH", "arrival_condition": "WORKING", "log_book_bookings": []})
    assert resp.status_code == 200, resp.text
    visit_id = resp.json()["id"]
    row = next(r for r in client.get("/api/shed-visits/current", headers=movement).json() if r["id"] == visit_id)
    assert row["available_actions"] == ["START_SCHEDULE"] and row["schedule_start"] is None
    readiness = client.get(f"/api/shed-visits/{visit_id}/schedule-start", headers=movement).json()
    assert readiness["applicable"] is False and readiness["state"] == "NOT_APPLICABLE"
    assert client.post(f"/api/shed-visits/{visit_id}/schedule-start", headers=movement,
                       json={"started_at": arrival.isoformat()}).status_code in (400, 409, 422)
    started = client.post(f"/api/shed-visits/{visit_id}/start-schedule", headers=movement,
                          json={"started_at": (arrival + timedelta(hours=1)).isoformat()})
    assert started.status_code == 200 and started.json()["available_actions"] == ["COMPLETE_SCHEDULE"]
