"""PPIO Phase 3: audited shed-visit cancellation and guarded deletion (service + API, SQLite).

Database-level guarantees (migration 097 triggers, actor check, append-only log, write guards, races) are
proven against PostgreSQL separately (release/tests/097_db_integrity.sql and the isolated E2E)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import insert, select

from app.db import models, shared_tables as bl
from tests.conftest import (auth_header, ensure_section, make_booking, make_minor_stages, make_section,
                            make_shed_visit, make_user)

REASON = "Locomotive was shed in twice by mistake"


@pytest.fixture()
def world(db_session):
    ppio = ensure_section(db_session, 9301, "PPIO", "PPIO")
    other = ensure_section(db_session, 9302, "M5", "M5-HR")
    make_user(db_session, 9311, "P3PPIO", "PPIO Sup", "Supervisor", "h", section_id=ppio.id)
    make_user(db_session, 9312, "P3PPTEC", "PPIO Tech", "Technician", "h", section_id=ppio.id)
    make_user(db_session, 9313, "P3ADMIN", "Admin", "Admin", "h")
    make_user(db_session, 9314, "P3SUP", "M5 Sup", "Supervisor", "h", section_id=other.id)
    bl.bl_metadata.create_all(bind=db_session.get_bind())
    return {
        "ppio": auth_header("P3PPIO", "Supervisor", 9311), "ppio_tech": auth_header("P3PPTEC", "Technician", 9312),
        "admin": auth_header("P3ADMIN", "Admin", 9313), "sup": auth_header("P3SUP", "Supervisor", 9314),
    }


def _unplanned(db, id, loco):
    visit = make_shed_visit(db, id, loco, schedule_family=None, schedule_variant=None)
    make_minor_stages(db, id, id * 10)
    return visit


def _checksheet(db, visit_id, **kw):
    row = {"id": visit_id * 100 + 1, "shed_visit_id": visit_id, "section_id": 1, "template_id": 1,
           "status": "DRAFT", "workflow_stage_type": "TEST_BEFORE", **kw}
    cols = {c.name for c in bl.checksheet_header.columns}
    db.execute(insert(bl.checksheet_header).values({k: v for k, v in row.items() if k in cols}))
    db.commit()


def _log(db, visit_id):
    return db.execute(select(models.PpioVisitActionLog).where(models.PpioVisitActionLog.shed_visit_id == visit_id)).scalars().all()


@pytest.mark.parametrize("who", ["admin", "sup"])
def test_only_ppio_may_cancel_delete_or_preview(raw_client, db_session, world, who):
    _unplanned(db_session, 9401, "P3L1")
    for method, path, body in [("get", "/cancellation-preview", None), ("post", "/cancel", {"reason": REASON}),
                               ("post", "/delete-empty", {"reason": REASON, "confirmation": "P3L1"})]:
        r = getattr(raw_client, method)(f"/api/planning/visits/9401{path}", headers=world[who],
                                        **({"json": body} if body else {}))
        assert r.status_code == 403, (path, r.text)
    assert db_session.get(models.ShedVisit, 9401).status == "IN_SHED" and not _log(db_session, 9401)


def test_admin_visit_deletion_restored_but_still_password_verified(raw_client, db_session, world):
    """Migration 107 restores the Admin route; it is no longer PPIO-only, but a wrong password deletes nothing."""
    _unplanned(db_session, 9402, "P3L2")
    r = raw_client.request("DELETE", "/api/admin/shed-visits/9402", headers=world["admin"], json={})
    assert r.status_code == 422 and "VISIT_DELETION_PPIO_ONLY" not in r.text   # password/reason required
    assert db_session.get(models.ShedVisit, 9402) is not None


@pytest.mark.parametrize("reason", ["", "short", "aaaaaaaaaaaa", "xxxxx yyyyy", "my password is hunter22"])
def test_meaningful_reason_is_mandatory(raw_client, db_session, world, reason):
    _unplanned(db_session, 9403, "P3L3")
    r = raw_client.post("/api/planning/visits/9403/cancel", headers=world["ppio"], json={"reason": reason})
    assert r.status_code in (400, 422)
    assert db_session.get(models.ShedVisit, 9403).status == "IN_SHED"


def test_ppio_deletes_an_empty_unplanned_visit_with_audit_snapshot(raw_client, db_session, world):
    _unplanned(db_session, 9404, "P3L4")
    r = raw_client.post("/api/planning/visits/9404/delete-empty", headers=world["ppio_tech"],
                        json={"reason": REASON, "confirmation": "WRONG"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "CONFIRMATION_MISMATCH"
    r = raw_client.post("/api/planning/visits/9404/delete-empty", headers=world["ppio_tech"],
                        json={"reason": REASON, "confirmation": "p3l4"})
    assert r.status_code == 200, r.text
    db_session.expire_all()
    assert db_session.get(models.ShedVisit, 9404) is None
    (row,) = _log(db_session, 9404)
    assert (row.action, row.actor_employee_id, row.reason, row.status_before) == ("DELETE", "P3PPTEC", REASON, "IN_SHED")
    assert row.evidence["deleted_rows"]["visit"]["loco_number"] == "P3L4" and row.evidence["deleted_rows"]["stages"]


def test_pre_planning_test_before_blocks_deletion_but_allows_cancellation(raw_client, db_session, world):
    _unplanned(db_session, 9405, "P3L5")
    _checksheet(db_session, 9405, schedule_family=None, schedule_variant=None)
    pv = raw_client.get("/api/planning/visits/9405/cancellation-preview", headers=world["ppio"]).json()
    assert pv["evidence"]["pre_planning_test_checksheets"] == 1 and pv["delete_refusals"] and not pv["cancel_refusals"]
    r = raw_client.post("/api/planning/visits/9405/delete-empty", headers=world["ppio"],
                        json={"reason": REASON, "confirmation": "P3L5"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "DELETION_REFUSED"
    r = raw_client.post("/api/planning/visits/9405/cancel", headers=world["ppio"], json={"reason": REASON})
    assert r.status_code == 200, r.text
    db_session.expire_all()
    v = db_session.get(models.ShedVisit, 9405)
    assert (v.status, v.cancelled_by_user_id, v.cancellation_reason) == ("CANCELLED", 9311, REASON)
    assert db_session.execute(select(bl.checksheet_header.c.id).where(bl.checksheet_header.c.shed_visit_id == 9405)).all()
    (row,) = _log(db_session, 9405)
    assert row.action == "CANCEL" and row.evidence["checksheets"] == {"DRAFT": 1}
    r = raw_client.post("/api/planning/visits/9405/cancel", headers=world["ppio"], json={"reason": REASON})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "ALREADY_CANCELLED"


def test_cancelled_visit_does_not_block_a_new_shed_in(db_session, world):
    _unplanned(db_session, 9406, "P3L6")
    from app.services import ppio_visit_cancellation_service as svc
    svc.cancel_visit(db_session, 9406, actor=db_session.get(models.User, 9311), reason=REASON)
    db_session.commit()
    make_shed_visit(db_session, 9407, "P3L6", schedule_family=None, schedule_variant=None)   # unique open index
    assert db_session.get(models.ShedVisit, 9407).status == "IN_SHED"


def test_open_booking_refuses_cancellation(raw_client, db_session, world):
    _unplanned(db_session, 9408, "P3L8")
    make_booking(db_session, 9481, 9408)
    r = raw_client.post("/api/planning/visits/9408/cancel", headers=world["ppio"], json={"reason": REASON})
    assert r.status_code == 409 and "open booking" in r.json()["detail"]["message"]
    assert not _log(db_session, 9408)


@pytest.mark.parametrize("status_", ["READY", "CLOSED"])
def test_historical_visits_are_protected(raw_client, db_session, world, status_):
    kw = {"departed_at": datetime.now(timezone.utc), "departure_source": "DASHBOARD"} if status_ == "CLOSED" else {}
    make_shed_visit(db_session, 9409, "P3L9", status=status_, **kw) if status_ == "CLOSED" else None
    if status_ == "READY":
        v = make_shed_visit(db_session, 9409, "P3L9")
        v.schedule_started_at = v.arrival_at; v.ready_at = v.arrival_at; v.ready_source = "DASHBOARD"; v.status = "READY"
        db_session.commit()
    for path, body in [("/cancel", {"reason": REASON}), ("/delete-empty", {"reason": REASON, "confirmation": "P3L9"})]:
        r = raw_client.post(f"/api/planning/visits/9409{path}", headers=world["ppio"], json=body)
        assert r.status_code == 409, r.text
    assert not _log(db_session, 9409)


def test_major_visit_is_never_deleted_and_started_major_never_cancelled(raw_client, db_session, world):
    v = make_shed_visit(db_session, 9410, "P3LA", schedule_family="MAJOR", schedule_variant="IOH")
    v.visit_type = "MAJOR"; v.schedule_started_at = v.arrival_at; db_session.commit()
    r = raw_client.post("/api/planning/visits/9410/delete-empty", headers=world["ppio"],
                        json={"reason": REASON, "confirmation": "P3LA"})
    assert r.status_code == 409 and "MAJOR visits are never deleted" in r.json()["detail"]["message"]
    r = raw_client.post("/api/planning/visits/9410/cancel", headers=world["ppio"], json={"reason": REASON})
    assert r.status_code == 409 and "MAJOR" in r.json()["detail"]["message"]


def test_planned_visit_cannot_be_deleted(raw_client, db_session, world):
    make_shed_visit(db_session, 9411, "P3LB")
    r = raw_client.post("/api/planning/visits/9411/delete-empty", headers=world["ppio"],
                        json={"reason": REASON, "confirmation": "P3LB"})
    assert r.status_code == 409 and "planned" in r.json()["detail"]["message"]


def test_unknown_fields_are_refused(raw_client, db_session, world):
    _unplanned(db_session, 9412, "P3LC")
    r = raw_client.post("/api/planning/visits/9412/cancel", headers=world["ppio"],
                        json={"reason": REASON, "actor_employee_id": "SOMEONE"})
    assert r.status_code == 422
