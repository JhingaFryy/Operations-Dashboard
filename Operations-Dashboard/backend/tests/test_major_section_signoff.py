import pytest
from app.schemas.workflow import FrozenWorkPackageOut
from app.services.checksheet_requirement_completion_service import evaluate_requirement_completion, build_ready_blocker_detail
from tests.test_ready_checksheet_gate import _major_visit, _package, _req, _satisfy


def test_major_frozen_package_accepts_stageless_identity():
    value = FrozenWorkPackageOut(shed_visit_id=1, schedule_family='MAJOR', frozen=True,
        requirements=[dict(requirement_id=1, template_id=2, workflow_stage_type=None,
            section_id=3, equipment_id=4, maintenance_type='Overhaul', is_required=True, is_active=True)])
    assert value.requirements[0].workflow_stage_type is None
    assert value.requirements[0].equipment_id == 4


@pytest.mark.parametrize('variant', ['TOH', 'IOH'])
def test_major_requires_section_signature_and_fails_closed(db_session, mock_bldcms_client, variant):
    visit = _major_visit(db_session, variant=variant)
    package = _package(db_session, visit.id)
    req = _req(db_session, package.id, 1, major=True)
    _satisfy(mock_bldcms_client, visit.id, req, status='APPROVED')
    state = {'section_signoff_workflow': True, 'resolved': True, 'sections_total': 1, 'all_sections_signed': False}
    mock_bldcms_client.minor_section_signoffs[visit.id] = state
    completion = evaluate_requirement_completion(db_session, mock_bldcms_client, visit)
    assert not completion.ready
    assert build_ready_blocker_detail(completion)['section_signature_pending']
    state['all_sections_signed'] = True
    assert evaluate_requirement_completion(db_session, mock_bldcms_client, visit).ready
    state['resolved'] = False
    assert not evaluate_requirement_completion(db_session, mock_bldcms_client, visit).ready
