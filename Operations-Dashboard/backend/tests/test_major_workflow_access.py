"""Major (IOH/TOH) visits can open the read-only workflow page; nothing else changes.

Production bug: Shed In under a Major Schedule could not open Open Workflow - the summary route refused
every non-MINOR visit (409 WORKFLOW_NOT_APPLICABLE), so the Admin-only Delete Shed In on that page was
unreachable for a mistaken Major Shed In. The summary now serves MAJOR (no stages), while:
  * every Minor stage ACTION and stage reconciliation still refuses MAJOR;
  * an unclassified visit still has no workflow;
  * opening the page changes nothing;
  * deletion stays Admin-only, password-verified, reasoned and confirmed - opening the page grants nothing.
"""

from datetime import datetime, timezone

import pytest

from app.core.rate_limit import limiter
from app.db import models, shared_tables as bl
from tests.conftest import auth_header, hash_password, make_minor_stages

PASSWORD = "correct-horse-battery"
MAJOR_VISITS = {701: ("32032", "TOH"), 702: ("31120", "IOH"), 703: ("30476", "TOH")}   # WAP-7 / WAG9HC / WAP-5 style
MINOR_VISIT = 710


@pytest.fixture(autouse=True)
def _clean_limiter():
    limiter.reset_for_tests()
    yield
    limiter.reset_for_tests()


@pytest.fixture()
def world(db_session):
    bl.bl_metadata.create_all(bind=db_session.get_bind())
    db_session.add(models.Section(id=1, name="M4-HR", code="M4-HR"))
    db_session.add_all([
        models.User(id=1, employee_id="ADM1", name="Admin", mobile="9000000001", role="Admin", is_active=True,
                    password_hash=hash_password(PASSWORD)),
        models.User(id=3, employee_id="SUP1", name="Supervisor", mobile="9000000003", role="Supervisor",
                    is_active=True, section_id=1, password_hash=hash_password(PASSWORD)),
        models.User(id=4, employee_id="TEC1", name="Technician", mobile="9000000011", role="Technician",
                    is_active=True, section_id=1, password_hash=hash_password(PASSWORD)),
    ])
    now = datetime.now(timezone.utc)
    for vid, (loco, variant) in MAJOR_VISITS.items():
        db_session.add(models.ShedVisit(id=vid, loco_number=loco, arrival_at=now, schedule_family="MAJOR",
                                        schedule_variant=variant, status="IN_SHED", created_at=now, updated_at=now))
    db_session.add(models.ShedVisit(id=MINOR_VISIT, loco_number="39126", arrival_at=now, schedule_family="MINOR",
                                    schedule_variant="IA", status="IN_SHED", created_at=now, updated_at=now))
    db_session.add(models.ShedVisit(id=720, loco_number="39127", arrival_at=now, schedule_family=None,
                                    schedule_variant=None, status="IN_SHED", created_at=now, updated_at=now))
    db_session.commit()
    make_minor_stages(db_session, MINOR_VISIT, base_id=7100)
    # BL's mirror tables outlive a test's session here: start from this test's own clean rows.
    db_session.execute(bl.digital_signatures.delete().where(bl.digital_signatures.c.id == 6001))
    db_session.execute(bl.checksheet_header.delete().where(bl.checksheet_header.c.id == 5001))
    # A signed M4-HR Major checksheet on visit 701 (the M4-HR split's per-model performa).
    db_session.execute(bl.checksheet_header.insert().values(
        id=5001, shed_visit_id=701, locomotive_id=1, section_id=1, template_id=880, schedule_family="MAJOR",
        schedule_variant="TOH", status="APPROVED", created_at=now))
    db_session.execute(bl.digital_signatures.insert().values(
        id=6001, checksheet_id=5001, supervisor_id=3, supervisor_name="Supervisor", supervisor_employee_id="SUP1",
        signing_timestamp=now, signature_hash="abc", verification_status="VALID", provider="EMBRIDGE"))
    db_session.commit()
    return db_session


def admin():
    return auth_header("ADM1", "Admin", 1)


def supervisor():
    return auth_header("SUP1", "Supervisor", 3)


def technician():
    return auth_header("TEC1", "Technician", 4)


def _bl_state(db):
    return (db.execute(bl.checksheet_header.select().order_by(bl.checksheet_header.c.id)).fetchall(),
            db.execute(bl.digital_signatures.select()).fetchall())


# ----------------------------------------------------------------------------- the workflow page --

@pytest.mark.parametrize("visit_id", sorted(MAJOR_VISITS))
def test_a_major_visit_opens_its_workflow_with_no_minor_stages(client, world, visit_id):
    resp = client.get(f"/api/shed-visits/{visit_id}/workflow", headers=supervisor())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["schedule_family"] == "MAJOR" and body["schedule_variant"] == MAJOR_VISITS[visit_id][1]
    assert body["stages"] == []                     # never Test Before / Inspection / Test After for MAJOR
    assert body["loco_number"] == MAJOR_VISITS[visit_id][0]


def test_the_minor_workflow_is_unchanged(client, world):
    resp = client.get(f"/api/shed-visits/{MINOR_VISIT}/workflow", headers=supervisor())
    assert resp.status_code == 200
    assert [s["stage_type"] for s in resp.json()["stages"]] == ["TEST_BEFORE", "SCHEDULE_INSPECTION", "TEST_AFTER"]


def test_an_unclassified_visit_still_has_no_workflow(client, world):
    resp = client.get("/api/shed-visits/720/workflow", headers=supervisor())
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "WORKFLOW_NOT_APPLICABLE"


def test_opening_a_major_workflow_changes_nothing(client, world):
    before = (world.get(models.ShedVisit, 701).updated_at, _bl_state(world))
    for headers in (admin(), supervisor(), technician()):
        client.get("/api/shed-visits/701/workflow", headers=headers)
    world.expire_all()
    assert (world.get(models.ShedVisit, 701).updated_at, _bl_state(world)) == before
    assert world.query(models.ShedVisitStage).filter_by(shed_visit_id=701).count() == 0


@pytest.mark.parametrize("method, path, body", [
    ("post", "/api/shed-visits/701/stages/test-before/start", {"occurred_at": "2026-11-23T10:00:00+05:30"}),
    ("post", "/api/shed-visits/701/stages/test-before/skip", {"reason": "not applicable"}),
    ("post", "/api/shed-visits/701/stages/test-after/start", {"occurred_at": "2026-11-23T10:00:00+05:30"}),
    ("post", "/api/shed-visits/701/reconcile-checksheet-stages", None),
])
def test_minor_stage_actions_still_refuse_a_major_visit(client, world, method, path, body):
    kwargs = {"headers": supervisor()}
    if body is not None:
        kwargs["json"] = body
    resp = client.request(method.upper(), path, **kwargs)
    assert resp.status_code in (403, 409), resp.text
    assert world.query(models.ShedVisitStage).filter_by(shed_visit_id=701).count() == 0


# -------------------------------------------------------------------------- deletion safeguards --

@pytest.mark.parametrize("headers_fn", [supervisor, technician])
def test_non_admins_cannot_preview_or_delete_a_major_visit(client, world, headers_fn):
    assert client.get("/api/admin/shed-visits/701/deletion-preview", headers=headers_fn()).status_code == 403
    resp = client.request("DELETE", "/api/admin/shed-visits/701", headers=headers_fn(),
                          json={"password": PASSWORD, "reason": "mistaken major shed in",
                                "confirmation": "DELETE 32032 TOH"})
    assert resp.status_code == 403
    assert world.get(models.ShedVisit, 701) is not None


def test_the_admin_preview_of_a_major_visit_names_its_signed_checksheet(client, world):
    resp = client.get("/api/admin/shed-visits/701/deletion-preview", headers=admin())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    text = str(body)
    assert "checksheet_header" in text and "digital_signatures" in text
    assert any("signed" in w.lower() for w in body.get("warnings", []))


@pytest.mark.parametrize("payload, code", [
    ({"password": "wrong", "reason": "mistaken major shed in", "confirmation": "DELETE 32032 TOH"}, 401),
    ({"password": PASSWORD, "reason": "short", "confirmation": "DELETE 32032 TOH"}, 422),
    # Visit 701 holds a signed checksheet, so the evidence guard answers before the confirmation is read.
    ({"password": PASSWORD, "reason": "mistaken major shed in", "confirmation": "DELETE 32032"}, 409),
])
def test_an_admin_deletion_of_a_major_visit_still_needs_password_reason_and_confirmation(client, world, payload, code):
    before = _bl_state(world)
    resp = client.request("DELETE", "/api/admin/shed-visits/701", headers=admin(), json=payload)
    assert resp.status_code == code, resp.text
    world.expire_all()
    assert world.get(models.ShedVisit, 701) is not None and _bl_state(world) == before
    assert world.query(models.AdminDeletionEvent).count() == 0


# ------------------------------------------------- MAJOR deletion guard (approved 2026-11-23) --

VALID = {"password": PASSWORD, "reason": "mistaken major shed in - wrong locomotive"}


def _delete(client, vid, loco_variant):
    return client.request("DELETE", f"/api/admin/shed-visits/{vid}", headers=admin(),
                          json={**VALID, "confirmation": f"DELETE {loco_variant}"})


def _add_checksheet(db, cid, vid, status, family="MAJOR"):
    db.execute(bl.checksheet_header.delete().where(bl.checksheet_header.c.id == cid))
    db.execute(bl.checksheet_header.insert().values(
        id=cid, shed_visit_id=vid, locomotive_id=1, section_id=1, template_id=881, schedule_family=family,
        schedule_variant="TOH" if family == "MAJOR" else "IA", status=status, created_at=datetime.now(timezone.utc)))
    db.commit()


def _cleanup(db, *cids):
    for cid in cids:
        db.execute(bl.checksheet_header.delete().where(bl.checksheet_header.c.id == cid))
    db.execute(bl.minor_inspection_section_signoff.delete().where(bl.minor_inspection_section_signoff.c.id == 8801))
    db.commit()


def test_an_empty_mistaken_major_shed_in_can_still_be_deleted(client, world):
    preview = client.get("/api/admin/shed-visits/703/deletion-preview", headers=admin()).json()
    assert not any("NOT PERMITTED" in w for w in preview["warnings"])
    resp = _delete(client, 703, "30476 TOH")
    assert resp.status_code == 200, resp.text
    world.expire_all()
    assert world.get(models.ShedVisit, 703) is None
    assert world.query(models.AdminDeletionEvent).filter_by(shed_visit_id=703).count() == 1   # audited


@pytest.mark.parametrize("status", ["DRAFT", "REJECTED"])
def test_a_major_shed_in_with_only_unfinished_drafts_can_be_deleted(client, world, status):
    _add_checksheet(world, 5101, 702, status)
    try:
        assert _delete(client, 702, "31120 IOH").status_code == 200
    finally:
        _cleanup(world, 5101)


@pytest.mark.parametrize("status", ["SUBMITTED", "UNDER_REVIEW", "APPROVED"])
def test_a_major_visit_with_finalized_checksheets_cannot_be_deleted(client, world, status):
    _add_checksheet(world, 5102, 702, status)
    try:
        resp = _delete(client, 702, "31120 IOH")
        assert resp.status_code == 409 and resp.json()["detail"]["code"] == "MAJOR_VISIT_HAS_MAINTENANCE_EVIDENCE"
        preview = client.get("/api/admin/shed-visits/702/deletion-preview", headers=admin()).json()
        assert "NOT PERMITTED" in preview["warnings"][0]
        world.expire_all()
        assert world.get(models.ShedVisit, 702) is not None
        assert world.execute(bl.checksheet_header.select().where(bl.checksheet_header.c.id == 5102)).first() is not None
        assert world.query(models.AdminDeletionEvent).count() == 0
    finally:
        _cleanup(world, 5102)


def test_a_major_visit_with_an_approved_signed_checksheet_cannot_be_deleted_even_with_valid_inputs(client, world):
    before = _bl_state(world)
    resp = _delete(client, 701, "32032 TOH")
    assert resp.status_code == 409
    msg = resp.json()["detail"]["message"]
    assert "digitally signed" in msg and "approved" in msg
    world.expire_all()
    assert world.get(models.ShedVisit, 701) is not None and _bl_state(world) == before


def test_a_major_visit_with_a_signed_section_signoff_cannot_be_deleted(client, world):
    world.execute(bl.minor_inspection_section_signoff.delete().where(bl.minor_inspection_section_signoff.c.id == 8801))
    world.execute(bl.minor_inspection_section_signoff.insert().values(
        id=8801, shed_visit_id=702, section_id=1, status="SIGNED", signed_at=datetime.now(timezone.utc)))
    world.commit()
    try:
        resp = _delete(client, 702, "31120 IOH")
        assert resp.status_code == 409 and "signed section sign-off" in resp.json()["detail"]["message"]
        assert world.get(models.ShedVisit, 702) is not None
    finally:
        _cleanup(world)


def test_a_major_visit_with_attended_defects_or_already_ready_cannot_be_deleted(client, world):
    now = datetime.now(timezone.utc)
    world.add(models.Booking(id=9701, shed_visit_id=702, booking_source="LOG_BOOK", description="defect",
                             status="ATTENDED", created_at=now, updated_at=now))
    world.commit()
    world.add(models.BookingSectionAssignment(booking_id=9701, section_id=1, status="ATTENDED",
                                              assignment_source="AUTO_MAPPING", assigned_at=now, started_at=now,
                                              attended_at=now, updated_at=now))
    world.commit()
    resp = _delete(client, 702, "31120 IOH")
    assert resp.status_code == 409 and "attended defect" in resp.json()["detail"]["message"]
    v = world.get(models.ShedVisit, 703)
    v.status = "READY"
    world.commit()
    resp = _delete(client, 703, "30476 TOH")
    assert resp.status_code == 409 and "already READY" in resp.json()["detail"]["message"]


def test_minor_deletion_is_unchanged_even_with_signed_work(client, world):
    _add_checksheet(world, 5103, MINOR_VISIT, "APPROVED", family="MINOR")
    try:
        resp = client.request("DELETE", f"/api/admin/shed-visits/{MINOR_VISIT}", headers=admin(),
                              json={**VALID, "confirmation": "DELETE 39126 IA"})
        assert resp.status_code == 200, resp.text
    finally:
        _cleanup(world, 5103)
