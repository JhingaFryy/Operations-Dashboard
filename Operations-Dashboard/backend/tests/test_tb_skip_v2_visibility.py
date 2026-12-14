"""Skip Test Before under workflow v2 (migration 099).

v2 starts the schedule at PPIO assignment, so schedule_started_at is set from planning on. The skip endpoint already
allows the skip until physical Schedule Completion (inspection_completed_at); the Pending Checksheets `can_skip` flag
must follow the same rule. v1 is unchanged (until the schedule starts). Permissions are unchanged."""

from datetime import datetime, timezone

from tests.test_minor_workflow_refinement import (  # noqa: F401 - fixtures
    PANEL, _shed_in, _skip, _stage, _visit, env,
)


def _now():
    return datetime.now(timezone.utc)


def _can_skip(client, headers, visit_id):
    body = client.get(PANEL, headers=headers).json()
    group = next(g for g in body["groups"] if g["shed_visit_id"] == visit_id)
    return group["test_before"]["can_skip"] if group["test_before"] else None


def _make(db_session, visit_id, version, started, inspected=False):
    visit = _visit(db_session, visit_id)
    visit.workflow_version = version
    visit.schedule_started_at = _now() if started else None
    visit.inspection_completed_at = _now() if inspected else None
    db_session.commit()


def test_v2_planned_visit_offers_skip_until_physical_completion(client, db_session, env):
    visit_id = _shed_in(client, env.movement)
    _make(db_session, visit_id, version=2, started=True)
    assert _can_skip(client, env.admin, visit_id) is True
    _make(db_session, visit_id, version=2, started=True, inspected=True)
    assert _can_skip(client, env.admin, visit_id) is False


def test_v1_rule_is_unchanged(client, db_session, env):
    visit_id = _shed_in(client, env.movement)
    _make(db_session, visit_id, version=1, started=False)
    assert _can_skip(client, env.admin, visit_id) is True
    _make(db_session, visit_id, version=1, started=True)
    assert _can_skip(client, env.admin, visit_id) is False


def test_v2_skip_is_enforced_server_side_and_audited(client, db_session, env):
    visit_id = _shed_in(client, env.movement)
    _make(db_session, visit_id, version=2, started=True, inspected=True)
    refused = _skip(client, env.admin, visit_id)
    assert refused.status_code >= 400                                   # after physical completion: refused
    assert _stage(db_session, visit_id, "TEST_BEFORE").status != "SKIPPED"

    _make(db_session, visit_id, version=2, started=True)
    assert _skip(client, env.m1, visit_id).status_code == 403            # other supervisor: refused
    ok = _skip(client, env.admin, visit_id)
    assert ok.status_code == 200, ok.text
    stage = _stage(db_session, visit_id, "TEST_BEFORE")
    assert stage.status == "SKIPPED" and stage.skip_reason and stage.completed_at is None
