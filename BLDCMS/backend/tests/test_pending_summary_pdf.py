from io import BytesIO
from types import SimpleNamespace
from copy import deepcopy
import pytest
from pypdf import PdfReader
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.pending_requirements import router
from app.security.dependencies import require_supervisor
from app.services import operations_dashboard_client
from app.services.pending_summary_pdf import build_pending_summary_pdf


def sample_payload():
    def row(i, section, **kw):
        result = dict(requirement_id=i,section_name=section,template_name=f'Equipment checksheet {i}',
            workflow_stage_type='SCHEDULE_INSPECTION',is_active=True,is_required=True,under_amc=False,
            display_status='Pending',checksheet_status=None)
        result.update(kw)
        return result
    rows = [row(1,'M1-HR'),row(2,'M1-HR',is_required=False,optional_remark='Covered by combined checksheet A'),
        row(3,'M35-AUX',under_amc=True),row(4,'M35-AUX',checksheet_status='APPROVED'),
        row(5,'M35-AUX',is_required=False,checksheet_status='SUBMITTED',optional_remark='Optional retained for audit'),
        row(6,'SHIFT',workflow_stage_type='TEST_AFTER',display_status='Awaiting Inspection')]
    return dict(bldcms_available=True,generated_at='2026-10-15T05:00:00+00:00',scope_section_id=None,
        groups=[dict(shed_visit_id=999,loco_number='99999',schedule_variant='IA',work_package_generated=True,
            counts=dict(total=6,pending=1),section_counts={'M1-HR':dict(total=2,pending=1),
            'M35-AUX':dict(total=3,pending=0),'SHIFT':dict(total=1,pending=0)},requirements=rows)])


def extract(pdf):
    return '\n'.join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)


def test_pdf_contains_pending_exemptions_remarks_and_all_sections():
    text = extract(build_pending_summary_pdf(sample_payload()))
    for expected in ('99999','M1-HR','M35-AUX','SHIFT','Optional - not required','Under AMC - not required',
        'Covered by combined checksheet A','Optional retained for audit','1 pending of 6','Awaiting inspection'):
        assert expected in text
    assert 'Equipment checksheet 4' not in text


def test_long_remark_and_multivisit_report_paginate():
    payload = sample_payload()
    payload['groups'][0]['requirements'][1]['optional_remark'] = 'Detailed <inspection> & reason. '*70
    payload['groups'].append(deepcopy(payload['groups'][0]))
    payload['groups'][1]['loco_number']='99998'
    pdf=build_pending_summary_pdf(payload)
    assert len(PdfReader(BytesIO(pdf)).pages) >= 2
    assert '99998' in extract(pdf)


def test_unavailable_does_not_generate_misleading_report():
    payload=sample_payload();payload['bldcms_available']=False
    with pytest.raises(ValueError): build_pending_summary_pdf(payload)

@pytest.mark.parametrize('role,section,expected_scope',[('Admin',None,None),('Supervisor',9,9)])
def test_download_is_authenticated_and_scoped(monkeypatch, role, section, expected_scope):
    app=FastAPI();app.include_router(router)
    app.dependency_overrides[require_supervisor]=lambda: SimpleNamespace(role=role,section_id=section)
    captured={}
    def fetch(**kwargs):
        captured.update(kwargs)
        payload=sample_payload()
        payload['scope_section_id']=expected_scope
        return payload
    monkeypatch.setattr(operations_dashboard_client,'fetch_pending_checksheet_requirements',fetch)
    with TestClient(app) as client:
        response=client.get('/admin/pending-checksheet-requirements/summary.pdf?section_id=99')
    assert response.status_code==200
    assert response.headers['content-type']=='application/pdf'
    assert 'attachment' in response.headers['content-disposition']
    assert response.headers['cache-control']=='no-store'
    assert captured=={'scope_section_id':expected_scope,'include_satisfied':True}


def test_unassigned_supervisor_refused(monkeypatch):
    app=FastAPI();app.include_router(router)
    app.dependency_overrides[require_supervisor]=lambda: SimpleNamespace(role='Supervisor',section_id=None)
    with TestClient(app) as client:
        assert client.get('/admin/pending-checksheet-requirements/summary.pdf').status_code==403


def test_report_requires_login():
    app=FastAPI();app.include_router(router)
    with TestClient(app) as client:
        assert client.get('/admin/pending-checksheet-requirements/summary.pdf').status_code in (401,403)


def test_empty_and_unconfigured_visits_are_explicit():
    payload=sample_payload(); payload['groups']=[]
    assert 'No active shed visits' in extract(build_pending_summary_pdf(payload))
    payload=sample_payload();payload['groups'][0]['work_package_generated']=False
    assert 'Pending work is unknown' in extract(build_pending_summary_pdf(payload))


def test_download_refuses_unavailable_evidence(monkeypatch):
    app=FastAPI();app.include_router(router)
    app.dependency_overrides[require_supervisor]=lambda: SimpleNamespace(role='Admin',section_id=None)
    monkeypatch.setattr(operations_dashboard_client,'fetch_pending_checksheet_requirements',lambda **kwargs: {'bldcms_available':False})
    with TestClient(app) as client:
        response=client.get('/admin/pending-checksheet-requirements/summary.pdf')
        assert response.status_code==503
        assert 'application/pdf' not in response.headers['content-type']
