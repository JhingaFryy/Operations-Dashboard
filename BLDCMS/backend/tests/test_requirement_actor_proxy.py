from types import SimpleNamespace
import httpx
import pytest
from app.api import pending_requirements as routes
from app.services import operations_dashboard_client as client
from test_operations_dashboard_client import _configure


def test_proxy_passes_authenticated_actor_not_body_actor(monkeypatch):
    captured = {}
    monkeypatch.setattr(client, 'set_requirement_required', lambda *a, **kw: captured.update(kw))
    routes.set_requirement_required(2304, False, {'remark': 'Not needed', 'actor_user_id': 999}, SimpleNamespace(id=17))
    assert captured == {'remark': 'Not needed', 'actor_user_id': 17}


@pytest.mark.parametrize('active', [False, True])
def test_transport_sends_actor_for_both_overrides(monkeypatch, active):
    _configure(monkeypatch)
    captured = {}
    def request(*a, **kw):
        captured.update(kw)
        return httpx.Response(200, json={})
    monkeypatch.setattr(httpx, 'request', request)
    if active:
        client.set_requirement_active(2304, False, actor_user_id=17)
    else:
        client.set_requirement_required(2304, False, 'Not needed', actor_user_id=17)
    assert captured['json']['actor_user_id'] == 17


def test_scope_refusal_is_relayed_but_bad_internal_key_is_not(monkeypatch):
    _configure(monkeypatch)
    detail = {'code': 'REQUIREMENT_OUTSIDE_SECTION', 'message': 'Own section only'}
    monkeypatch.setattr(httpx, 'request', lambda *a, **kw: httpx.Response(403, json={'detail': detail}))
    with pytest.raises(client.OperationsDashboardRequestRejected) as error:
        client.set_requirement_required(2304, False, actor_user_id=17)
    assert error.value.detail == detail
    monkeypatch.setattr(httpx, 'request', lambda *a, **kw: httpx.Response(403, json={'detail': 'Invalid internal API key'}))
    with pytest.raises(client.OperationsDashboardIntegrationError):
        client.set_requirement_required(2304, False, actor_user_id=17)
