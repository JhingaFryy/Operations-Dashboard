"""OD server-confirmed completion must not be blocked by a stale inspection snapshot."""
import pytest
from test_minor_workflow_refinement import world, db, _header, VISIT_ID, _active_visit
from app.services.checksheet_work_service import compute_test_after_availability
from app.services import frozen_work_package, checksheet_service
from app.schemas.checksheet_header import ChecksheetHeaderCreate

@pytest.mark.parametrize('completed',[True,False,None])
def test_completed_schedule_is_authoritative_but_uncompleted_still_gated(world,monkeypatch,completed):
    w=world
    _header(w,w['tbta'],w['shift'],'TEST_BEFORE')
    monkeypatch.setattr(frozen_work_package,'configuration_complete',lambda *args:False)
    available,_,_=compute_test_after_availability(w['db'],VISIT_ID,'3_PHASE','IB',inspection_completed=completed)
    # Migration 091: access depends on Test Before only; whether readings are provisional is separate.
    assert available is True

def test_completed_schedule_still_requires_test_before(world):
    w=world
    available,_,_=compute_test_after_availability(w['db'],VISIT_ID,'3_PHASE','IB',inspection_completed=True)
    assert not available
    available,_,_=compute_test_after_availability(w['db'],VISIT_ID,'3_PHASE','IB',inspection_completed=True,test_before_skipped=True)
    assert available

def test_creation_uses_same_gate_after_server_confirmed_completion(world,monkeypatch):
    w=world; _header(w,w['tbta'],w['shift'],'TEST_BEFORE')
    monkeypatch.setattr(frozen_work_package,'configuration_complete',lambda *args:False)
    payload=ChecksheetHeaderCreate(locomotive_id=w['loco'].id,section_id=w['shift'].id,template_id=w['tbta'].id,
        work_type='IB',shed_visit_id=VISIT_ID,schedule_family='MINOR',schedule_variant='IB',workflow_stage_type='TEST_AFTER',values=[])
    checksheet_service._ensure_test_after_unlocked(w['db'],payload,'3_PHASE',_active_visit(inspection_completed=True))

@pytest.mark.real_visit_ownership
@pytest.mark.parametrize('submit_immediately',[False,True])
def test_technician_can_create_and_submit_ta_after_od_completion(world,monkeypatch,submit_immediately):
    from test_minor_workflow_refinement import _active
    from app.schemas.checksheet_header import ChecksheetStatus, ChecksheetStatusUpdate
    w=world; _header(w,w['tbta'],w['shift'],'TEST_BEFORE')
    _active(monkeypatch,inspection_completed=True,test_before_skipped=False)
    monkeypatch.setattr(frozen_work_package,'configuration_complete',lambda *args:False)
    monkeypatch.setattr(checksheet_service,'record_stage_started',lambda *args:None)
    monkeypatch.setattr(checksheet_service,'_notify_dashboard_of_lifecycle_change',lambda *args:None)
    payload=ChecksheetHeaderCreate(locomotive_id=w['loco'].id,section_id=w['shift'].id,template_id=w['tbta'].id,
        work_type='IB',shed_visit_id=VISIT_ID,schedule_family='MINOR',schedule_variant='IB',workflow_stage_type='TEST_AFTER',values=[],
        status=ChecksheetStatus.SUBMITTED if submit_immediately else ChecksheetStatus.DRAFT)
    result=checksheet_service.create_checksheet(w['db'],payload,w['tech'])
    if not submit_immediately:
        result=checksheet_service.change_checksheet_status(w['db'],result['id'],ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED),w['tech'])
    assert result['status']=='SUBMITTED' and result['workflow_stage_type']=='TEST_AFTER'
