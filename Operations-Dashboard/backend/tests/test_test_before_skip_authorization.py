"""Skip Test Before: Admin, or an ACTIVE Supervisor whose section CODE is SHIFT - nobody else.

Covers the authorization matrix (server-side, from the database row - never the client), the
required reason, the workflow guards (visit in shed, Minor only, completed / complete-but-unreconciled
work protected, idempotency, no other stage touched), the audit record, the read-side capability and
who-skipped name, and that nothing else (other visits, the frozen package, Test After) changes.
"""

from datetime import timedelta

from app.db import models
from tests.conftest import auth_header, make_section, make_section_supervisor_headers, make_shed_visit, make_stage, make_user
from tests.test_minor_workflow_refinement import (  # noqa: F401 - `env` is a fixture
    NO_REASON, SHIFT, _now, _post, _reconcile, _shed_in, _skip, _stage, _submit, env, internal,
)

PPIO = 30


def _events(db_session, visit_id=None):
    db_session.expire_all()
    q = db_session.query(models.ShedVisitEvent).filter_by(event_type="TEST_BEFORE_SKIPPED")
    return q.filter_by(shed_visit_id=visit_id).all() if visit_id is not None else q.all()


def _package_rows(db_session, visit_id):
    db_session.expire_all()
    rows = (db_session.query(models.ShedVisitChecksheetRequirement).join(models.ShedVisitChecksheetPackage)
            .filter(models.ShedVisitChecksheetPackage.shed_visit_id == visit_id)
            .order_by(models.ShedVisitChecksheetRequirement.id).all())
    return [(r.id, r.template_id, r.workflow_stage_type, r.is_required, r.is_active) for r in rows]


def _refused_unchanged(db_session, visit_id):
    assert _stage(db_session, visit_id, "TEST_BEFORE").status == "PENDING"
    assert _events(db_session, visit_id) == []


# ------------------------------------------------------------------ who may skip (1-10, 24) --

def test_admin_and_shift_supervisor_may_skip(client, db_session, env):
    a = _shed_in(client, env.movement, loco="30476")
    b = _shed_in(client, env.movement, loco="30757")
    assert _skip(client, env.admin, a, reason="Admin exception").status_code == 200
    assert _skip(client, env.movement, b, reason="SHIFT exception").status_code == 200
    assert _stage(db_session, a, "TEST_BEFORE").skipped_by == 99
    assert _stage(db_session, b, "TEST_BEFORE").skipped_by == 1


def test_ppio_other_supervisor_and_technician_are_refused(client, db_session, env):
    make_section(db_session, PPIO, "PPIO")
    ppio = make_section_supervisor_headers(db_session, user_id=3, section_id=PPIO, employee_id="PPIOSUP")
    make_user(db_session, 4, "SHIFTTECH", "Shift Tech", "Technician", "hash", section_id=SHIFT)
    tech = auth_header("SHIFTTECH", "Technician", 4)
    visit_id = _shed_in(client, env.movement)
    for headers, allowed_codes in ((ppio, (403,)), (env.m1, (403,)), (tech, (401, 403))):
        resp = _skip(client, headers, visit_id)
        assert resp.status_code in allowed_codes, resp.text
    _refused_unchanged(db_session, visit_id)


def test_inactive_and_unauthenticated_are_refused(client, db_session, env):
    make_user(db_session, 5, "OLDSHIFT", "Old Shift", "Supervisor", "hash", is_active=False, section_id=SHIFT)
    visit_id = _shed_in(client, env.movement)
    assert _skip(client, auth_header("OLDSHIFT", "Supervisor", 5), visit_id).status_code == 401
    assert _skip(client, {}, visit_id).status_code == 401
    _refused_unchanged(db_session, visit_id)


def test_forged_role_or_section_from_the_client_is_ignored(client, db_session, env):
    visit_id = _shed_in(client, env.movement)
    # Extra body fields claiming SHIFT/Admin change nothing ...
    resp = client.post(f"/api/shed-visits/{visit_id}/stages/test-before/skip",
                       json={"reason": "x", "section_code": "SHIFT", "role": "Admin", "actor_user_id": 99}, headers=env.m1)
    assert resp.status_code == 403
    # ... nor does a token whose role claim says Admin: the role is read from the database row.
    assert _skip(client, auth_header("M1SUP", "Admin", 2), visit_id).status_code == 403
    _refused_unchanged(db_session, visit_id)


def test_renamed_shift_section_still_grants_and_a_section_named_shift_does_not(client, db_session, env):
    section = db_session.get(models.Section, SHIFT)
    section.name = "Shift Operations Control"          # display name changed, code still SHIFT
    db_session.commit()
    a = _shed_in(client, env.movement, loco="30476")
    assert _skip(client, env.movement, a).status_code == 200

    make_section(db_session, 41, "XSHIFT", name="SHIFT")  # named SHIFT, another code
    impostor = make_section_supervisor_headers(db_session, user_id=6, section_id=41, employee_id="NAMEDSHIFT")
    b = _shed_in(client, env.movement, loco="30757")
    assert _skip(client, impostor, b).status_code == 403
    _refused_unchanged(db_session, b)


def test_internal_route_reverifies_the_named_actor(client, db_session, env, internal):
    make_section(db_session, PPIO, "PPIO")
    make_user(db_session, 3, "PPIOSUP", "PPIO Sup", "Supervisor", "hash", section_id=PPIO)
    visit_id = _shed_in(client, env.movement)
    url = f"/api/internal/shed-visits/{visit_id}/stages/test-before/skip"
    assert client.post(url, json={"actor_user_id": 1, "reason": "r"}).status_code == 401           # no key
    for actor in (2, 3, 12345):                                                                  # M1, PPIO, nobody
        assert client.post(url, json={"actor_user_id": actor, "reason": "r"}, headers=internal).status_code == 403
    _refused_unchanged(db_session, visit_id)
    resp = client.post(url, json={"actor_user_id": 1, "reason": "From BL-DCMS", "request_id": "bl-123"}, headers=internal)
    assert resp.status_code == 200, resp.text
    (event,) = _events(db_session, visit_id)
    assert event.event_data["channel"] == "BLDCMS_DASHBOARD" and event.event_data["request_id"] == "bl-123"


# ------------------------------------------------------------------- reason and duplicates (11, 12) --

def test_reason_is_required_for_admin_and_shift(client, db_session, env):
    visit_id = _shed_in(client, env.movement)
    for headers in (env.admin, env.movement):
        for reason in (NO_REASON, None, "", "   "):
            resp = _skip(client, headers, visit_id, reason=reason)
            assert resp.status_code == 422 and resp.json()["detail"]["code"] == "SKIP_REMARK_REQUIRED", resp.text
    _refused_unchanged(db_session, visit_id)


def test_duplicate_skip_returns_the_original_record_and_writes_one_event(client, db_session, env):
    visit_id = _shed_in(client, env.movement)
    first = _skip(client, env.movement, visit_id, reason="first").json()
    again = _skip(client, env.admin, visit_id, reason="second")
    assert again.status_code == 200
    assert again.json()["skipped_by"] == 1 and again.json()["skip_reason"] == "first"
    assert again.json()["skipped_at"] == first["skipped_at"]
    assert len(_events(db_session, visit_id)) == 1


# ------------------------------------------------- completed / submitted Test Before is protected (13, 14) --

def test_completed_test_before_cannot_be_skipped(client, db_session, env, mock_bldcms_client):
    visit_id = _shed_in(client, env.movement)
    _submit(mock_bldcms_client, visit_id, "TEST_BEFORE", 179, SHIFT)
    assert _reconcile(client, env.movement, visit_id)["TEST_BEFORE"]["current_status"] == "COMPLETED"
    resp = _skip(client, env.movement, visit_id)
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "STAGE_ALREADY_COMPLETED"
    assert _stage(db_session, visit_id, "TEST_BEFORE").status == "COMPLETED" and _events(db_session, visit_id) == []


def test_complete_but_unreconciled_test_before_is_not_relabelled_skipped(client, db_session, env, mock_bldcms_client):
    # Every Test Before form is satisfied in BL-DCMS, but the reconciliation callback was lost.
    visit_id = _shed_in(client, env.movement)
    _submit(mock_bldcms_client, visit_id, "TEST_BEFORE", 179, SHIFT)
    resp = _skip(client, env.admin, visit_id)
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "TEST_BEFORE_WORK_COMPLETE", resp.text
    _refused_unchanged(db_session, visit_id)


def test_skip_is_refused_when_test_before_evidence_cannot_be_read(client, db_session, env, mock_bldcms_client):
    visit_id = _shed_in(client, env.movement)
    mock_bldcms_client.unavailable = True
    resp = _skip(client, env.movement, visit_id)
    assert resp.status_code == 503 and resp.json()["detail"]["code"] == "TEST_BEFORE_EVIDENCE_UNAVAILABLE"
    _refused_unchanged(db_session, visit_id)
    mock_bldcms_client.unavailable = False
    assert _skip(client, env.movement, visit_id).status_code == 200


def test_partial_test_before_work_is_kept_untouched(client, db_session, env, mock_bldcms_client):
    visit_id = _shed_in(client, env.movement)
    assert client.post(f"/api/shed-visits/{visit_id}/stages/test-before/start",
                       json={"occurred_at": (_now() - timedelta(hours=2)).isoformat()}, headers=env.movement).status_code == 200
    _submit(mock_bldcms_client, visit_id, "TEST_BEFORE", 179, SHIFT, status="DRAFT")
    before = [dict(c) if isinstance(c, dict) else c for c in mock_bldcms_client.visits[visit_id]]
    started_at = _stage(db_session, visit_id, "TEST_BEFORE").started_at
    resp = _skip(client, env.movement, visit_id, reason="Loco required for traffic")
    assert resp.status_code == 200, resp.text
    stage = _stage(db_session, visit_id, "TEST_BEFORE")
    assert stage.status == "SKIPPED" and stage.completed_at is None and stage.started_at == started_at
    assert mock_bldcms_client.visits[visit_id] == before          # no checksheet created, changed or signed
    (event,) = _events(db_session, visit_id)
    assert event.event_data["previous_stage_status"] == "IN_PROGRESS"


# ------------------------------------------------------------------------- workflow state (15-22) --

def test_skip_is_shown_distinctly_and_names_the_skipper_only_to_those_who_may_skip(client, db_session, env):
    visit_id = _shed_in(client, env.movement)
    assert _skip(client, env.movement, visit_id, reason="Urgent traffic need").status_code == 200

    def tb(headers):
        resp = client.get(f"/api/shed-visits/{visit_id}/workflow", headers=headers)
        assert resp.status_code == 200, resp.text
        return next(s for s in resp.json()["stages"] if s["stage_type"] == "TEST_BEFORE")

    for headers in (env.movement, env.admin):
        stage = tb(headers)
        assert stage["status"] == "SKIPPED" and stage["completed_at"] is None
        assert stage["skip_reason"] == "Urgent traffic need" and stage["skipped_by_name"]
    assert tb(env.m1)["skipped_by_name"] is None


def test_after_skip_inspection_may_start_and_test_after_stays_required(client, db_session, env):
    visit_id = _shed_in(client, env.movement)
    assert _skip(client, env.movement, visit_id).status_code == 200
    assert _post(client, env.movement, visit_id, "start-schedule", "started_at", _now()).status_code == 200
    assert _stage(db_session, visit_id, "TEST_AFTER").status in ("PENDING", "IN_PROGRESS")
    assert _stage(db_session, visit_id, "SCHEDULE_INSPECTION").status != "SKIPPED"
    resp = _post(client, env.movement, visit_id, "mark-ready", "ready_at", _now())
    assert resp.status_code == 409, resp.text            # Test After (and the inspection) still required
    assert db_session.get(models.ShedVisit, visit_id).ready_at is None
    # Repeating the skip after Start Schedule returns the existing record (idempotent) and the
    # other visit is unaffected and still skippable on its own.
    assert _skip(client, env.movement, visit_id).status_code == 200
    assert len(_events(db_session, visit_id)) == 1
    other = _shed_in(client, env.movement, loco="30757")
    assert _stage(db_session, other, "TEST_BEFORE").status == "PENDING"


def test_skip_after_schedule_start_ready_or_closed_is_refused(client, db_session, env):
    visit_id = _shed_in(client, env.movement)
    visit = db_session.get(models.ShedVisit, visit_id)
    visit.schedule_started_at = _now()
    db_session.commit()
    resp = _skip(client, env.admin, visit_id)
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "SCHEDULE_ALREADY_STARTED"

    closed = make_shed_visit(db_session, 777, "11111", status="CLOSED", departed_at=_now(), departure_source="DASHBOARD")
    make_stage(db_session, 7771, closed.id, "TEST_BEFORE", 1)
    resp = _skip(client, env.movement, closed.id)
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "VISIT_CLOSED"
    assert _events(db_session) == []


def test_other_visits_and_the_frozen_package_are_unchanged(client, db_session, env):
    a = _shed_in(client, env.movement, loco="30476")
    b = _shed_in(client, env.movement, loco="30757")
    pkg_a, pkg_b = _package_rows(db_session, a), _package_rows(db_session, b)
    assert pkg_a and pkg_b
    assert _skip(client, env.movement, a).status_code == 200
    assert _package_rows(db_session, a) == pkg_a and _package_rows(db_session, b) == pkg_b
    assert _stage(db_session, b, "TEST_BEFORE").status == "PENDING" and _events(db_session, b) == []
    for stage_type in ("SCHEDULE_INSPECTION", "TEST_AFTER"):
        assert _stage(db_session, a, stage_type).status == "PENDING"


# ------------------------------------------------------------------------------- audit (23) --

def test_audit_record_is_complete(client, db_session, env):
    visit_id = _shed_in(client, env.movement)
    assert _skip(client, env.movement, visit_id, reason="  Traffic block  ").status_code == 200
    (event,) = _events(db_session, visit_id)
    data = event.event_data
    assert event.created_by == 1 and event.remarks == "Traffic block" and event.event_time is not None
    assert data["previous_stage_status"] == "PENDING" and data["new_stage_status"] == "SKIPPED"
    assert data["loco_number"] == "30476" and data["actor_user_id"] == 1
    assert data["actor_role"] == "Supervisor" and data["actor_section_code"] == "SHIFT"
    assert data["channel"] == "OPERATIONS_DASHBOARD" and data["request_id"].startswith("od-")
    assert "password" not in str(data).lower() and "token" not in str(data).lower()


# --------------------------------------------------------------------------- capability (25) --

def test_capability_reflects_the_server_rule(client, db_session, env):
    make_section(db_session, PPIO, "PPIO")
    ppio = make_section_supervisor_headers(db_session, user_id=3, section_id=PPIO, employee_id="PPIOSUP")
    for headers, expected in ((env.admin, True), (env.movement, True), (env.m1, False), (ppio, False)):
        resp = client.get("/api/auth/me", headers=headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["capabilities"]["can_skip_test_before"] is expected


# ------------------------------------------------------------ open defect bookings still block (20) --

def test_open_defect_bookings_still_block_shed_out_after_a_skip(client, db_session, env):
    from tests.conftest import make_booking

    visit_id = _shed_in(client, env.movement)
    make_booking(db_session, 5100, visit_id, booking_source="LOG_BOOK", status="OPEN")
    assert _skip(client, env.movement, visit_id, reason="Traffic need").status_code == 200
    resp = client.get(f"/api/shed-visits/{visit_id}/shed-out-eligibility", headers=env.movement)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["eligible"] is False
    assert 5100 in [b["booking_id"] for b in body["booking_blockers"]]
    db_session.expire_all()
    assert db_session.get(models.Booking, 5100).status == "OPEN"     # the skip never touches a booking


# ------------------------------------------------------------------ race: completion vs skip (C) --

def test_completion_landing_while_the_skip_waits_for_the_lock_is_honoured(client, db_session, env, mock_bldcms_client, monkeypatch):
    """The completion evidence is evaluated UNDER the visit/stage row locks, never before them.

    Simulates the race reproduced on PostgreSQL (tests/race_tb_skip.py): the last Test Before form is
    submitted while the skip is waiting for the lock, and the reconciliation callback is not (yet) applied.
    The submission is injected exactly when the skip reads the locked Test Before stage row; an
    evaluation made before the lock would miss it and write SKIPPED."""
    from app.services import test_before_service

    visit_id = _shed_in(client, env.movement)
    real_get_stage = test_before_service.get_stage_or_404

    def stage_read_under_lock(*args, **kwargs):
        if kwargs.get("for_update"):
            _submit(mock_bldcms_client, visit_id, "TEST_BEFORE", 179, SHIFT)   # completes Test Before in BL
        return real_get_stage(*args, **kwargs)

    monkeypatch.setattr(test_before_service, "get_stage_or_404", stage_read_under_lock)
    resp = _skip(client, env.movement, visit_id, reason="Racing a completion")
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "TEST_BEFORE_WORK_COMPLETE", resp.text
    _refused_unchanged(db_session, visit_id)
    monkeypatch.undo()
    assert _reconcile(client, env.movement, visit_id)["TEST_BEFORE"]["current_status"] == "COMPLETED"
