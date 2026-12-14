"""PPIO Phase 2B - schedule revision engine (SQLite; the PostgreSQL / cross-service races are proven in
tests/test_ppio_phase2b_pg.py and the isolated-services drive)."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import insert, select

from app.db import models
from app.db import shared_tables as bl
from tests.test_ppio_planning_phase1 import M1, SHIFT, _assign, _shed_in, world  # noqa: F401


@pytest.fixture(autouse=True)
def _enabled(monkeypatch):
    monkeypatch.setenv("PPIO_SCHEDULE_REVISION_ENABLED", "1")


@pytest.fixture()
def rv(raw_client, world):
    bl.bl_metadata.create_all(bind=world["db"].get_bind())
    return world


def _now():
    return datetime.now(timezone.utc)


def _planned(c, w, variant="IA", family="MINOR"):
    v = _shed_in(c, w["h"]["shift_sup"], arrival=_now() - timedelta(hours=5)).json()["id"]
    r = _assign(c, w["h"]["ppio_sup"], v, variant=variant, family=family, effective=_now() - timedelta(hours=4))
    assert r.status_code == 200, r.text
    w["db"].expire_all()
    return v


def _body(variant, family="MINOR", rev=1, reason="planning correction", eff=None):
    if eff is not None and eff.tzinfo is None:
        eff = eff.replace(tzinfo=timezone.utc)      # SQLite returns naive UTC
    return {"schedule_family": family, "schedule_variant": variant, "reason": reason, "expected_revision": rev,
            "effective_from": (eff or _now() - timedelta(hours=3)).replace(second=0, microsecond=0).isoformat()}


def _preview(c, w, v, body, who="ppio_tech"):
    return c.post(f"/api/planning/visits/{v}/schedule/preview", json=body, headers=w["h"][who])


def _revise(c, w, v, body, who="ppio_tech"):
    p = _preview(c, w, v, body, who)
    assert p.status_code == 200, p.text
    r = c.post(f"/api/planning/visits/{v}/schedule/revise", json={**body, "preview_token": p.json()["token"]},
               headers=w["h"][who])
    return p.json(), r


def _header(w, v, stage, template, status="APPROVED", variant="IA", family="MINOR", section=SHIFT, meq=None):
    db = w["db"]
    hid = db.execute(insert(bl.checksheet_header).values(
        shed_visit_id=v, locomotive_id=1, section_id=section, template_id=template, technician_mobile="9",
        work_type=variant, schedule_family=family, schedule_variant=variant, workflow_stage_type=stage,
        minor_inspection_equipment_id=meq, status=status, submitted_at=_now() - timedelta(hours=2),
        created_at=_now() - timedelta(hours=2))).inserted_primary_key[0]
    db.commit()
    return hid


def _superseded(w, hid):
    w["db"].expire_all()
    return w["db"].execute(select(bl.checksheet_header.c.superseded_at).where(bl.checksheet_header.c.id == hid)).scalar()


def _pkgs(w, v):
    w["db"].expire_all()
    return [(p.version, p.superseded_at is None) for p in
            w["db"].query(models.ShedVisitChecksheetPackage).filter_by(shed_visit_id=v).order_by(models.ShedVisitChecksheetPackage.version)]


# ------------------------------------------------------------------------- access & kinds ----

def test_disabled_by_default(raw_client, rv, monkeypatch):
    v = _planned(raw_client, rv)
    monkeypatch.delenv("PPIO_SCHEDULE_REVISION_ENABLED")
    assert _preview(raw_client, rv, v, _body("IB")).status_code == 404


@pytest.mark.parametrize("who", ["admin", "shift_sup", "m2_sup", "shift_tech"])
def test_only_ppio_may_revise(raw_client, rv, who):
    v = _planned(raw_client, rv)
    assert _preview(raw_client, rv, v, _body("IB"), who=who).status_code == 403


def test_no_op_records_nothing(raw_client, rv):
    v = _planned(raw_client, rv)
    eff = rv["db"].get(models.ShedVisit, v).schedule_effective_from
    p, r = _revise(raw_client, rv, v, _body("IA", eff=eff))
    assert p["kind"] == "NO_OP" and r.status_code == 200 and r.json()["applied"] is False
    assert rv["db"].query(models.ShedVisitScheduleRevision).filter_by(shed_visit_id=v).count() == 1
    assert _pkgs(rv, v) == [(1, True)]


def test_effective_start_only_correction_is_audited_without_touching_scope(raw_client, rv):
    v = _planned(raw_client, rv)
    stages_before = [(s.id, s.status) for s in rv["db"].query(models.ShedVisitStage).filter_by(shed_visit_id=v)]
    p, r = _revise(raw_client, rv, v, _body("IA", eff=_now() - timedelta(hours=4, minutes=30)))
    assert p["kind"] == "EFFECTIVE_START_CORRECTION" and r.status_code == 200, r.text
    rv["db"].expire_all()
    visit = rv["db"].get(models.ShedVisit, v)
    assert visit.schedule_revision == 2 and _pkgs(rv, v) == [(1, True)]
    rev = rv["db"].query(models.ShedVisitScheduleRevision).filter_by(shed_visit_id=v, revision=2).one()
    assert rev.source == "REVISION" and rev.reason == "planning correction" and rev.to_package_version == 1
    assert [(s.id, s.status) for s in rv["db"].query(models.ShedVisitStage).filter_by(shed_visit_id=v)] == stages_before


# ---------------------------------------------------------------------------- transitions ----

def test_minor_to_minor_carries_compatible_evidence_and_requires_fresh_test_after(raw_client, rv):
    v = _planned(raw_client, rv, "IA")
    tb = _header(rv, v, "TEST_BEFORE", 171)
    si = _header(rv, v, "SCHEDULE_INSPECTION", 172, section=M1)
    ta = _header(rv, v, "TEST_AFTER", 173, status="SUBMITTED")
    p, r = _revise(raw_client, rv, v, _body("IB"))
    assert r.status_code == 200, r.text
    cls = {(x["stage"], x["classification"]) for x in p["requirements"]}
    assert cls == {("TEST_BEFORE", "COMMON_COMPATIBLE"), ("SCHEDULE_INSPECTION", "COMMON_COMPATIBLE"),
                   ("TEST_AFTER", "INCOMPATIBLE")}
    assert _superseded(rv, tb) is None and _superseded(rv, si) is None and _superseded(rv, ta) is not None
    assert _pkgs(rv, v) == [(1, False), (2, True)]
    db = rv["db"]
    new = db.query(models.ShedVisitChecksheetPackage).filter_by(shed_visit_id=v, version=2).one()
    by_stage = {r.workflow_stage_type: r for r in new.requirements}
    assert by_stage["TEST_BEFORE"].carried_from_requirement_id is not None
    assert by_stage["TEST_AFTER"].carried_from_requirement_id is None and by_stage["TEST_AFTER"].evidence_not_before
    stages = db.query(models.ShedVisitStage).filter_by(shed_visit_id=v).all()
    assert sorted((s.scope_version, s.retired_at is None) for s in stages) == [(1, False)] * 3 + [(2, True)] * 3
    assert db.get(models.ShedVisit, v).schedule_variant == "IB"


def test_minor_inspection_with_expanded_checkpoint_scope_is_incompatible(raw_client, rv):
    v = _planned(raw_client, rv, "IA")
    si = _header(rv, v, "SCHEDULE_INSPECTION", 172, section=M1)
    rv["bl"].checkpoint_fields = {172: {"IA": {1, 2}, "IB": {1, 2, 3}}}   # IB needs a checkpoint IA did not cover
    p, r = _revise(raw_client, rv, v, _body("IB"))
    assert r.status_code == 200
    assert next(x for x in p["requirements"] if x["stage"] == "SCHEDULE_INSPECTION")["classification"] == "INCOMPATIBLE"
    assert _superseded(rv, si) is not None


def test_minor_to_major_retires_minor_scope_and_preserves_it_as_history(raw_client, rv):
    v = _planned(raw_client, rv, "IA")
    tb = _header(rv, v, "TEST_BEFORE", 171)
    p, r = _revise(raw_client, rv, v, _body("TOH", "MAJOR"))
    assert r.status_code == 200, r.text
    assert {x["classification"] for x in p["requirements"]} == {"RETIRED", "NEW"}
    assert _superseded(rv, tb) is not None
    db = rv["db"]
    assert db.query(models.ShedVisitStage).filter(models.ShedVisitStage.shed_visit_id == v,
                                                  models.ShedVisitStage.retired_at.is_(None)).count() == 0
    old = raw_client.get(f"/api/planning/visits/{v}/packages/1", headers=rv["h"]["ppio_sup"]).json()
    assert old["active"] is False and len(old["requirements"]) == 3                 # historical package readable


def test_major_to_major_and_major_to_minor(raw_client, rv):
    v = _planned(raw_client, rv, "TOH", "MAJOR")
    p, r = _revise(raw_client, rv, v, _body("IOH", "MAJOR"))
    assert r.status_code == 200 and {x["classification"] for x in p["requirements"]} == {"COMMON_COMPATIBLE"}
    p, r = _revise(raw_client, rv, v, _body("IC", "MINOR", rev=2))
    assert r.status_code == 200 and {x["classification"] for x in p["requirements"]} == {"RETIRED", "NEW"}
    assert rv["db"].query(models.ShedVisitStage).filter(models.ShedVisitStage.shed_visit_id == v,
                                                        models.ShedVisitStage.retired_at.is_(None)).count() == 3


def test_multiple_successive_revisions(raw_client, rv):
    v = _planned(raw_client, rv, "IA")
    for rev, variant in ((1, "IB"), (2, "IC"), (3, "IA")):
        assert _revise(raw_client, rv, v, _body(variant, rev=rev))[1].status_code == 200
    assert _pkgs(rv, v) == [(1, False), (2, False), (3, False), (4, True)]
    revs = raw_client.get(f"/api/planning/visits/{v}/revisions", headers=rv["h"]["shift_sup"]).json()
    assert [x["revision"] for x in revs] == [1, 2, 3, 4]


# ----------------------------------------------------------------------- staleness & safety ----

def test_stale_preview_and_stale_revision_are_refused(raw_client, rv):
    v = _planned(raw_client, rv, "IA")
    body = _body("IB")
    token = _preview(raw_client, rv, v, body).json()["token"]
    _header(rv, v, "TEST_BEFORE", 171)                                  # evidence changed after preview
    r = raw_client.post(f"/api/planning/visits/{v}/schedule/revise", json={**body, "preview_token": token},
                        headers=rv["h"]["ppio_tech"])
    assert r.status_code == 409 and r.json()["detail"]["code"] == "PREVIEW_STALE"
    assert _revise(raw_client, rv, v, body)[1].status_code == 200
    r = _preview(raw_client, rv, v, _body("IC", rev=1))                 # still claims revision 1
    assert r.status_code == 409 and r.json()["detail"]["code"] == "STALE_REVISION"


def test_ready_visit_returns_to_in_shed_and_unresolved_bookings_stay(raw_client, rv):
    v = _planned(raw_client, rv, "IA")
    db = rv["db"]
    visit = db.get(models.ShedVisit, v)
    t = _now() - timedelta(hours=1)
    visit.schedule_started_at, visit.inspection_completed_at = t - timedelta(minutes=30), t - timedelta(minutes=10)
    visit.ready_at, visit.ready_source, visit.status = t, "DASHBOARD", "READY"
    db.add(models.Booking(shed_visit_id=v, booking_source="MANUAL", description="open defect", status="OPEN",
                          created_by=rv["users"]["shift_sup"].id, created_at=t, updated_at=t))
    db.commit()
    p, r = _revise(raw_client, rv, v, _body("IB"))
    assert r.status_code == 200 and "READY -> IN_SHED" in p["visit_effects"]["status"]
    db.expire_all()
    visit = db.get(models.ShedVisit, v)
    assert (visit.status, visit.ready_at, visit.inspection_completed_at) == ("IN_SHED", None, None)
    assert db.query(models.Booking).filter_by(shed_visit_id=v, status="OPEN").count() == 1


def test_failure_mid_transaction_leaves_nothing_changed(raw_client, rv, monkeypatch):
    from app.services import schedule_revision_service as svc

    v = _planned(raw_client, rv, "IA")
    ta = _header(rv, v, "TEST_AFTER", 173, status="SUBMITTED")
    body = _body("IB")
    token = _preview(raw_client, rv, v, body).json()["token"]
    real = svc.update

    def boom(*a, **k):                  # fail at the BL evidence-marker step, after package/stage writes
        raise RuntimeError("injected failure")
    monkeypatch.setattr(svc, "update", boom)
    with pytest.raises(RuntimeError):
        raw_client.post(f"/api/planning/visits/{v}/schedule/revise", json={**body, "preview_token": token},
                        headers=rv["h"]["ppio_tech"])
    monkeypatch.setattr(svc, "update", real)
    db = rv["db"]
    db.expire_all()
    assert db.get(models.ShedVisit, v).schedule_revision == 1 and _pkgs(rv, v) == [(1, True)]
    assert db.query(models.ShedVisitStage).filter(models.ShedVisitStage.shed_visit_id == v,
                                                  models.ShedVisitStage.retired_at.isnot(None)).count() == 0
    assert db.query(models.ShedVisitScheduleRevision).filter_by(shed_visit_id=v).count() == 1 and _superseded(rv, ta) is None


def test_revised_visit_is_gated_by_its_current_scope(raw_client, rv):
    """Phase 2C: the temporary REVISION_REVERIFICATION_PENDING block is gone - a revised visit is refused by
    the REAL gates of its current scope (fresh Test After pending, current stages), never waved through."""
    v = _planned(raw_client, rv, "IA")
    assert _revise(raw_client, rv, v, _body("IB"))[1].status_code == 200
    db = rv["db"]
    visit = db.get(models.ShedVisit, v)
    visit.schedule_started_at = visit.inspection_completed_at = _now() - timedelta(minutes=20)
    db.commit()
    h = rv["h"]["shift_sup"]
    r = raw_client.post(f"/api/shed-visits/{v}/mark-ready", json={"ready_at": _now().isoformat()}, headers=h)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "TEST_AFTER_NOT_SATISFIED"
    r = raw_client.get(f"/api/shed-visits/{v}/shed-out-eligibility", headers=h)
    assert r.status_code == 200 and r.json()["eligible"] is False
    old_req = db.query(models.ShedVisitChecksheetRequirement).join(models.ShedVisitChecksheetPackage).filter(
        models.ShedVisitChecksheetPackage.shed_visit_id == v, models.ShedVisitChecksheetPackage.version == 1).first()
    from app.services.pending_requirement_service import set_requirement_under_amc
    with pytest.raises(Exception) as refused:
        set_requirement_under_amc(db, old_req.id, under_amc=True, actor_id=rv["users"]["admin"].id)
    assert "REQUIREMENT_SUPERSEDED" in str(refused.value.detail)


def test_major_to_minor_revision_links_pre_planning_tb_bookings_and_leaves_staged_ones(raw_client, rv):
    """A TEST_BEFORE booking accepted before planning (stage_id NULL) that stayed unlinked under a MAJOR plan
    joins the new TEST_BEFORE stage when PPIO revises the visit to MINOR. MAJOR planning links nothing."""
    v = _planned(raw_client, rv, "TOH", "MAJOR")
    db, t = rv["db"], _now() - timedelta(hours=1)
    early = models.Booking(shed_visit_id=v, booking_source="TEST_BEFORE", description="pre-planning defect", status="OPEN",
                           created_by=rv["users"]["shift_sup"].id, created_at=t, updated_at=t)
    db.add(early)
    db.commit()
    bid = early.id
    p, r = _revise(raw_client, rv, v, _body("IC", "MINOR"))
    assert r.status_code == 200, r.text
    db.expire_all()
    tb = db.query(models.ShedVisitStage).filter_by(shed_visit_id=v, stage_type="TEST_BEFORE", retired_at=None).one()
    assert db.get(models.Booking, bid).stage_id == tb.id
    ev = db.query(models.ShedVisitEvent).filter_by(shed_visit_id=v, event_type="SCHEDULE_CHANGED").order_by(
        models.ShedVisitEvent.id.desc()).first()
    assert ev.event_data["pre_planning_bookings_linked"] == [bid]
