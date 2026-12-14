"""PPIO centralized planning, Phase 1 (2026-11-26).

Uses `raw_client` throughout: the real API, with no legacy Shed In translation (see conftest).

  * D1 - active PPIO Supervisors and Technicians: identical capabilities, web access, org-wide reads.
  * D8 - PPIO may Shed In, and nothing else of locomotive movement.
  * Shed In takes no schedule; the visit is UNPLANNED: no stages, no package, no lifecycle action.
  * Initial assignment (PPIO/Admin only): atomic schedule + stages + package + audit event,
    retrospective effective start within [arrival, now], one winner, BL-DCMS failure leaves nothing.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.core import authz
from app.db import models
from tests.conftest import auth_header, ensure_section, hash_password, make_user

PW = "pw-Phase1!"
SHIFT, M1, PPIO, M2 = 18, 9, 40, 41
LOCO, LOCO2 = "41771", "43710"


def _now():
    return datetime.now(timezone.utc)


@pytest.fixture()
def world(db_session, mock_loco_client, mock_bldcms_client):
    ensure_section(db_session, id=SHIFT, code="SHIFT", name="SHIFT")
    ensure_section(db_session, id=M1, code="M1-HR", name="M1-HR")
    ensure_section(db_session, id=PPIO, code="PPIO", name="PPIO")
    ensure_section(db_session, id=M2, code="M2-HR", name="M2-HR")
    ensure_section(db_session, id=42, code="PPIO-X", name="PPIO")  # display name only - not PPIO
    pw = hash_password(PW)
    users = {
        "ppio_sup": make_user(db_session, 1, "PPSUP", "PPIO Sup", "Supervisor", pw, section_id=PPIO),
        "ppio_tech": make_user(db_session, 2, "PPTECH", "PPIO Tech", "Technician", pw, section_id=PPIO),
        "shift_sup": make_user(db_session, 3, "SHSUP", "Shift Sup", "Supervisor", pw, section_id=SHIFT),
        "shift_tech": make_user(db_session, 4, "SHTECH", "Shift Tech", "Technician", pw, section_id=SHIFT),
        "m2_sup": make_user(db_session, 5, "M2SUP", "M2 Sup", "Supervisor", pw, section_id=M2),
        "m2_tech": make_user(db_session, 6, "M2TECH", "M2 Tech", "Technician", pw, section_id=M2),
        "admin": make_user(db_session, 7, "ADMIN1", "Admin", "Admin", pw, section_id=None),
        "fake_tech": make_user(db_session, 8, "FAKETECH", "Name-only PPIO Tech", "Technician", pw, section_id=42),
    }
    for loco in (LOCO, LOCO2):
        mock_loco_client.add_locomotive(loco, loco_type="WAG9H")
    for variant in ("IA", "IB", "IC"):
        for stage, n in (("TEST_BEFORE", 1), ("SCHEDULE_INSPECTION", 2), ("TEST_AFTER", 3)):
            mock_bldcms_client.add_applicability(
                technology="WAG9H", schedule_family="MINOR", schedule_variant=variant,
                workflow_stage_type=stage, template_id=170 + n,
                section_id=SHIFT if stage != "SCHEDULE_INSPECTION" else M1)
    mock_bldcms_client.add_major_requirement(loco_type="WAG9H", template_id=85, section_id=M1,
                                             template_name="Bogie Frame-1", equipment_id=60)
    headers = {k: auth_header(u.employee_id, u.role, u.id) for k, u in users.items()}
    return {"users": users, "h": headers, "db": db_session, "bl": mock_bldcms_client}


def _shed_in(client, headers, loco=LOCO, arrival=None, **extra):
    return client.post("/api/shed-visits/in", json={
        "loco_number": loco, "arrival_at": (arrival or _now() - timedelta(hours=3)).isoformat(),
        "arrival_condition": "WORKING", "log_book_bookings": [], **extra}, headers=headers)


def _assign(client, headers, visit_id, variant="IA", family="MINOR", effective=None):
    return client.post(f"/api/planning/visits/{visit_id}/schedule", json={
        "schedule_family": family, "schedule_variant": variant,
        "effective_from": (effective or _now() - timedelta(hours=2)).isoformat()}, headers=headers)


def _counts(db, visit_id):
    db.expire_all()
    return (db.query(models.ShedVisitStage).filter_by(shed_visit_id=visit_id).count(),
            db.query(models.ShedVisitChecksheetPackage).filter_by(shed_visit_id=visit_id).count())


# ------------------------------------------------------------------------------ D1: RBAC --

def test_both_ppio_roles_hold_identical_capabilities(raw_client, world):
    sup = raw_client.get("/api/auth/me", headers=world["h"]["ppio_sup"]).json()
    tech = raw_client.get("/api/auth/me", headers=world["h"]["ppio_tech"]).json()
    assert sup["capabilities"] == tech["capabilities"]
    assert sup["permissions"]["can_route_bookings"] is tech["permissions"]["can_route_bookings"] is True
    caps = tech["capabilities"]
    assert caps["is_ppio_member"] and caps["can_read_operations_org_wide"]
    assert caps["can_shed_in"] and caps["can_assign_schedule"] and caps["can_read_booking_pool"]
    assert caps["can_manage_locomotives"]
    for denied in ("can_manage_loco_movement", "can_skip_test_before", "can_admin", "can_access_all_sections"):
        assert caps[denied] is False, denied
    assert tech["role"] == "Technician"  # stored role untouched


def test_ppio_technician_can_log_in_and_other_technicians_still_cannot(raw_client, world):
    ok = raw_client.post("/api/auth/login", json={"employee_id": "PPTECH", "password": PW})
    assert ok.status_code == 200
    for emp in ("SHTECH", "M2TECH", "FAKETECH"):
        r = raw_client.post("/api/auth/login", json={"employee_id": emp, "password": PW})
        assert r.status_code == 403, emp
        assert raw_client.get("/api/auth/me", headers=world["h"][{"SHTECH": "shift_tech", "M2TECH": "m2_tech",
                                                                   "FAKETECH": "fake_tech"}[emp]]).status_code == 403


def test_inactive_ppio_technician_is_refused(raw_client, world):
    world["users"]["ppio_tech"].is_active = False
    world["db"].commit()
    assert raw_client.get("/api/auth/me", headers=world["h"]["ppio_tech"]).status_code == 401


def test_non_ppio_authorization_is_unchanged(world):
    u = world["users"]
    assert authz.can_manage_loco_movement(u["shift_sup"]) is True
    assert authz.can_shed_in(u["m2_sup"]) is False and authz.can_assign_schedule(u["shift_sup"]) is False
    assert authz.can_read_operations_org_wide(u["m2_sup"]) is False
    assert authz.can_read_operations_org_wide(u["shift_sup"]) is False
    assert authz.can_access_operations_dashboard(u["shift_tech"]) is False
    assert authz.can_access_all_sections(u["ppio_tech"]) is False  # writes keyed on it stay Admin-only


def test_ppio_never_gains_movement_even_if_configured(world, monkeypatch):
    from app.core import config

    monkeypatch.setattr(config.get_settings(), "loco_movement_section_codes", "SHIFT,PPIO")
    for key in ("ppio_sup", "ppio_tech"):
        assert authz.can_manage_loco_movement(world["users"][key]) is False


def test_ppio_reads_org_wide_visit_history_scope(world):
    from app.services.visit_history_service import scope_for

    assert scope_for(world["users"]["ppio_tech"]) is None
    assert scope_for(world["users"]["ppio_sup"]) is None
    assert scope_for(world["users"]["m2_sup"]) == M2


@pytest.mark.parametrize("who", ["ppio_sup", "ppio_tech"])
def test_ppio_reads_the_global_booking_pool(raw_client, world, who):
    assert raw_client.get("/api/bookings", headers=world["h"][who]).status_code == 200


@pytest.mark.parametrize("who", ["ppio_sup", "ppio_tech"])
def test_ppio_reads_any_sections_booking_summary(raw_client, world, who, monkeypatch):
    from app.services import booking_service

    asked = []
    real = booking_service.get_section_summary
    monkeypatch.setattr(booking_service, "get_section_summary", lambda db, sid: asked.append(sid) or real(db, sid))
    assert raw_client.get(f"/api/bookings/summary?section_id={M2}", headers=world["h"][who]).status_code == 200
    # A maintenance Supervisor naming another section still gets only their own (unchanged).
    assert raw_client.get(f"/api/bookings/summary?section_id={M1}", headers=world["h"]["m2_sup"]).status_code == 200
    assert asked == [M2, M2]


@pytest.mark.parametrize("who", ["ppio_sup", "ppio_tech"])
def test_ppio_is_refused_maintenance_and_admin_writes(raw_client, world, who):
    v = _shed_in(raw_client, world["h"]["shift_sup"]).json()["id"]
    assert _assign(raw_client, world["h"]["ppio_sup"], v).status_code == 200
    h = world["h"][who]
    now = _now().isoformat()
    assert raw_client.post(f"/api/shed-visits/{v}/start-schedule", json={"started_at": now}, headers=h).status_code == 403
    assert raw_client.post(f"/api/shed-visits/{v}/complete-schedule", json={"completed_at": now}, headers=h).status_code == 403
    assert raw_client.post(f"/api/shed-visits/{v}/out", json={"departed_at": now}, headers=h).status_code in (403, 422)
    assert raw_client.post(f"/api/shed-visits/{v}/stages/test-before/skip", json={"reason": "x"}, headers=h).status_code == 403
    assert raw_client.get("/api/admin/deletion/events", headers=h).status_code in (403, 404)
    assert raw_client.get(f"/api/sections/M2-HR/assignments", headers=h).status_code == 403


# ------------------------------------------------------------------- Shed In without schedule --

@pytest.mark.parametrize("who", ["shift_sup", "ppio_sup", "ppio_tech", "admin"])
def test_shed_in_without_schedule_creates_an_unplanned_visit(raw_client, world, who):
    r = _shed_in(raw_client, world["h"][who])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["schedule_family"] is None and body["planning_status"] == "UNPLANNED"
    assert body["stages_created"] == 0 and body["status"] == "IN_SHED"
    assert _counts(world["db"], body["id"]) == (0, 0)  # no stages, no package


@pytest.mark.parametrize("who", ["m2_sup", "shift_tech", "m2_tech", "fake_tech"])
def test_shed_in_is_refused_to_everyone_else(raw_client, world, who):
    assert _shed_in(raw_client, world["h"][who]).status_code == 403


def test_shed_in_refuses_a_schedule(raw_client, world):
    r = _shed_in(raw_client, world["h"]["shift_sup"], schedule_family="MINOR", schedule_variant="IA")
    assert r.status_code == 422
    assert "PPIO" in r.text
    assert world["db"].query(models.ShedVisit).count() == 0


def test_duplicate_open_visit_is_still_refused(raw_client, world):
    assert _shed_in(raw_client, world["h"]["shift_sup"]).status_code == 200
    r = _shed_in(raw_client, world["h"]["ppio_tech"])
    assert r.status_code == 409 and r.json()["detail"]["code"] == "LOCO_ALREADY_IN_SHED"


def test_an_unplanned_visit_offers_and_permits_no_lifecycle_action(raw_client, world):
    v = _shed_in(raw_client, world["h"]["shift_sup"]).json()["id"]
    current = next(x for x in raw_client.get("/api/shed-visits/current", headers=world["h"]["shift_sup"]).json()
                   if x["id"] == v)
    assert current["planning_status"] == "UNPLANNED"
    assert current["display_label"] == "Awaiting PPIO Planning"
    assert current["available_actions"] == [] and current["schedule_start"] is None
    now = _now().isoformat()
    r = raw_client.post(f"/api/shed-visits/{v}/start-schedule", json={"started_at": now}, headers=world["h"]["shift_sup"])
    assert r.status_code == 409 and r.json()["detail"]["code"] == "SCHEDULE_NOT_ASSIGNED"
    r = raw_client.post(f"/api/shed-visits/{v}/complete-schedule", json={"completed_at": now}, headers=world["h"]["shift_sup"])
    assert r.status_code == 409 and r.json()["detail"]["code"] == "SCHEDULE_NOT_ASSIGNED"
    r = raw_client.get(f"/api/shed-visits/{v}/shed-out-eligibility", headers=world["h"]["shift_sup"])
    assert r.status_code == 409 and r.json()["detail"]["code"] == "SCHEDULE_NOT_ASSIGNED"
    r = raw_client.post(f"/api/shed-visits/{v}/out", json={"departed_at": now}, headers=world["h"]["shift_sup"])
    assert r.status_code == 409
    world["db"].expire_all()
    assert world["db"].get(models.ShedVisit, v).schedule_started_at is None


def test_active_visit_feed_reports_unplanned_visits_with_null_schedule(raw_client, world, monkeypatch):
    from app.services import shed_visit_service

    v = _shed_in(raw_client, world["h"]["shift_sup"]).json()["id"]
    row = next(x for x in shed_visit_service.list_active_visits(world["db"]) if x.shed_visit_id == v)
    assert row.schedule_family is None and row.schedule_variant is None and row.test_before_status is None


# ------------------------------------------------------------------- initial assignment --

@pytest.mark.parametrize("who", ["ppio_sup", "ppio_tech", "admin"])
def test_initial_assignment_creates_stages_package_and_event_atomically(raw_client, world, who):
    arrival = _now() - timedelta(hours=4)
    v = _shed_in(raw_client, world["h"]["shift_sup"], arrival=arrival).json()["id"]
    effective = arrival + timedelta(minutes=30)  # retrospective: before "now", after arrival
    r = _assign(raw_client, world["h"][who], v, variant="IB", effective=effective)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["planning_status"] == "PLANNED" and body["schedule_variant"] == "IB"
    assert body["planned_via"] == "PPIO_PLANNING" and body["stage_count"] == 3
    assert body["requirement_count"] == 3 and body["work_package_generated"]
    stages, packages = _counts(world["db"], v)
    assert (stages, packages) == (3, 1)
    ev = world["db"].query(models.ShedVisitEvent).filter_by(shed_visit_id=v, event_type="SCHEDULE_CHANGED").one()
    assert ev.event_data["action"] == "SCHEDULE_ASSIGNED"
    assert ev.event_data["to"] == {"schedule_family": "MINOR", "schedule_variant": "IB"}
    eff = ev.event_time if ev.event_time.tzinfo else ev.event_time.replace(tzinfo=timezone.utc)
    rec = ev.created_at if ev.created_at.tzinfo else ev.created_at.replace(tzinfo=timezone.utc)
    assert abs((eff - effective).total_seconds()) < 1     # the planning fact, retrospective
    assert rec > eff + timedelta(hours=3)                   # the server's audit time, NOT back-dated
    assert ev.created_by == world["users"][who].id
    history = raw_client.get(f"/api/planning/visits/{v}/history", headers=world["h"]["shift_sup"]).json()
    assert [h["action"] for h in history] == ["SHED_IN", "SCHEDULE_ASSIGNED"]
    # Planned now: SHIFT's normal workflow is available again, and unchanged.
    current = next(x for x in raw_client.get("/api/shed-visits/current", headers=world["h"]["shift_sup"]).json()
                   if x["id"] == v)
    assert current["display_label"] == "Spare IB" and current["schedule_start"] is not None


def test_major_assignment_generates_package_without_stages(raw_client, world):
    v = _shed_in(raw_client, world["h"]["shift_sup"]).json()["id"]
    r = _assign(raw_client, world["h"]["ppio_tech"], v, family="MAJOR", variant="TOH")
    assert r.status_code == 200, r.text
    assert _counts(world["db"], v) == (0, 1)


@pytest.mark.parametrize("who", ["shift_sup", "m2_sup", "shift_tech", "fake_tech"])
def test_only_ppio_and_admin_may_assign(raw_client, world, who):
    v = _shed_in(raw_client, world["h"]["shift_sup"]).json()["id"]
    assert _assign(raw_client, world["h"][who], v).status_code == 403
    assert _counts(world["db"], v) == (0, 0)


def test_effective_start_cannot_precede_arrival_or_be_in_the_future(raw_client, world):
    arrival = _now() - timedelta(hours=2)
    v = _shed_in(raw_client, world["h"]["shift_sup"], arrival=arrival).json()["id"]
    r = _assign(raw_client, world["h"]["ppio_sup"], v, effective=arrival - timedelta(minutes=1))
    assert r.status_code == 422 and r.json()["detail"]["code"] == "EFFECTIVE_FROM_BEFORE_ARRIVAL"
    r = _assign(raw_client, world["h"]["ppio_sup"], v, effective=_now() + timedelta(hours=1))
    assert r.status_code == 422 and r.json()["detail"]["code"] == "EFFECTIVE_FROM_IN_FUTURE"
    assert _assign(raw_client, world["h"]["ppio_sup"], v, effective=arrival).status_code == 200  # = arrival is fine


def test_effective_start_requires_a_timezone(raw_client, world):
    v = _shed_in(raw_client, world["h"]["shift_sup"]).json()["id"]
    r = raw_client.post(f"/api/planning/visits/{v}/schedule", json={
        "schedule_family": "MINOR", "schedule_variant": "IA", "effective_from": "2026-11-26T08:00:00"},
        headers=world["h"]["ppio_sup"])
    assert r.status_code == 422


def test_a_second_assignment_is_refused_as_phase_2(raw_client, world):
    v = _shed_in(raw_client, world["h"]["shift_sup"]).json()["id"]
    assert _assign(raw_client, world["h"]["ppio_sup"], v, variant="IA").status_code == 200
    r = _assign(raw_client, world["h"]["ppio_tech"], v, variant="IC")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "SCHEDULE_ALREADY_ASSIGNED"
    assert "Phase 2" in r.json()["detail"]["message"]
    world["db"].expire_all()
    assert world["db"].get(models.ShedVisit, v).schedule_variant == "IA"
    assert _counts(world["db"], v) == (3, 1)


def test_bldcms_unavailable_rolls_back_everything(raw_client, world):
    v = _shed_in(raw_client, world["h"]["shift_sup"]).json()["id"]
    world["bl"].unavailable = True
    r = _assign(raw_client, world["h"]["ppio_sup"], v)
    assert r.status_code >= 500 or r.status_code == 503, r.text
    world["db"].expire_all()
    visit = world["db"].get(models.ShedVisit, v)
    assert visit.schedule_family is None and _counts(world["db"], v) == (0, 0)
    assert world["db"].query(models.ShedVisitEvent).filter_by(shed_visit_id=v, event_type="SCHEDULE_CHANGED").count() == 0
    world["bl"].unavailable = False
    assert _assign(raw_client, world["h"]["ppio_sup"], v).status_code == 200  # recoverable


def test_unconfigured_schedule_is_refused_and_leaves_the_visit_unplanned(raw_client, world):
    v = _shed_in(raw_client, world["h"]["shift_sup"]).json()["id"]
    r = _assign(raw_client, world["h"]["ppio_sup"], v, variant="IC0")  # nothing configured for IC0
    assert r.status_code == 409 and r.json()["detail"]["code"] == "NO_APPLICABILITY_CONFIGURED"
    world["db"].expire_all()
    assert world["db"].get(models.ShedVisit, v).schedule_family is None and _counts(world["db"], v) == (0, 0)


def test_invalid_pair_is_refused(raw_client, world):
    v = _shed_in(raw_client, world["h"]["shift_sup"]).json()["id"]
    r = _assign(raw_client, world["h"]["ppio_sup"], v, family="MINOR", variant="TOH")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "INVALID_SCHEDULE"


def test_planning_list_puts_unplanned_first_and_marks_legacy_visits(raw_client, world):
    first = _shed_in(raw_client, world["h"]["shift_sup"], loco=LOCO).json()["id"]
    second = _shed_in(raw_client, world["h"]["shift_sup"], loco=LOCO2).json()["id"]
    assert _assign(raw_client, world["h"]["ppio_sup"], second).status_code == 200
    rows = raw_client.get("/api/planning/visits", headers=world["h"]["ppio_tech"]).json()
    assert [r["id"] for r in rows][:1] == [first] and rows[0]["can_assign"] is True
    assert rows[0]["message"] == "Awaiting schedule assignment by PPIO."
    unplanned = raw_client.get("/api/planning/visits?state=unplanned", headers=world["h"]["ppio_tech"]).json()
    assert [r["id"] for r in unplanned] == [first]
    # A visit shed in before Phase 1 (schedule set at Shed In, no assignment event):
    world["db"].expire_all()
    legacy = world["db"].get(models.ShedVisit, first)
    legacy.schedule_family, legacy.schedule_variant = "MINOR", "IA"
    world["db"].commit()
    row = raw_client.get(f"/api/planning/visits/{first}", headers=world["h"]["admin"]).json()
    assert row["planned_via"] == "SHED_IN_LEGACY" and row["can_assign"] is False


@pytest.mark.parametrize("who,code", [("shift_sup", 200), ("m2_sup", 403), ("shift_tech", 403)])
def test_planning_reads(raw_client, world, who, code):
    assert raw_client.get("/api/planning/visits", headers=world["h"][who]).status_code == code


# ------------------------------------------- 096 pre-planning Test Before / Test After bookings --

def test_pre_planning_tb_ta_bookings_are_linked_to_the_stages_planning_creates(raw_client, world):
    """Production 04-08 Dec 2026: SHIFT raised TB bookings before PPIO planned the visit; they are now
    accepted unlinked (stage_id NULL) and linked here, so the Test Before list shows them."""
    db = world["db"]
    v = _shed_in(raw_client, world["h"]["shift_sup"]).json()["id"]
    now = _now()
    tb = models.Booking(shed_visit_id=v, stage_id=None, booking_source="TEST_BEFORE", description="Brake block",
                        status="OPEN", created_at=now, updated_at=now)
    lb = models.Booking(shed_visit_id=v, stage_id=None, booking_source="LOG_BOOK", description="Log book entry",
                        status="OPEN", created_at=now, updated_at=now)
    db.add_all([tb, lb]); db.commit()
    assert _assign(raw_client, world["h"]["ppio_sup"], v).status_code == 200
    db.expire_all()
    tb_stage = db.query(models.ShedVisitStage).filter_by(shed_visit_id=v, stage_type="TEST_BEFORE").one()
    assert db.get(models.Booking, tb.id).stage_id == tb_stage.id
    assert db.get(models.Booking, lb.id).stage_id is None                 # Log Book never linked to a stage
    assert db.get(models.Booking, tb.id).shed_visit_id == v               # never reassigned
    ev = db.query(models.ShedVisitEvent).filter_by(shed_visit_id=v, event_type="SCHEDULE_CHANGED").one()
    assert ev.event_data["pre_planning_bookings_linked"] == [tb.id]


def test_major_planning_links_nothing(raw_client, world):
    db = world["db"]
    v = _shed_in(raw_client, world["h"]["shift_sup"]).json()["id"]
    now = _now()
    tb = models.Booking(shed_visit_id=v, stage_id=None, booking_source="TEST_BEFORE", description="Brake block",
                        status="OPEN", created_at=now, updated_at=now)
    db.add(tb); db.commit()
    assert _assign(raw_client, world["h"]["ppio_tech"], v, family="MAJOR", variant="TOH").status_code == 200
    db.expire_all()
    assert db.get(models.Booking, tb.id).stage_id is None and db.get(models.Booking, tb.id).shed_visit_id == v
