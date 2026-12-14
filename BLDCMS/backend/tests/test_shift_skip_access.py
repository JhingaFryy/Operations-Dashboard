from types import SimpleNamespace as NS
import re

import pytest
from fastapi import HTTPException

from app.security.dependencies import can_skip_test_before, require_test_before_skip
from app.api.pending_requirements import skip_test_before, SkipTestBeforeBody


def _user(role, code=None, name=None, active=True, uid=17):
    section = None if code is None and name is None else NS(code=code, name=name)
    return NS(id=uid, role=role, is_active=active, section=section)


@pytest.mark.parametrize('user,allowed', [
    (_user('Admin'), True),                                    # Admin, no section
    (_user('Admin', 'M1-HR', 'M1-HR'), True),                  # Admin regardless of section
    (_user('Supervisor', 'SHIFT', 'SHIFT'), True),
    (_user('Supervisor', 'SHIFT', 'Shift Operations'), True),  # renamed section, code still SHIFT
    (_user('Supervisor', 'shift ', 'x'), True),                # code compared trimmed, case-insensitive
    (_user('Supervisor', 'M1-HR', 'M1-HR'), False),
    (_user('Supervisor', 'PPIO', 'PPIO'), False),
    (_user('Supervisor', 'XYZ', 'SHIFT'), False),              # named SHIFT, other code: no permission
    (_user('Supervisor', None, 'SHIFT'), False),               # display name alone never grants it
    (_user('Supervisor', None, None), False),
    (_user('Technician', 'SHIFT', 'SHIFT'), False),
    (_user('Supervisor', 'SHIFT', 'SHIFT', active=False), False),
    (_user('Admin', active=False), False),
])
def test_skip_roles(user, allowed):
    assert can_skip_test_before(user) is allowed
    if allowed:
        assert require_test_before_skip(user) is user
    else:
        with pytest.raises(HTTPException) as exc:
            require_test_before_skip(user)
        assert exc.value.status_code == 403


@pytest.mark.parametrize('role,code', [('Supervisor', 'SHIFT'), ('Admin', None)])
def test_reason_is_required_for_every_role(role, code, monkeypatch):
    calls = []
    monkeypatch.setattr('app.api.pending_requirements.operations_dashboard_client.skip_test_before',
                        lambda *a, **k: calls.append((a, k)) or {})
    for body in (None, SkipTestBeforeBody(reason=None), SkipTestBeforeBody(reason='   ')):
        with pytest.raises(HTTPException) as exc:
            skip_test_before(44, body, _user(role, code, code))
        assert exc.value.status_code == 422
    assert calls == []  # nothing is forwarded without a reason


def test_forwards_authenticated_actor_reason_and_request_id(monkeypatch):
    calls = []
    monkeypatch.setattr('app.api.pending_requirements.operations_dashboard_client.skip_test_before',
                        lambda *a, **k: calls.append((a, k)) or {})
    skip_test_before(44, SkipTestBeforeBody(reason=' Operational exception '), _user('Supervisor', 'SHIFT', 'SHIFT'))
    (args, kwargs), = calls
    assert args == (44, 17, 'Operational exception')
    assert re.fullmatch(r'bl-[0-9a-f-]{36}', kwargs['request_id'])


def test_client_sends_request_id_to_operations_dashboard(monkeypatch):
    from app.services import operations_dashboard_client as client
    sent = []
    monkeypatch.setattr(client, '_dashboard_request', lambda *a, **k: sent.append((a, k)) or {})
    client.skip_test_before(44, 17, 'why', request_id='bl-x')
    (args, kwargs), = sent
    assert args[1] == '/api/internal/shed-visits/44/stages/test-before/skip'
    assert kwargs['json_body'] == {'actor_user_id': 17, 'reason': 'why', 'request_id': 'bl-x'}
