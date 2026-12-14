"""Exercise real JWT/session dependencies through HTTP; no production DB or network."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from main import app
from app.database.base import Base
from app.database.database import get_db
from app.models.user import User
from app.models.user_session import UserSession
from app.schemas.user import UserCreate, UserUpdate, UserResponse
from app.security.dependencies import get_current_user, get_current_user_and_session
from app.security.jwt import create_access_token
from app.security.mcp_reader import MCP_READER_ROUTES, enforce_mcp_reader_access
from app.services import operations_dashboard_client, user_service
from app.domain.section_capability import can_perform_checksheet_work


# The installed FastAPI uses lazy included routers; OpenAPI expands those routers.
DENIED_ROUTES = [
    (method.upper(), path)
    for path, operations in app.openapi()['paths'].items()
    for method, operation in operations.items()
    if isinstance(operation, dict)
    and any('HTTPBearer' in requirement for requirement in operation.get('security', []))
    and (method.upper(), path) not in MCP_READER_ROUTES
]
assert len(DENIED_ROUTES) > 50, 'Authorization route inventory must not silently be empty'


@pytest.fixture
def client_db():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    user = User(employee_id='MCP_TEST', name='Test MCP', mobile='0000000000',
                role='MCP Reader', is_active=True, password_hash='unused')
    db.add(user)
    db.flush()
    db.add(UserSession(user_id=user.id, jti='reader-test', device_type='WEB',
                       expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
    db.commit()
    # Deliberately misleading token role proves the database role controls authorization.
    token = create_access_token({'sub': user.employee_id, 'jti': 'reader-test', 'role': 'Admin'})
    def override_db():
        yield db
    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            client.headers['Authorization'] = f'Bearer {token}'
            yield client, db, user
    finally:
        app.dependency_overrides.clear()
        db.close()
        engine.dispose()


@pytest.mark.parametrize('method,path', DENIED_ROUTES)
def test_reader_denied_every_other_protected_route(client_db, method, path):
    import re
    concrete = re.sub(r'\{[^}]+\}', '1', path)
    response = client_db[0].request(method, concrete, json={})
    assert response.status_code == 403, (method, path, response.text)
    assert response.json()['detail'] == 'MCP Reader cannot access this operation'


def test_read_all_sections_and_filter(client_db, monkeypatch):
    client, db, user = client_db
    seen = []
    def visits(schedule_family=None):
        seen.append(schedule_family)
        return [dict(shed_visit_id=101, loco_number='TEST1', schedule_family='MINOR',
                     schedule_variant='IA', status='IN_PROGRESS', arrival_at='2026-10-13T01:00:00Z')]
    monkeypatch.setattr(operations_dashboard_client, 'fetch_active_shed_visits', visits)
    result = client.get('/shed-visits/active?schedule_family=MINOR')
    assert result.status_code == 200, result.text
    assert result.json()[0]['shed_visit_id'] == 101
    assert seen == ['MINOR']
    assert user.section_id is None
    profile = client.get('/auth/me')
    assert profile.status_code == 200, profile.text
    assert profile.json()['role'] == 'MCP Reader'
    assert profile.json()['capabilities']['can_perform_checksheet_work'] is False


def test_inactive_reader_rejected(client_db):
    client, db, user = client_db
    user.is_active = False
    db.commit()
    assert client.get('/auth/me').status_code == 401
    assert client.get('/shed-visits/active').status_code == 401


def test_logout_revokes_reader_session(client_db):
    client, db, user = client_db
    assert client.post('/auth/logout').status_code == 200
    assert client.get('/auth/me').status_code == 401


def test_missing_token_is_not_authenticated(client_db):
    client = client_db[0]
    client.headers.pop('Authorization')
    assert client.get('/shed-visits/active').status_code in (401, 403)


def test_default_deny_and_existing_roles_unchanged():
    for role in ('Admin', 'Supervisor', 'Technician'):
        enforce_mcp_reader_access(SimpleNamespace(role=role), None)
    reader = SimpleNamespace(role='MCP Reader', is_active=True)
    with pytest.raises(HTTPException) as exc:
        enforce_mcp_reader_access(reader, None)
    assert exc.value.status_code == 403
    assert not can_perform_checksheet_work(reader)


def test_create_reader_login_and_admin_management(client_db):
    client, db, existing = client_db
    data = UserCreate(employee_id='NEW_MCP', name='New MCP', mobile='0000000001',
                      role='MCP Reader', password='test-only-password')
    user = user_service.create_user(db, data)
    assert user.section_id is None
    assert UserResponse.model_validate(user).role == 'MCP Reader'
    client.headers.pop('Authorization')
    response = client.post('/auth/login', json={'employee_id':'NEW_MCP', 'password':'test-only-password'})
    assert response.status_code == 200, response.text
    client.headers['Authorization'] = 'Bearer ' + response.json()['access_token']
    assert client.get('/auth/me').status_code == 200
    assert client.post('/users/', json=data.model_dump()).status_code == 403
    # No section can be attached even through the service layer.
    with pytest.raises(HTTPException):
        user_service.update_user(db, user.id, UserUpdate(section_id=1))
    with pytest.raises(HTTPException):
        user_service.create_user(db, data.model_copy(update={'employee_id':'BAD', 'mobile':'0000000002', 'section_id':1}))


def test_conversion_clears_section_and_restricts_existing_session(client_db):
    from app.models.section import Section
    client, db, user = client_db
    section = Section(name='MCP test section', code='TEST_MCP')
    db.add(section)
    db.flush()
    user.role = 'Admin'
    user.section_id = section.id
    db.commit()
    assert client.get('/users/').status_code == 200
    user_service.update_user(db, user.id, UserUpdate(role='MCP Reader'))
    assert user.section_id is None
    assert client.get('/users/').status_code == 403
    assert client.get('/auth/me').status_code == 200


def test_admin_can_create_reader_via_api(client_db):
    client, db, user = client_db
    user.role = 'Admin'
    db.commit()
    result = client.post('/users/', json={
        'employee_id': 'API_MCP', 'name': 'API reader', 'mobile': '0000000003',
        'role': 'MCP Reader', 'password': 'test-only-password', 'section_id': None,
    })
    assert result.status_code == 200, result.text
    assert result.json()['role'] == 'MCP Reader'
    assert result.json()['section_id'] is None
