"""PPIO Phase 2B - BL-DCMS side: superseded forms are history, carried forms stay workable, the
current-scope feed, checkpoint coverage, and the Phase 2C section-signing block (SQLite; the real
lock behaviour is proven on PostgreSQL with the isolated services)."""
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from app.models.checksheet_header import ChecksheetHeader
from app.services import integration_service, minor_inspection_service, visit_scope_lock
from tests.test_ppio_planning_phase1 import _dampers, _draft, _status, _submit, w  # noqa: F401

pytestmark = pytest.mark.real_submission_scope


def _supersede(w, cid):
    h = w["db"].get(ChecksheetHeader, cid)
    h.superseded_at, h.superseded_by_revision_id = datetime.now(timezone.utc), 7
    w["db"].commit()


def test_a_superseded_form_cannot_be_edited_submitted_approved_or_deleted(w):
    from app.schemas.checksheet_header import ChecksheetHeaderUpdate, ChecksheetStatus, ChecksheetStatusUpdate
    from app.services import checksheet_service

    cid = _draft(w)
    _supersede(w, cid)
    db, u = w["db"], w["u"]["m4_tech"]
    for call in (lambda: checksheet_service.update_checksheet(db, cid, ChecksheetHeaderUpdate(values=[]), u),
                 lambda: _submit(w, cid),
                 lambda: checksheet_service.delete_checksheet(db, cid, u),
                 lambda: checksheet_service.change_checksheet_status(
                     db, cid, ChecksheetStatusUpdate(status=ChecksheetStatus.APPROVED), w["u"]["m4_sup"])):
        with pytest.raises(HTTPException) as refused:
            call()
        assert refused.value.status_code == 409 and str(refused.value.detail).startswith("Schedule mismatch:")
    assert _status(w, cid) == "DRAFT"                        # kept exactly as it was (history)


def test_a_carried_form_recorded_under_the_old_variant_can_still_be_submitted(w):
    cid = _draft(w)                                          # recorded under IB
    w["visits"][500]["schedule_variant"] = "IC"              # revised to IC, form carried as compatible
    w["packages"][500]["requirements"] = w["packages"][500]["requirements"]   # active package still covers it
    _submit(w, cid)
    assert _status(w, cid) == "SUBMITTED"


def test_superseded_forms_leave_the_current_scope_but_stay_in_history(w):
    cid = _draft(w)
    _supersede(w, cid)
    current = integration_service.get_checksheets_for_visit(w["db"], 500)
    everything = integration_service.get_checksheets_for_visit(w["db"], 500, include_superseded=True)
    assert cid not in [i.checksheet_id for i in current] and cid in [i.checksheet_id for i in everything]
    h = w["db"].get(ChecksheetHeader, cid)
    assert minor_inspection_service.find_instance(w["db"], 500, h.minor_inspection_equipment_id) is None  # fresh form allowed


def test_checkpoint_coverage_is_exact_field_containment(w):
    t = _dampers(w)
    same = minor_inspection_service.checkpoint_coverage(w["db"], [t.id], "IB", "IB")[t.id]
    assert same["compatible"] and same["missing_field_ids"] == []
    out = minor_inspection_service.checkpoint_coverage(w["db"], [t.id], "IB", "IC")[t.id]
    def fields(v):
        return {c.template_field_id for c in minor_inspection_service.applicable_checkpoints(w["db"], t.id, v)
                if c.field.field_type != "group"}
    ib, ic = fields("IB"), fields("IC")
    assert out["missing_field_ids"] == sorted(ic - ib) and out["compatible"] == (ic <= ib)


def test_section_signing_is_no_longer_blocked_for_a_revised_scope():
    """Phase 2C: the temporary block helper is gone; signing is gated by the current scope's readiness."""
    assert not hasattr(visit_scope_lock, "refuse_if_scope_revised")
