import pytest
from tests.test_internal_generate_work_package import internal
from tests.test_pending_checksheet_requirements import admin, supervisor, _package, _requirement
from tests.conftest import make_shed_visit, ensure_section
from datetime import datetime, timezone


@pytest.fixture()
def requirement(db_session, admin, supervisor):
    ensure_section(db_session, id=1, code='M2-HR', name='M2-HR')
    supervisor.section_id = 1
    db_session.commit()
    visit=make_shed_visit(db_session, 44, '22560', schedule_variant='IA', arrival_at=datetime.now(timezone.utc))
    package=_package(db_session, visit.id)
    return _requirement(db_session, package.id, 2304, section_name_snapshot='M2-HR')


def test_internal_optional_passes_actor_and_enforces_scope(client, db_session, internal, requirement, supervisor):
    url=f'/api/internal/pending-checksheet-requirements/{requirement.id}/required?is_required=false'
    assert client.patch(url, headers=internal, json={'remark':'Not needed'}).status_code == 422
    assert client.patch(url, headers=internal, json={'actor_user_id':999,'remark':'Not needed'}).status_code == 403
    response=client.patch(url, headers=internal, json={'actor_user_id':supervisor.id,'remark':'Combined checksheet covers this work'})
    assert response.status_code == 200, response.text
    db_session.refresh(requirement)
    assert requirement.is_required is False and requirement.changed_by == supervisor.id
    ensure_section(db_session,id=2,code='M1-HR',name='M1-HR')
    supervisor.section_id=2
    db_session.commit()
    response=client.patch(url.replace('false','true'),headers=internal,json={'actor_user_id':supervisor.id})
    assert response.status_code == 403


def test_internal_active_remains_admin_only(client, internal, requirement, supervisor, admin):
    url=f'/api/internal/pending-checksheet-requirements/{requirement.id}/active?is_active=false'
    assert client.patch(url,headers=internal,json={'actor_user_id':supervisor.id}).status_code == 403
    response=client.patch(url,headers=internal,json={'actor_user_id':admin.id})
    assert response.status_code == 200, response.text
