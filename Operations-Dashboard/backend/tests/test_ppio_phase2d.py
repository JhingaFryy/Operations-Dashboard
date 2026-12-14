"""PPIO Phase 2D - planning UI support, scope token, and the engineering-gated Test Before conversion skip (SQLite)."""
from datetime import timedelta

import pytest
from fastapi import HTTPException

from app.db import models
from app.db import shared_tables as bl
from app.services import test_before_service as tbs
from tests.test_ppio_phase2b_revision import _body, _now, _planned, _revise, rv  # noqa: F401
from tests.test_ppio_planning_phase1 import world  # noqa: F401

REASON = "Locomotive converted from Major after maintenance had begun"


@pytest.fixture(autouse=True)
def _enabled(monkeypatch):
    monkeypatch.setenv("PPIO_SCHEDULE_REVISION_ENABLED", "1")
    monkeypatch.delenv("PPIO_TB_CONVERSION_SKIP_ENABLED", raising=False)


@pytest.fixture(autouse=True)
def _fresh_bl_tables(rv):
    for t in (bl.minor_inspection_section_signoff_checksheet, bl.minor_inspection_section_signoff, bl.checksheet_header):
        rv["db"].execute(t.delete())
    rv["db"].commit()


def _converted_after_start(c, w):
    v = _planned(c, w, "TOH", "MAJOR")
    db = w["db"]
    db.get(models.ShedVisit, v).schedule_started_at = _now() - timedelta(hours=1)
    db.commit()
    assert _revise(c, w, v, _body("IC", "MINOR"))[1].status_code == 200
    db.expire_all()
    return v


# ---------------------------------------------------------------------------- capabilities ----

def test_revise_capability_is_ppio_only_and_follows_the_flag(raw_client, rv, monkeypatch):
    def caps(who):
        return raw_client.get("/api/auth/me", headers=rv["h"][who]).json()["capabilities"]
    assert caps("ppio_tech")["can_revise_schedule"] and caps("ppio_sup")["can_revise_schedule"]
    assert not caps("admin")["can_revise_schedule"] and not caps("shift_sup")["can_revise_schedule"]
    monkeypatch.delenv("PPIO_SCHEDULE_REVISION_ENABLED")
    assert not caps("ppio_tech")["can_revise_schedule"]


def test_planning_rows_and_history_carry_current_revision_state(raw_client, rv):
    v = _planned(raw_client, rv, "IA")
    assert _revise(raw_client, rv, v, _body("IB"))[1].status_code == 200
    row = raw_client.get(f"/api/planning/visits/{v}", headers=rv["h"]["shift_sup"]).json()
    assert (row["schedule_revision"], row["package_version"], row["scope_revised"], row["can_revise"]) == (2, 2, True, True)
    hist = raw_client.get(f"/api/planning/visits/{v}/revisions", headers=rv["h"]["shift_sup"]).json()
    assert hist[-1]["actor_name"] and hist[-1]["reason"] == "planning correction"


def test_preview_lists_outstanding_defects_and_fresh_test_after(raw_client, rv):
    v = _planned(raw_client, rv, "IA")
    db = rv["db"]
    t = _now()
    db.add(models.Booking(shed_visit_id=v, booking_source="MANUAL", description="open defect", status="OPEN",
                          created_by=rv["users"]["shift_sup"].id, created_at=t, updated_at=t))
    db.commit()
    p = raw_client.post(f"/api/planning/visits/{v}/schedule/preview", json=_body("IB"), headers=rv["h"]["ppio_sup"]).json()
    assert p["fresh_test_after_required"] is True and [d["description"] for d in p["outstanding_defects"]] == ["open defect"]


# ---------------------------------------------------------------------------- scope token ----

def test_stale_scope_token_is_refused_and_current_one_accepted(raw_client, rv):
    from app.core import expected_scope
    from app.services.visit_scope_lock import guard_visit_write

    v = _planned(raw_client, rv, "IA")
    assert _revise(raw_client, rv, v, _body("IB"))[1].status_code == 200
    token = expected_scope._expected.set(1)
    try:
        with pytest.raises(HTTPException) as refused:
            guard_visit_write(rv["db"], v)
        assert refused.value.detail["code"] == "SCOPE_CHANGED" and refused.value.detail["current_scope_version"] == 2
    finally:
        expected_scope._expected.reset(token)
    token = expected_scope._expected.set(2)
    try:
        guard_visit_write(rv["db"], v)
    finally:
        expected_scope._expected.reset(token)
    guard_visit_write(rv["db"], v)                                   # no header: unchanged behaviour


def test_scope_header_reaches_an_http_write(raw_client, rv):
    v = _planned(raw_client, rv, "IA")
    r = raw_client.post(f"/api/shed-visits/{v}/start-schedule", json={"started_at": _now().isoformat()},
                        headers={**rv["h"]["shift_sup"], "X-Expected-Scope-Version": "7"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "SCOPE_CHANGED"


# ---------------------------------------------------- Test Before conversion exception ----

def test_conversion_skip_is_disabled_by_default_and_visit_stays_blocked(raw_client, rv):
    v = _converted_after_start(raw_client, rv)
    with pytest.raises(HTTPException) as refused:
        tbs.skip_test_before_for_conversion(rv["db"], v, rv["users"]["shift_sup"], reason=REASON,
                                            engineering_authorization_reference="ENG-1")
    assert refused.value.detail["code"] == "TEST_BEFORE_CONVERSION_SKIP_NOT_AUTHORIZED"
    wf = raw_client.get(f"/api/shed-visits/{v}/workflow", headers=rv["h"]["shift_sup"]).json()
    assert wf["test_before_policy_conflict"] is True and wf["test_before_conversion_skip"]["enabled"] is False
    assert wf["test_before_conversion_skip"]["eligible"] is True and wf["scope_version"] == 2


@pytest.mark.parametrize("who", ["admin", "ppio_sup", "ppio_tech", "m2_sup", "shift_tech"])
def test_conversion_skip_only_by_an_active_shift_supervisor(raw_client, rv, monkeypatch, who):
    monkeypatch.setenv("PPIO_TB_CONVERSION_SKIP_ENABLED", "1")
    v = _converted_after_start(raw_client, rv)
    with pytest.raises(HTTPException) as refused:
        tbs.skip_test_before_for_conversion(rv["db"], v, rv["users"][who], reason=REASON,
                                            engineering_authorization_reference="ENG-1")
    assert refused.value.status_code == 403


def test_conversion_skip_requires_reason_reference_and_every_condition(raw_client, rv, monkeypatch):
    monkeypatch.setenv("PPIO_TB_CONVERSION_SKIP_ENABLED", "1")
    shift = rv["users"]["shift_sup"]
    v = _converted_after_start(raw_client, rv)
    for kw, code in (({"reason": "short", "engineering_authorization_reference": "ENG-1"}, "SKIP_REMARK_REQUIRED"),
                     ({"reason": REASON, "engineering_authorization_reference": " "}, "ENGINEERING_AUTHORIZATION_REQUIRED")):
        with pytest.raises(HTTPException) as refused:
            tbs.skip_test_before_for_conversion(rv["db"], v, shift, **kw)
        assert refused.value.detail["code"] == code


def test_conversion_skip_refused_before_maintenance_started(raw_client, rv, monkeypatch):
    monkeypatch.setenv("PPIO_TB_CONVERSION_SKIP_ENABLED", "1")
    shift = rv["users"]["shift_sup"]
    v2 = _planned(raw_client, rv, "TOH", "MAJOR")
    assert _revise(raw_client, rv, v2, _body("IC", "MINOR"))[1].status_code == 200
    with pytest.raises(HTTPException) as refused:
        tbs.skip_test_before_for_conversion(rv["db"], v2, shift, reason=REASON, engineering_authorization_reference="ENG-1")
    assert "MAINTENANCE_NOT_STARTED" in refused.value.detail["reasons"]


def test_conversion_skip_when_enabled_is_audited_and_never_completes(raw_client, rv, monkeypatch):
    monkeypatch.setenv("PPIO_TB_CONVERSION_SKIP_ENABLED", "1")
    v = _converted_after_start(raw_client, rv)
    out = tbs.skip_test_before_for_conversion(rv["db"], v, rv["users"]["shift_sup"], reason=REASON,
                                              engineering_authorization_reference="ENG-2026-001")
    assert out.status == "SKIPPED" and out.completed_at is None
    ev = rv["db"].query(models.ShedVisitEvent).filter_by(shed_visit_id=v, event_type="TEST_BEFORE_SKIPPED").one()
    assert ev.event_data["action"] == "TEST_BEFORE_CONVERSION_SKIP" and ev.event_data["engineering_authorization_reference"] == "ENG-2026-001"
    assert ev.event_data["actor_section_code"] == "SHIFT"
    # Fresh Test After and every remaining requirement stay mandatory.
    from app.services.checksheet_requirement_completion_service import evaluate_requirement_completion
    rv["db"].expire_all()
    c = evaluate_requirement_completion(rv["db"], rv["bl"], rv["db"].get(models.ShedVisit, v))
    assert any(b.workflow_stage_type == "TEST_AFTER" for b in c.blockers)
    with pytest.raises(HTTPException):                      # once only
        tbs.skip_test_before_for_conversion(rv["db"], v, rv["users"]["shift_sup"], reason=REASON,
                                            engineering_authorization_reference="ENG-2026-001")
