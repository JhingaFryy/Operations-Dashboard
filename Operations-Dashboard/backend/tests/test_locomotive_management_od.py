"""Operations Dashboard: Add Locomotive (2026-11-19).

Admin and SHIFT/PPIO Supervisors (by authoritative section CODE) may add a locomotive from the Shed In
form. BL-DCMS owns the master and re-verifies the actor, so OD forwards the request (mocked here by
MockBLDCMSClient.create_locomotive, which writes the rdcms row exactly as BL-DCMS would) and then reads
the new row back through the same rdcms search Shed In uses. No shed visit is ever created.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.core import authz
from app.db import models
from tests.conftest import (
    auth_header,
    ensure_section,
    grant_access,
    make_movement_supervisor_headers,
    make_section_supervisor_headers,
    make_true_admin_headers,
    make_user,
)

SHIFT, PPIO, M1, LOOKALIKE = 18, 30, 9, 31


@pytest.fixture()
def env(db_session):
    ensure_section(db_session, id=SHIFT, code="SHIFT", name="SHIFT")
    ensure_section(db_session, id=PPIO, code="PPIO", name="PPIO")
    ensure_section(db_session, id=M1, code="M1-HR", name="M1-HR")
    ensure_section(db_session, id=LOOKALIKE, code="PPC", name="PPIO")      # displayed as PPIO, code is not
    make_user(db_session, 40, "PPIOSUP", "Planner", "Supervisor", "hash", section_id=PPIO)
    grant_access(db_session, 40, is_enabled=True)
    make_user(db_session, 41, "TECH", "Tech", "Technician", "hash", section_id=SHIFT)
    make_user(db_session, 42, "OLDSHIFT", "Old", "Supervisor", "hash", section_id=SHIFT, is_active=False)
    make_user(db_session, 43, "PPCSUP", "Lookalike", "Supervisor", "hash", section_id=LOOKALIKE)
    grant_access(db_session, 43, is_enabled=True)
    db_session.add(models.Locomotive(loco_number="42275", loco_model="WAG9HC", technology="3_PHASE", is_active=True))
    db_session.commit()
    return {
        "shift": make_movement_supervisor_headers(db_session),
        "ppio": auth_header("PPIOSUP", "Supervisor", 40),
        "m1": make_section_supervisor_headers(db_session, 44, M1, employee_id="M1SUP"),
        "tech": auth_header("TECH", "Technician", 41),
        "inactive": auth_header("OLDSHIFT", "Supervisor", 42),
        "lookalike": auth_header("PPCSUP", "Supervisor", 43),
        "admin": make_true_admin_headers(db_session),
    }


def _add(client, headers, number="42999", model="WAG9HC", **extra):
    return client.post("/api/locomotives", json={"loco_number": number, "loco_model": model, **extra}, headers=headers)


def _search(client, headers, q):
    resp = client.get("/api/locomotives/search", params={"q": q}, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.mark.parametrize("who", ["shift", "ppio"])
def test_shift_and_ppio_supervisors_add_a_locomotive_that_is_immediately_searchable(client, db_session, env, mock_bldcms_client, who):
    resp = _add(client, env[who], "42999", "WAP7", technology="3_PHASE")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"loco_number": "42999", "loco_type": "WAP-7", "technology": "3_PHASE"}
    assert _search(client, env[who], "42999") == [resp.json()]
    call, = mock_bldcms_client.created_locomotives
    assert call["actor_employee_id"] == {"shift": "SHIFTSUP", "ppio": "PPIOSUP"}[who]
    assert call["source_request_id"].startswith("od-")
    assert db_session.query(models.ShedVisit).count() == 0                 # no visit is created


def test_admin_adds_a_locomotive_regardless_of_section(client, db_session, env, mock_bldcms_client):
    resp = _add(client, env["admin"], "42999")
    assert resp.status_code == 200, resp.text
    assert resp.json()["loco_type"] == "WAG9HC"
    assert mock_bldcms_client.created_locomotives[0]["actor_employee_id"] == "TRUEADM"


@pytest.mark.parametrize("who", ["m1", "tech", "inactive", "lookalike"])
def test_everyone_else_is_refused_before_bl_is_called(client, db_session, env, mock_bldcms_client, who):
    resp = _add(client, env[who])
    assert resp.status_code in (401, 403)
    assert client.get("/api/locomotives/models", headers=env[who]).status_code in (401, 403)
    assert mock_bldcms_client.created_locomotives == []
    assert db_session.query(models.Locomotive).filter_by(loco_number="42999").count() == 0


def test_capability_is_reported_for_presentation(client, db_session, env):
    me = lambda h: client.get("/api/auth/me", headers=h).json()["capabilities"]["can_manage_locomotives"]
    assert me(env["shift"]) is True and me(env["ppio"]) is True
    assert me(env["m1"]) is False and me(env["lookalike"]) is False


def test_permission_uses_the_section_code_not_the_display_name(db_session, env):
    u = db_session.get(models.User, 43)
    assert u.section.name == "PPIO" and authz.can_manage_locomotives(u) is False
    assert authz.can_manage_locomotives(db_session.get(models.User, 40)) is True


def test_bl_refusal_of_the_actor_is_reported_as_403(client, db_session, env, mock_bldcms_client):
    mock_bldcms_client.refused_actors.add("SHIFTSUP")
    resp = _add(client, env["shift"])
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "LOCOMOTIVE_MANAGEMENT_FORBIDDEN"


def test_duplicate_is_refused_with_a_clear_reason(client, db_session, env):
    resp = _add(client, env["shift"], "42275")
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "LOCOMOTIVE_ALREADY_EXISTS"
    assert db_session.query(models.Locomotive).filter_by(loco_number="42275").count() == 1


@pytest.mark.parametrize("model,technology", [("WAP4", "3_PHASE"), ("WAG9HC", "CONVENTIONAL"), ("WAP8", None)])
def test_invalid_model_or_mismatched_technology_is_refused(client, db_session, env, model, technology):
    resp = _add(client, env["ppio"], "42999", model, technology=technology)
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "LOCOMOTIVE_INVALID"
    assert db_session.query(models.Locomotive).filter_by(loco_number="42999").count() == 0


def test_bl_outage_is_an_actionable_error(client, env, mock_bldcms_client):
    mock_bldcms_client.unavailable = True
    resp = _add(client, env["shift"])
    assert resp.status_code == 503
    assert resp.json()["detail"]["code"] == "LOCOMOTIVE_MASTER_UNAVAILABLE"


def test_model_options_come_from_bl(client, env):
    assert client.get("/api/locomotives/models", headers=env["shift"]).json() == [
        {"loco_model": "WAG9HC", "technology": "3_PHASE"}, {"loco_model": "WAP-7", "technology": "3_PHASE"},
        {"loco_model": "WAP-5", "technology": "3_PHASE"}, {"loco_model": "WAP-4", "technology": "CONVENTIONAL"}]


def test_a_newly_added_locomotive_can_be_shed_in_once_and_only_once(client, db_session, env):
    assert _add(client, env["shift"], "42999", "WAG9HC").status_code == 200
    body = {"loco_number": "42999", "schedule_family": "MINOR", "schedule_variant": "IA", "arrival_condition": "WORKING",
            "arrival_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(), "log_book_bookings": []}
    first = client.post("/api/shed-visits/in", json=body, headers=env["shift"])
    assert first.status_code == 200, first.text
    again = client.post("/api/shed-visits/in", json=body, headers=env["shift"])
    assert again.status_code == 409
    assert db_session.query(models.ShedVisit).filter_by(loco_number="42999").count() == 1


def test_adding_never_touches_existing_visits_or_other_locomotives(client, db_session, env):
    body = {"loco_number": "42275", "schedule_family": "MINOR", "schedule_variant": "IA", "arrival_condition": "WORKING",
            "arrival_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(), "log_book_bookings": []}
    visit = client.post("/api/shed-visits/in", json=body, headers=env["shift"]).json()
    before = [(l.loco_number, l.loco_model, l.technology, l.is_active) for l in db_session.query(models.Locomotive).all()]
    assert _add(client, env["ppio"], "42999").status_code == 200
    db_session.expire_all()
    after = [(l.loco_number, l.loco_model, l.technology, l.is_active) for l in db_session.query(models.Locomotive).all()]
    assert after[: len(before)] == before
    assert db_session.get(models.ShedVisit, visit["id"]).status == "IN_SHED"
