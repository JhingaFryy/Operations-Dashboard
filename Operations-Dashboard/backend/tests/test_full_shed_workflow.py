"""Isolated API workflow; external checksheet evidence is simulated."""
from datetime import datetime, timedelta, timezone
import pytest
from app.db import models
from tests.conftest import ensure_section, make_movement_supervisor_headers, make_true_admin_headers

@pytest.mark.parametrize('technology', ['WAG9H', 'WAG7'])
@pytest.mark.parametrize('variant', ['IA', 'IB', 'IC'])
def test_full_shed_in_to_shed_out(client, db_session, mock_loco_client, mock_bldcms_client, technology, variant):
    ensure_section(db_session, id=18, code='SHIFT', name='SHIFT')
    ensure_section(db_session, id=9, code='M1-HR', name='M1-HR')
    movement = make_movement_supervisor_headers(db_session)
    admin = make_true_admin_headers(db_session)
    mock_loco_client.add_locomotive('99999', loco_type=technology)
    mock_bldcms_client.minor_inspection_configuration_complete = True
    for stage in ('TEST_BEFORE', 'SCHEDULE_INSPECTION', 'TEST_AFTER'):
        mock_bldcms_client.add_applicability(technology=technology, schedule_variant=variant,
            workflow_stage_type=stage, section_id=18 if stage != 'SCHEDULE_INSPECTION' else 9)
    for template in (101,102):
        mock_bldcms_client.add_applicability(technology=technology, schedule_variant=variant,
            workflow_stage_type='SCHEDULE_INSPECTION', section_id=9, template_id=template)
    arrival = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(hours=12)
    def moment(hours): return (arrival + timedelta(hours=hours)).isoformat()
    def post(path, body, expected=200):
        response = client.post(path, headers=movement, json=body)
        assert response.status_code == expected, response.text
        return response.json()
    visit_id = post('/api/shed-visits/in', {'loco_number':'99999','arrival_at':moment(0),
        'schedule_family':'MINOR','schedule_variant':variant,'arrival_condition':'WORKING','log_book_bookings':[]})['id']
    base = f'/api/shed-visits/{visit_id}'
    package = db_session.query(models.ShedVisitChecksheetPackage).filter_by(shed_visit_id=visit_id).one()
    requirements = list(package.requirements)
    for req in requirements:
        if req.template_id == 101:
            response = client.patch(f'/api/admin/pending-checksheet-requirements/{req.id}/required?is_required=false',
                headers=admin, json={'remark':'Covered by combined inspection for this test visit'})
            assert response.status_code == 200, response.text
        elif req.template_id == 102:
            req.under_amc = True
            db_session.commit()
    def evidence(stage):
        for req in requirements:
            if req.workflow_stage_type == stage and req.template_id not in (101,102):
                mock_bldcms_client.add_checksheet(visit_id, checksheet_id=req.id, template_id=req.template_id,
                    section_id=req.section_id_snapshot, workflow_stage_type=stage, status='APPROVED')
    post(base+'/stages/test-before/start', {'occurred_at':moment(1)})
    post(base+'/stages/test-before/complete', {'occurred_at':moment(2)}, 409)
    evidence('TEST_BEFORE')
    post(base+'/stages/test-before/complete', {'occurred_at':moment(2)})
    post(base+'/start-schedule', {'started_at':moment(3)})
    post(base+'/stages/schedule-inspection/start', {'occurred_at':moment(3)})
    evidence('SCHEDULE_INSPECTION')
    mock_bldcms_client.minor_section_signoffs[visit_id] = {'section_signoff_workflow':True,
        'resolved':True,'sections_total':1,'sections_signed':1,'all_sections_signed':True,'sections':[]}
    post(base+'/stages/schedule-inspection/complete', {'occurred_at':moment(5)})
    post(base+'/complete-schedule', {'completed_at':moment(5)})
    post(base+'/stages/test-after/start', {'occurred_at':moment(6)})
    evidence('TEST_AFTER')
    post(base+'/stages/test-after/complete', {'occurred_at':moment(7)})
    post(base+'/out', {'departed_at':moment(9)}, 409)
    eligibility = client.get(base+'/shed-out-eligibility', headers=movement).json()
    assert eligibility['eligible'] is False, 'Readiness must not promise Shed Out before Mark Ready'
    post(base+'/mark-ready', {'ready_at':moment(8)})
    assert client.get(base+'/shed-out-eligibility', headers=movement).json()['eligible'] is True
    post(base+'/out', {'departed_at':moment(9)[:-6]}, 422)
    post(base+'/out', {'departed_at':moment(7)}, 422)
    assert post(base+'/out', {'departed_at':moment(9)})['status'] == 'CLOSED'
    post(base+'/out', {'departed_at':moment(9)}, 409)
    db_session.expire_all()
    assert db_session.get(models.ShedVisit, visit_id).status == 'CLOSED'
    assert not any(v['id'] == visit_id for v in client.get('/api/shed-visits/current',headers=movement).json())
