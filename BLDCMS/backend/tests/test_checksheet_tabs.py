from types import SimpleNamespace as NS
import pytest
from fastapi import HTTPException
from app.domain.checksheet_tabs import allowed_tabs, require_tab
from app.api.minor_inspection_signoff import _require_reviewer

def user(code, role='Supervisor'):
    return NS(role=role, section_id=1 if code else None, section=NS(code=code, name=code))

@pytest.mark.parametrize('code,role,tabs', [('SHIFT','Supervisor',('tbta',)),('M2-HR','Supervisor',('minor','major')),('PPIO','Supervisor',('minor','major','tbta','all')),(None,'Admin',('minor','major','tbta','all')),(None,'Supervisor',()),('SHIFT','Technician',())])
def test_tab_matrix(code,role,tabs):
    actor=user(code,role)
    assert allowed_tabs(actor)==tabs
    for tab in ('minor','major','tbta','all'):
        if tab in tabs: require_tab(actor,tab)
        else:
            with pytest.raises(HTTPException) as exc: require_tab(actor,tab)
            assert exc.value.status_code==403

def test_planning_tab_access_does_not_grant_signing():
    actor=user('PPIO')
    require_tab(actor,'minor')
    with pytest.raises(HTTPException): _require_reviewer(actor)

from test_minor_tab_production_shape import db, prod, _build, _stub_active, VISIT_58
from app.models.checksheet_header import ChecksheetHeader
from app.services.checksheet_service import get_checksheet_list, authorize_checksheet_access
from app.services.minor_inspection_review_service import build_review


def test_tbta_query_excludes_schedule_and_other_sections(prod, monkeypatch):
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, '39065', 'IA0', monkeypatch, statuses=('SUBMITTED', 'SUBMITTED'))
    session = prod['db']
    headers = session.query(ChecksheetHeader).all()
    target = headers[0]
    target.minor_inspection_equipment_id = None
    target.workflow_stage_type = 'TEST_BEFORE'
    session.commit()
    actor = prod['m2_supervisor']
    actor.section.code = 'SHIFT'
    actor.section.name = 'SHIFT'
    session.commit()
    result = get_checksheet_list(session, current_user=actor, dashboard_view='tbta')
    assert result['total'] == 1
    assert result['items'][0]['id'] == target.id
    with pytest.raises(HTTPException):
        get_checksheet_list(session, current_user=actor, dashboard_view='all')


def test_ppio_can_read_groups_but_cannot_mutate_document_access(prod, monkeypatch):
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, '39065', 'IA0', monkeypatch, statuses=('SUBMITTED',))
    actor = prod['other_supervisor']
    actor.section.code = actor.section.name = 'PPIO'
    prod['db'].commit()
    result = build_review(prod['db'], actor)
    assert any(v.sections for v in result.visits)
    assert not any(s.can_sign for v in result.visits for s in v.sections)
    header = prod['db'].query(ChecksheetHeader).first()
    authorize_checksheet_access(header, actor, read_only=True)
    with pytest.raises(HTTPException): authorize_checksheet_access(header, actor)


def test_tbta_pagination_keeps_whole_visits_together(prod, monkeypatch):
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, '39065', 'IA0', monkeypatch, statuses=('SUBMITTED', 'SUBMITTED'))
    _build(prod, 60, '43570', 'IC', monkeypatch, statuses=('SUBMITTED', 'SUBMITTED'))
    session = prod['db']
    headers = session.query(ChecksheetHeader).order_by(ChecksheetHeader.id).all()
    loco_id = headers[0].locomotive_id
    for index, header in enumerate(headers):
        header.minor_inspection_equipment_id = None
        header.workflow_stage_type = 'TEST_BEFORE' if index % 2 == 0 else 'TEST_AFTER'
        header.locomotive_id = loco_id  # Same loco, different visits must remain separate.
    session.commit()
    pages = [get_checksheet_list(session, current_user=prod['admin'], dashboard_view='tbta',
                                group_by_visit=True, skip=index, limit=1) for index in (0, 1)]
    assert all(page['total'] == 2 and len(page['items']) == 3 for page in pages)
    assert all({item['workflow_stage_type'] for item in page['items']} == {'TEST_BEFORE', 'TEST_AFTER'} for page in pages)
    assert {pages[0]['items'][0]['shed_visit_id'], pages[1]['items'][0]['shed_visit_id']} == {58, 60}
    empty = get_checksheet_list(session, current_user=prod['admin'], dashboard_view='tbta',
                               group_by_visit=True, skip=2, limit=1)
    assert empty['total'] == 2 and empty['items'] == []
