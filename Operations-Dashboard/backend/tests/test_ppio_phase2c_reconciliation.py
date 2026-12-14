"""PPIO Phase 2C - maintenance reconciliation after a schedule revision (SQLite).

Explicit lineage at every gate, fresh Test After, B3 bound to the active scope, Test Before transitions
(no automatic waiver), sign-off carry-forward by pins, legacy closure lineage. The cross-service and
PostgreSQL proof is the isolated-services drive (phase2c/tests/p2c_scenarios.py)."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import insert, select

from app.db import models
from app.db import shared_tables as bl
from app.services import maintenance_state_service, scope_lineage
from app.services.checksheet_requirement_completion_service import evaluate_requirement_completion
from app.services.workflow_common import test_before_legacy_waived as tb_waived
from tests.test_ppio_phase2b_revision import _body, _header, _now, _planned, _revise, _superseded, rv  # noqa: F401
from tests.test_ppio_planning_phase1 import M1, SHIFT, world  # noqa: F401


@pytest.fixture(autouse=True)
def _enabled(monkeypatch):
    monkeypatch.setenv("PPIO_SCHEDULE_REVISION_ENABLED", "1")


@pytest.fixture(autouse=True)
def _fresh_bl_tables(rv):
    """The BL-DCMS shared tables outlive one test in this harness; every test starts from none."""
    db = rv["db"]
    for t in (bl.minor_inspection_section_signoff_checksheet, bl.minor_inspection_section_signoff, bl.checksheet_header):
        db.execute(t.delete())
    db.commit()
    yield


def _iso(v):
    return None if v is None else (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).isoformat()


def _mirror(w, v):
    """BL-DCMS's visit feed for the mock client, built from the real checksheet_header rows."""
    h = bl.checksheet_header
    w["db"].expire_all()
    rows = w["db"].execute(select(h).where(h.c.shed_visit_id == v).order_by(h.c.id)).mappings().all()
    w["bl"].visits[v] = [{
        "checksheet_id": r["id"], "template_id": r["template_id"], "workflow_stage_type": r["workflow_stage_type"],
        "section_id": r["section_id"], "equipment_id": r["equipment_id"], "maintenance_type": r["maintenance_type"],
        "minor_inspection_equipment_id": r["minor_inspection_equipment_id"], "status": r["status"],
        "schedule_family": r["schedule_family"], "schedule_variant": r["schedule_variant"],
        "submitted_at": _iso(r["submitted_at"]), "superseded_at": _iso(r["superseded_at"]),
    } for r in rows]


def _submitted(w, v, stage, template, variant, when, section=SHIFT, status="SUBMITTED"):
    db = w["db"]
    hid = db.execute(insert(bl.checksheet_header).values(
        shed_visit_id=v, locomotive_id=1, section_id=section, template_id=template, technician_mobile="9",
        work_type=variant, schedule_family="MINOR", schedule_variant=variant, workflow_stage_type=stage,
        status=status, submitted_at=when, created_at=when)).inserted_primary_key[0]
    db.commit()
    return hid


def _completion(w, v):
    _mirror(w, v)
    w["db"].expire_all()
    return evaluate_requirement_completion(w["db"], w["bl"], w["db"].get(models.ShedVisit, v))


def _pending_stages(c):
    return sorted(b.workflow_stage_type for b in c.blockers if b.kind == "REQUIREMENT_PENDING")


# ------------------------------------------------------------------------ explicit lineage ----

def test_carried_forms_count_once_and_fresh_test_after_is_required(raw_client, rv):
    v = _planned(raw_client, rv, "IA")
    _header(rv, v, "TEST_BEFORE", 171)
    _header(rv, v, "SCHEDULE_INSPECTION", 172, section=M1)
    old_ta = _header(rv, v, "TEST_AFTER", 173, status="APPROVED")
    assert _revise(raw_client, rv, v, _body("IB"))[1].status_code == 200
    assert _superseded(rv, old_ta) is not None
    c = _completion(rv, v)
    assert c.satisfied == 2 and _pending_stages(c) == ["TEST_AFTER"]          # old TA never borrowed

    floor = rv["db"].query(models.ShedVisitChecksheetRequirement).filter(
        models.ShedVisitChecksheetRequirement.evidence_not_before.isnot(None)).one().evidence_not_before
    _submitted(rv, v, "TEST_AFTER", 173, "IB", floor - timedelta(minutes=1))   # before the revision floor
    _submitted(rv, v, "TEST_AFTER", 173, "IC", _now())                         # outside the lineage
    assert _pending_stages(_completion(rv, v)) == ["TEST_AFTER"]
    _submitted(rv, v, "TEST_AFTER", 173, "IB", _now())                         # fresh, current scope
    c = _completion(rv, v)
    assert c.satisfied == 3 and not c.blockers


def test_frozen_package_carries_lineage_only_for_a_revised_scope(raw_client, rv):
    from app.services.checksheet_work_package_service import get_frozen_work_package

    v = _planned(raw_client, rv, "IA")
    before = get_frozen_work_package(rv["db"], v)
    assert before["scope_revised"] is False and all("evidence_schedules" not in r for r in before["requirements"])
    assert _revise(raw_client, rv, v, _body("IB"))[1].status_code == 200
    rv["db"].expire_all()
    after = get_frozen_work_package(rv["db"], v)
    by_stage = {r["workflow_stage_type"]: r for r in after["requirements"]}
    assert after["package_version"] == 2 and after["scope_revised"] and after["schedule_variant"] == "IB"
    # Migration 096: a Test Before carried from the initial scope also accepts evidence recorded before planning.
    assert sorted(by_stage["TEST_BEFORE"]["evidence_schedules"], key=str) == sorted([["MINOR", "IA"], ["MINOR", "IB"], [None, None]], key=str)
    assert by_stage["TEST_AFTER"]["evidence_schedules"] == [["MINOR", "IB"]] and by_stage["TEST_AFTER"]["evidence_not_before"]


# ------------------------------------------------------------- metadata-only correction ----

def test_effective_start_only_correction_preserves_evidence_stages_ready_and_b3(raw_client, rv):
    v = _planned(raw_client, rv, "IA")
    db = rv["db"]
    _header(rv, v, "TEST_AFTER", 173, status="SUBMITTED")
    visit = db.get(models.ShedVisit, v)
    t = _now() - timedelta(minutes=30)
    visit.schedule_started_at, visit.inspection_completed_at = t - timedelta(minutes=30), t - timedelta(minutes=5)
    visit.ready_at, visit.ready_source, visit.status = t, "DASHBOARD", "READY"
    db.commit()
    _mirror(rv, v)
    digest = maintenance_state_service.compute(db, v, rv["bl"].visits[v]).digest
    stages = sorted((s.id, s.status, s.retired_at) for s in db.query(models.ShedVisitStage).filter_by(shed_visit_id=v))
    p, r = _revise(raw_client, rv, v, _body("IA", rev=1, eff=_now() - timedelta(hours=4, minutes=40)))
    assert p["kind"] == "EFFECTIVE_START_CORRECTION" and r.status_code == 200, r.text
    db.expire_all()
    visit = db.get(models.ShedVisit, v)
    assert visit.schedule_revision == 2 and visit.status == "READY" and visit.ready_at is not None
    assert sorted((s.id, s.status, s.retired_at) for s in db.query(models.ShedVisitStage).filter_by(shed_visit_id=v)) == stages
    assert db.execute(select(bl.checksheet_header.c.superseded_at).where(bl.checksheet_header.c.shed_visit_id == v)).scalar() is None
    _mirror(rv, v)
    assert maintenance_state_service.compute(db, v, rv["bl"].visits[v]).digest == digest


def test_b3_digest_is_bound_to_the_revised_scope(raw_client, rv, monkeypatch):
    v = _planned(raw_client, rv, "IA")
    assert _revise(raw_client, rv, v, _body("IB"))[1].status_code == 200
    _mirror(rv, v)
    revised = maintenance_state_service.compute(rv["db"], v, rv["bl"].visits[v]).digest
    from app.services import visit_scope_lock
    monkeypatch.setattr(visit_scope_lock, "active_package_version", lambda db, visit_id: 1)
    assert maintenance_state_service.compute(rv["db"], v, rv["bl"].visits[v]).digest != revised


# ---------------------------------------------------------------- Test Before transitions ----

def test_minor_to_minor_carries_test_before_and_its_legacy_waiver(raw_client, rv):
    v = _planned(raw_client, rv, "IA")
    db = rv["db"]
    db.get(models.ShedVisit, v).schedule_started_at = _now() - timedelta(hours=1)   # started without Test Before
    db.commit()
    tb = lambda: db.query(models.ShedVisitStage).filter_by(shed_visit_id=v, stage_type="TEST_BEFORE",  # noqa: E731
                                                           retired_at=None).one()
    assert tb_waived(db.get(models.ShedVisit, v), tb())
    p, r = _revise(raw_client, rv, v, _body("IB"))
    assert r.status_code == 200 and p["blockers"] == []
    db.expire_all()
    assert tb().scope_version == 2 and tb_waived(db.get(models.ShedVisit, v), tb())


def test_major_to_minor_after_maintenance_began_fails_closed_with_policy_conflict(raw_client, rv):
    from app.services.test_before_service import skip_test_before

    v = _planned(raw_client, rv, "TOH", "MAJOR")
    db = rv["db"]
    db.get(models.ShedVisit, v).schedule_started_at = _now() - timedelta(hours=1)    # Major maintenance began
    db.commit()
    p, r = _revise(raw_client, rv, v, _body("IC", "MINOR"))
    assert r.status_code == 200
    assert [b["code"] for b in p["blockers"]] == ["TEST_BEFORE_POLICY_CONFLICT"]
    db.expire_all()
    visit = db.get(models.ShedVisit, v)
    tb = db.query(models.ShedVisitStage).filter_by(shed_visit_id=v, stage_type="TEST_BEFORE", retired_at=None).one()
    assert tb.status == "PENDING" and not tb_waived(visit, tb)      # no automatic waiver
    with pytest.raises(HTTPException) as refused:                                  # existing skip policy unchanged
        skip_test_before(db, v, rv["users"]["shift_sup"], reason="Major work already started on this loco")
    assert refused.value.detail["code"] == "SCHEDULE_ALREADY_STARTED"
    assert "TEST_BEFORE" in _pending_stages(_completion(rv, v))


def test_major_to_minor_before_maintenance_uses_the_existing_shift_skip(raw_client, rv):
    from app.services.test_before_service import skip_test_before

    v = _planned(raw_client, rv, "TOH", "MAJOR")
    p, r = _revise(raw_client, rv, v, _body("IC", "MINOR"))
    assert r.status_code == 200 and p["blockers"] == []
    with pytest.raises(HTTPException):
        skip_test_before(rv["db"], v, rv["users"]["shift_sup"], reason="  ")      # reason still mandatory
    out = skip_test_before(rv["db"], v, rv["users"]["shift_sup"], reason="Loco received after Major; TB not possible")
    assert out.status == "SKIPPED"
    assert rv["db"].query(models.ShedVisitEvent).filter_by(shed_visit_id=v, event_type="TEST_BEFORE_SKIPPED").count() == 1


# ----------------------------------------------------------------- sign-off carry-forward ----

def _signoff(w, v, section, pinned):
    db = w["db"]
    s, p = bl.minor_inspection_section_signoff, bl.minor_inspection_section_signoff_checksheet
    sid = (db.execute(select(s.c.id).order_by(s.c.id.desc())).scalar() or 0) + 1
    db.execute(insert(s).values(
        id=sid, shed_visit_id=v, section_id=section, schedule_variant="IA", technology="3_PHASE", locomotive_id=1,
        locomotive_number_snapshot="41771", section_name_snapshot="M1-HR", status="SIGNED",
        signed_at=_now() - timedelta(minutes=50), signed_pdf_path="/x.pdf", signature_hash="h",
        document_hash="h"))
    for order, cid in enumerate(pinned, 1):
        db.execute(insert(p).values(signoff_id=sid, checksheet_header_id=cid, display_order=order))
    db.commit()
    return sid


def _signoff_superseded(w, sid):
    w["db"].expire_all()
    s = bl.minor_inspection_section_signoff
    return w["db"].execute(select(s.c.superseded_at).where(s.c.id == sid)).scalar()


def test_unchanged_section_signoff_is_carried_forward_and_affected_one_is_superseded(raw_client, rv):
    v = _planned(raw_client, rv, "IA")
    si = _header(rv, v, "SCHEDULE_INSPECTION", 172, section=M1)
    sid = _signoff(rv, v, M1, [si])
    p, r = _revise(raw_client, rv, v, _body("IB"))
    assert r.status_code == 200
    assert [s["action"] for s in p["signoffs"]] == ["CARRY_FORWARD"] and _signoff_superseded(rv, sid) is None



def test_signoff_whose_pinned_form_is_superseded_must_be_re_signed(raw_client, rv):
    v = _planned(raw_client, rv, "IA")
    si = _header(rv, v, "SCHEDULE_INSPECTION", 172, section=M1)
    sid = _signoff(rv, v, M1, [si])
    rv["bl"].checkpoint_fields = {172: {"IA": {1}, "IB": {1, 2}}}               # the pinned form is incompatible
    p, r = _revise(raw_client, rv, v, _body("IB"))
    assert r.status_code == 200
    assert [s["action"] for s in p["signoffs"]] == ["SUPERSEDE_RESIGN_REQUIRED"] and _signoff_superseded(rv, sid)
    assert _superseded(rv, si) is not None


# -------------------------------------------------------------------- legacy closure lineage ----

def test_legacy_closure_covers_only_unchanged_lineage_and_never_a_new_closure(raw_client, rv):
    from app.services import legacy_inspection_closure_service as closure

    v = _planned(raw_client, rv, "IA")
    db = rv["db"]
    si_req = db.query(models.ShedVisitChecksheetRequirement).filter_by(workflow_stage_type="SCHEDULE_INSPECTION").join(
        models.ShedVisitChecksheetPackage).filter(models.ShedVisitChecksheetPackage.shed_visit_id == v).one()
    db.add(models.ShedVisitEvent(shed_visit_id=v, event_type="MANUAL_CORRECTION", event_time=_now(), source="DASHBOARD",
                                 event_data={"action": closure.ACTION, "accepted_requirement_ids": [si_req.id]},
                                 created_by=rv["users"]["admin"].id, created_at=_now()))
    db.commit()
    assert _completion(rv, v).legacy_closed == 1
    assert _revise(raw_client, rv, v, _body("IB"))[1].status_code == 200             # variant changed: not covered
    c = _completion(rv, v)
    assert c.legacy_closed == 0 and "SCHEDULE_INSPECTION" in _pending_stages(c)
    assert _revise(raw_client, rv, v, _body("IA", rev=2))[1].status_code == 200      # back to the authorised scope
    c = _completion(rv, v)
    assert c.legacy_closed == 1 and "SCHEDULE_INSPECTION" not in _pending_stages(c)
    assert "TEST_AFTER" in _pending_stages(c)                                         # new requirements stay outstanding
    with pytest.raises(HTTPException) as refused:
        closure.close(db, rv["bl"], v, actor=rv["users"]["admin"], preview_token="x", confirmation=f"CLOSE VISIT {v}",
                      **{k: "x" * 25 for k in ("engineering_approval_reference", "authority_name", "authority_designation",
                                                "evidence_reference", "reason")})
    assert refused.value.detail["code"] == "LEGACY_CLOSURE_NOT_FOR_REVISED_SCOPE"


def test_lineage_is_inert_for_an_unrevised_scope(raw_client, rv):
    v = _planned(raw_client, rv, "IA")
    lin = scope_lineage.for_visit(rv["db"], rv["db"].get(models.ShedVisit, v))
    assert lin.revised is False and lin.accepts(object(), {"schedule_variant": "ANY"})
