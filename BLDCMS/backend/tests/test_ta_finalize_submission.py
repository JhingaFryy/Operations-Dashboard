import pytest
from fastapi import HTTPException
from tests.test_test_after_parallel_recheck import db, w, _provisional, _req, _header_row, _logs, recheck
from app.services import checksheet_service
from app.schemas.checksheet_header import ChecksheetStatusUpdate


def reviewed(w, cid):
    p = _req(w)
    p.all_readings_reviewed = True
    h = _header_row(w, cid)
    p.review_token = recheck.review_token(h, recheck.current_values(w['db'], cid), recheck.maintenance_state(h.shed_visit_id))
    return p


def test_finalized_draft_is_submitted_with_real_supervisor_audit(monkeypatch, w):
    cid = _provisional(monkeypatch, w)
    payload = reviewed(w, cid)
    out = recheck.recheck_test_after(w['db'], cid, payload, w['shiftsup'])
    assert out['status'] == 'SUBMITTED'
    h = _header_row(w, cid)
    assert h.submitted_by == w['shiftsup'].id
    assert h.ta_evidence_basis == h.ta_values_basis
    assert len(_logs(w, recheck.ACTION_RECHECK_CONFIRMED)) == 1
    assert recheck.recheck_test_after(w['db'], cid, payload, w['shiftsup'])['status'] == 'SUBMITTED'


def test_supervisor_cannot_submit_draft_without_recheck(monkeypatch, w):
    cid = _provisional(monkeypatch, w)
    with pytest.raises(HTTPException) as exc:
        checksheet_service.change_checksheet_status(w['db'], cid, ChecksheetStatusUpdate(status='SUBMITTED'), w['shiftsup'])
    assert exc.value.status_code == 403
    assert _header_row(w, cid).status == 'DRAFT'


def test_stale_review_cannot_finalize_draft(monkeypatch, w):
    cid = _provisional(monkeypatch, w)
    p = reviewed(w, cid)
    p.review_token = 'stale'
    with pytest.raises(HTTPException) as exc:
        recheck.recheck_test_after(w['db'], cid, p, w['shiftsup'])
    assert exc.value.status_code == 409
    assert _header_row(w, cid).status == 'DRAFT'


def test_legacy_evidence_is_accepted_without_rewriting_signed_readings():
    from types import SimpleNamespace
    h = SimpleNamespace(schedule_family='MINOR', workflow_stage_type='TEST_AFTER', status='APPROVED', ta_evidence_basis='m1:old')
    state = dict(complete=True, digest='m2:new', accepted_digests=['m2:new', 'm1:old'])
    assert not recheck.evidence_invalidated(h, state)
    state['accepted_digests'] = ['m2:changed']
    assert recheck.evidence_invalidated(h, state)
