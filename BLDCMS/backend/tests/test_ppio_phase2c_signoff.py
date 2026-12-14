"""PPIO Phase 2C - section sign-off reconciliation against the ACTIVE maintenance scope (SQLite).

Reuses the section sign-off suite's world (two sections, three equipment, the real signing transaction
with only emBridge's CMS faked). The frozen package is stubbed at the Operations Dashboard client
boundary, as a REVISED scope (package_version 2, lineage fields) where a test needs one.
"""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app.models.minor_inspection_signoff import MinorInspectionSectionSignoff, MinorInspectionSectionSignoffChecksheet
from app.services import frozen_work_package
from app.services import minor_inspection_signoff_integration as signoff_integration
from app.services import minor_inspection_signoff_service as signoff_service
from app.services import operations_dashboard_client as client_module
from tests.test_minor_inspection_section_signoff import (  # noqa: F401
    VISIT_ID, _adopt, _approve_all, _checksheet, _freeze, _package_payload, _sign, db, world,
)


def _revised(world, keys=("hb", "sb", "fb"), schedules=(("MINOR", "IA"), ("MINOR", "IB")), floor=None, version=2):
    payload = _package_payload(world, keys=keys)
    payload.update({"package_version": version, "scope_revised": True, "schedule_variant": "IB",
                    "schedule_family": "MINOR"})
    for r in payload["requirements"]:
        r.update({"evidence_schedules": [list(s) for s in schedules], "carried_from_requirement_id": r["requirement_id"] + 100,
                  "evidence_not_before": floor.isoformat() if floor else None})
    return payload


def _use(monkeypatch, payload):
    monkeypatch.setattr(client_module, "fetch_frozen_work_package", lambda shed_visit_id: payload)


def _signed_scope1(world, monkeypatch):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    return _sign(world, monkeypatch)


def _snapshot(db, signoff_id):
    s = db.get(MinorInspectionSectionSignoff, signoff_id)
    db.refresh(s)
    pins = sorted((p.checksheet_header_id, p.scope_version) for p in db.query(MinorInspectionSectionSignoffChecksheet)
                  .filter(MinorInspectionSectionSignoffChecksheet.signoff_id == signoff_id))
    return (s.status, s.signed_by_employee_id, s.signed_at, s.signed_pdf_path, s.signature_hash, s.scope_version, pins)


# ---------------------------------------------------------------------------- lineage model ----

def test_frozen_requirement_accepts_only_its_lineage_and_floor():
    floor = datetime(2026, 11, 27, 6, 0, tzinfo=timezone.utc)
    req = frozen_work_package.FrozenRequirement(
        1, "TEST_AFTER", 9, None, True, True, None,
        evidence_schedules=frozenset({("MINOR", "IB")}), evidence_not_before=floor)
    ok = {"schedule_family": "MINOR", "schedule_variant": "IB", "submitted_at": floor + timedelta(minutes=1)}
    assert req.accepts(ok) and req.accepts(ok, for_satisfaction=True)
    assert not req.accepts({**ok, "schedule_variant": "IA"})                      # not in its lineage
    assert not req.accepts({**ok, "submitted_at": floor - timedelta(minutes=1)}, for_satisfaction=True)
    unrevised = frozen_work_package.FrozenRequirement(1, "TEST_AFTER", 9, None, True, True, None)
    assert unrevised.accepts({"schedule_family": "MINOR", "schedule_variant": "IA"}, for_satisfaction=True)


def test_unrevised_payload_parses_without_lineage(monkeypatch, world):
    _freeze(monkeypatch, world)
    package = frozen_work_package.fetch(VISIT_ID)
    assert package.scope_revised is False and all(r.evidence_schedules is None for r in package.requirements)
    # Operations Dashboard's response model serialises the lineage keys as null for an unrevised scope.
    payload = _package_payload(world)
    for r in payload["requirements"]:
        r.update({"evidence_schedules": None, "evidence_not_before": None, "carried_from_requirement_id": None})
    _use(monkeypatch, {**payload, "scope_revised": False, "package_version": 1})
    package = frozen_work_package.fetch(VISIT_ID)
    assert all(r.evidence_schedules is None and r.accepts({"schedule_family": "MINOR", "schedule_variant": "IC"})
               for r in package.requirements)


# ------------------------------------------------------------------- carried-forward sign-off ----

def test_unchanged_section_signoff_is_carried_forward(monkeypatch, world):
    signoff = _signed_scope1(world, monkeypatch)
    before = _snapshot(world["db"], signoff.id)
    _use(monkeypatch, _revised(world))
    state = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    assert state.reason == signoff_service.ALREADY_SIGNED and state.signed and state.signoff_carried_forward
    summary = signoff_integration.get_signoff_state(world["db"], VISIT_ID)
    assert next(s for s in summary.sections if s.section_id == world["m6"].id).signed
    assert _snapshot(world["db"], signoff.id) == before           # nothing about the old sign-off changed


def test_carried_signoff_that_no_longer_covers_the_scope_fails_closed(monkeypatch, world):
    db = world["db"]
    _freeze(monkeypatch, world, keys=("hb", "fb"))                 # scope 1: M6 owes HB only
    _adopt(db)
    _approve_all(world, ("hb",))
    signoff = _sign(world, monkeypatch)
    _approve_all(world, ("sb",))
    _use(monkeypatch, _revised(world))                              # scope 2 also requires SB in M6
    state = signoff_service.evaluate_section(db, VISIT_ID, world["m6"].id)
    assert state.reason == signoff_service.SIGNOFF_SCOPE_MISMATCH and not state.signed
    with pytest.raises(HTTPException) as refused:
        _sign(world, monkeypatch)
    assert refused.value.status_code == 400
    assert db.get(MinorInspectionSectionSignoff, signoff.id).superseded_at is None   # never silently replaced
    summary = signoff_integration.get_signoff_state(db, VISIT_ID)
    assert not next(s for s in summary.sections if s.section_id == world["m6"].id).signed and not summary.all_sections_signed


# ------------------------------------------------------------------------ re-sign at new scope ----

def test_affected_section_is_re_signed_at_the_new_scope_with_carried_evidence(monkeypatch, world):
    db = world["db"]
    old = _signed_scope1(world, monkeypatch)
    before = _snapshot(db, old.id)
    old_pins = {p for p, _ in before[-1]}
    db.get(MinorInspectionSectionSignoff, old.id).superseded_at = datetime.now(timezone.utc)   # what the revision writes
    db.commit()
    _use(monkeypatch, _revised(world))
    state = signoff_service.evaluate_section(db, VISIT_ID, world["m6"].id)
    assert state.reason == signoff_service.READY                    # IA forms count through lineage
    new = _sign(world, monkeypatch)
    assert (new.scope_version, new.schedule_variant) == (2, "IB")
    new_pins = {p.checksheet_header_id for p in db.query(MinorInspectionSectionSignoffChecksheet)
                .filter(MinorInspectionSectionSignoffChecksheet.signoff_id == new.id)}
    assert new_pins == old_pins                                     # carried evidence included, not duplicated
    after = _snapshot(db, old.id)
    assert after[:-1] == before[:-1] and after[-1] == before[-1]   # old sign-off, pins, actor, time unchanged


def test_a_form_outside_the_requirement_lineage_does_not_count(monkeypatch, world):
    db = world["db"]
    _freeze(monkeypatch, world)
    _adopt(db)
    _approve_all(world, ("hb", "sb"))
    _use(monkeypatch, _revised(world, schedules=(("MINOR", "IB"),)))   # lineage does NOT pass through IA
    state = signoff_service.evaluate_section(db, VISIT_ID, world["m6"].id)
    assert state.reason == signoff_service.MISSING_CHECKSHEETS


def test_evidence_before_the_revision_floor_never_satisfies(monkeypatch, world):
    db = world["db"]
    _freeze(monkeypatch, world)
    _adopt(db)
    _approve_all(world, ("hb", "sb"))
    _use(monkeypatch, _revised(world, floor=datetime.now(timezone.utc) + timedelta(minutes=5)))
    state = signoff_service.evaluate_section(db, VISIT_ID, world["m6"].id)
    assert state.reason == signoff_service.NOT_ALL_APPROVED
    assert {r.checksheet_status for r in state.requirements} == {"SUBMITTED_BEFORE_REVISION"}


# ============================================================ Phase 2D: scope token + review state ==

def test_stale_expected_scope_version_is_refused_under_the_lock(monkeypatch, world):
    from app.core import expected_scope
    from app.services import visit_scope_lock

    monkeypatch.setattr(visit_scope_lock, "active_package_version", lambda db, v: 2)
    monkeypatch.setattr(visit_scope_lock, "lock_for_scope_write", lambda db, v, expected_revision=None: 3)
    token = expected_scope._expected.set(1)
    try:
        with pytest.raises(HTTPException) as refused:
            visit_scope_lock.guard_visit_write(world["db"], VISIT_ID)
        assert refused.value.status_code == 409 and refused.value.detail["code"] == "SCOPE_CHANGED"
        assert refused.value.detail["message"].startswith("Schedule mismatch:")
    finally:
        expected_scope._expected.reset(token)
    token = expected_scope._expected.set(2)
    try:
        assert visit_scope_lock.guard_visit_write(world["db"], VISIT_ID) == 3
    finally:
        expected_scope._expected.reset(token)
    assert visit_scope_lock.guard_visit_write(world["db"], VISIT_ID) == 3      # no header (APK 1.10): no check


def test_review_shows_resign_required_history_and_carried_forms(monkeypatch, world):
    from app.services import minor_inspection_review_service as review

    db = world["db"]
    old = _signed_scope1(world, monkeypatch)
    db.get(MinorInspectionSectionSignoff, old.id).superseded_at = datetime.now(timezone.utc)
    db.commit()
    _use(monkeypatch, _revised(world))
    package = frozen_work_package.fetch(VISIT_ID)
    instances = signoff_service._instances_for_visit(db, VISIT_ID, include_technician=True)
    sec = review._section_review(db, VISIT_ID, world["m6"].id, "M6-HR", world["supervisor"], package, instances)
    assert sec.resign_required and sec.can_sign and not sec.signoff_carried_forward
    assert [h.signoff_id for h in sec.historical_signoffs] == [old.id] and sec.historical_signoffs[0].scope_version == 1
    assert sec.historical_signoffs[0].signed_by_employee_id == "SUP6" and sec.historical_signoffs[0].checksheet_count == 2
    assert all(c.carried_forward and c.recorded_schedule_variant == "IA" for c in sec.checksheets)
    _sign(world, monkeypatch)
    sec = review._section_review(db, VISIT_ID, world["m6"].id, "M6-HR", world["supervisor"], package,
                                 signoff_service._instances_for_visit(db, VISIT_ID, include_technician=True))
    assert not sec.resign_required and sec.signoff_scope_version == 2 and len(sec.historical_signoffs) == 1


def test_review_request_batching_equals_unbatched_evaluation(monkeypatch, world):
    """Review-perf: the visit-scoped sign-off rows, pinned counts and match cache give exactly the
    same section review as fresh per-section queries, including superseded history."""
    from sqlalchemy import func
    from app.models.minor_inspection_signoff import MinorInspectionSectionSignoffChecksheet as Pin
    from app.services import minor_inspection_review_service as review

    db = world["db"]
    old = _signed_scope1(world, monkeypatch)
    db.get(MinorInspectionSectionSignoff, old.id).superseded_at = datetime.now(timezone.utc)
    db.commit()
    _use(monkeypatch, _revised(world))
    package = frozen_work_package.fetch(VISIT_ID)
    instances = signoff_service._instances_for_visit(db, VISIT_ID, include_technician=True)
    rows = db.query(MinorInspectionSectionSignoff).filter(MinorInspectionSectionSignoff.shed_visit_id == VISIT_ID).all()
    pins = dict(db.query(Pin.signoff_id, func.count()).group_by(Pin.signoff_id).all())
    cache = {}
    sections = signoff_service.sections_for_visit(db, VISIT_ID, package=package, instances=instances)
    assert sections
    for section_id in sections:
        plain = review._section_review(db, VISIT_ID, section_id, "S", world["supervisor"], package, instances)
        batched = review._section_review(db, VISIT_ID, section_id, "S", world["supervisor"], package, instances,
                                         cache, rows, pins)
        assert batched == plain
    assert cache   # every requirement matched once for the visit, reused across its sections
