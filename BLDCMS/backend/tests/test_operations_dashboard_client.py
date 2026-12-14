"""BL-DCMS Integration Phase 5B.4B: unit tests for the outbound Operations Dashboard client
(app/services/operations_dashboard_client.py) - the small module reconcile_shed_visit() lives in.

No database and no real HTTP call anywhere in this file - httpx.post is monkeypatched per test.
"""

import httpx
import pytest

from app.services import operations_dashboard_client as client_module

BASE_URL = "http://127.0.0.1:8321"
API_KEY = "test-operations-internal-key-not-for-production"


def _configure(monkeypatch, base_url=BASE_URL, api_key=API_KEY, timeout=None):
    monkeypatch.setenv("OPERATIONS_DASHBOARD_BASE_URL", base_url) if base_url is not None else monkeypatch.delenv(
        "OPERATIONS_DASHBOARD_BASE_URL", raising=False
    )
    monkeypatch.setenv("OPERATIONS_INTERNAL_API_KEY", api_key) if api_key is not None else monkeypatch.delenv(
        "OPERATIONS_INTERNAL_API_KEY", raising=False
    )
    if timeout is not None:
        monkeypatch.setenv("OPERATIONS_DASHBOARD_TIMEOUT_SECONDS", str(timeout))
    else:
        monkeypatch.delenv("OPERATIONS_DASHBOARD_TIMEOUT_SECONDS", raising=False)


class _FakeResponse:
    def __init__(self, status_code):
        self.status_code = status_code


# --------------------------------------------------------------------------- callback trigger --


def test_posts_to_the_correct_url_with_no_body_and_the_internal_key_header(monkeypatch):
    _configure(monkeypatch)
    captured = {}

    def _fake_post(url, headers=None, timeout=None, **kwargs):
        captured["url"] = url
        captured["headers"] = headers
        captured["timeout"] = timeout
        captured["kwargs"] = kwargs
        return _FakeResponse(200)

    monkeypatch.setattr(httpx, "post", _fake_post)

    result = client_module.reconcile_shed_visit(501)

    assert result is True
    assert captured["url"] == f"{BASE_URL}/api/internal/shed-visits/501/reconcile-checksheet-stages"
    assert captured["headers"] == {"X-Internal-API-Key": API_KEY}
    # No request body: only url/headers/timeout are passed to httpx.post.
    assert captured["kwargs"] == {}


def test_uses_configured_base_url_and_timeout(monkeypatch):
    _configure(monkeypatch, base_url="http://dashboard.internal:9000/", timeout=2.5)
    captured = {}

    def _fake_post(url, headers=None, timeout=None, **kwargs):
        captured["url"] = url
        captured["timeout"] = timeout
        return _FakeResponse(200)

    monkeypatch.setattr(httpx, "post", _fake_post)

    client_module.reconcile_shed_visit(501)

    # A trailing slash on the configured base URL must not produce a double slash.
    assert captured["url"] == "http://dashboard.internal:9000/api/internal/shed-visits/501/reconcile-checksheet-stages"
    assert captured["timeout"] == 2.5


def test_default_timeout_used_when_not_configured(monkeypatch):
    _configure(monkeypatch, timeout=None)
    captured = {}

    def _fake_post(url, headers=None, timeout=None, **kwargs):
        captured["timeout"] = timeout
        return _FakeResponse(200)

    monkeypatch.setattr(httpx, "post", _fake_post)

    client_module.reconcile_shed_visit(501)

    assert captured["timeout"] == client_module.DEFAULT_TIMEOUT_SECONDS


# ------------------------------------------------------------------------------ config missing --


def test_missing_base_url_disables_callback_without_raising(monkeypatch, caplog):
    _configure(monkeypatch, base_url=None, api_key=API_KEY)
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: pytest.fail("must not attempt an HTTP call"))

    result = client_module.reconcile_shed_visit(501)

    assert result is False


def test_missing_api_key_disables_callback_without_raising(monkeypatch, caplog):
    _configure(monkeypatch, base_url=BASE_URL, api_key=None)
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: pytest.fail("must not attempt an HTTP call"))

    result = client_module.reconcile_shed_visit(501)

    assert result is False


def test_both_missing_disables_callback_without_raising(monkeypatch):
    _configure(monkeypatch, base_url=None, api_key=None)
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: pytest.fail("must not attempt an HTTP call"))

    assert client_module.reconcile_shed_visit(501) is False


# -------------------------------------------------------------------------------- failure isolation --


def test_timeout_returns_false_and_does_not_raise(monkeypatch):
    _configure(monkeypatch)

    def _raise_timeout(*a, **kw):
        raise httpx.TimeoutException("timed out")

    monkeypatch.setattr(httpx, "post", _raise_timeout)

    assert client_module.reconcile_shed_visit(501) is False


def test_connection_refused_returns_false_and_does_not_raise(monkeypatch):
    _configure(monkeypatch)

    def _raise_connect_error(*a, **kw):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "post", _raise_connect_error)

    assert client_module.reconcile_shed_visit(501) is False


def test_dashboard_401_returns_false_and_does_not_raise(monkeypatch):
    _configure(monkeypatch)
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: _FakeResponse(401))

    assert client_module.reconcile_shed_visit(501) is False


def test_dashboard_500_returns_false_and_does_not_raise(monkeypatch):
    _configure(monkeypatch)
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: _FakeResponse(500))

    assert client_module.reconcile_shed_visit(501) is False


def test_success_status_returns_true(monkeypatch):
    _configure(monkeypatch)
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: _FakeResponse(200))

    assert client_module.reconcile_shed_visit(501) is True


# ------------------------------------------------------------------------------------- security --


def test_api_key_never_appears_in_a_raised_exception(monkeypatch):
    """reconcile_shed_visit never raises at all (that is the whole point), but this locks in that
    guarantee wouldn't ever leak the key through an exception message either, in case a future
    change reintroduces a raise somewhere in this function."""
    _configure(monkeypatch)

    def _raise_connect_error(*a, **kw):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "post", _raise_connect_error)

    try:
        client_module.reconcile_shed_visit(501)
    except Exception as exc:  # pragma: no cover - should never happen
        assert API_KEY not in str(exc)


def test_api_key_never_appears_in_log_output(monkeypatch, caplog):
    _configure(monkeypatch)

    def _raise_connect_error(*a, **kw):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "post", _raise_connect_error)

    with caplog.at_level("WARNING"):
        client_module.reconcile_shed_visit(501)

    for record in caplog.records:
        assert API_KEY not in record.getMessage()
        assert API_KEY not in str(record.__dict__)


def test_api_key_never_appears_in_log_output_on_config_missing(monkeypatch, caplog):
    _configure(monkeypatch, base_url=None, api_key=API_KEY)

    with caplog.at_level("WARNING"):
        client_module.reconcile_shed_visit(501)

    for record in caplog.records:
        assert API_KEY not in record.getMessage()


def test_api_key_never_appears_in_log_output_on_http_error_response(monkeypatch, caplog):
    _configure(monkeypatch)
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: _FakeResponse(401))

    with caplog.at_level("WARNING"):
        client_module.reconcile_shed_visit(501)

    for record in caplog.records:
        assert API_KEY not in record.getMessage()


# ------------------------------------------------------------- fetch_active_shed_visits (5B.4C) --
# Unlike reconcile_shed_visit() above (fire-and-forget, never raises), this backs a synchronous
# human request (GET /shed-visits/active) and must never swallow a failure into a falsy/empty
# return value - every failure mode raises OperationsDashboardIntegrationError instead.


class _FakeGetResponse:
    def __init__(self, status_code, json_body=None, raise_on_json=False):
        self.status_code = status_code
        self._json_body = json_body
        self._raise_on_json = raise_on_json

    def json(self):
        if self._raise_on_json:
            raise ValueError("invalid json")
        return self._json_body


def test_fetch_sends_correct_url_and_internal_api_key_header(monkeypatch):
    _configure(monkeypatch)
    captured = {}

    def _fake_get(url, headers=None, params=None, timeout=None, **kwargs):
        captured["url"] = url
        captured["headers"] = headers
        captured["params"] = params
        captured["timeout"] = timeout
        return _FakeGetResponse(200, json_body=[])

    monkeypatch.setattr(httpx, "get", _fake_get)

    result = client_module.fetch_active_shed_visits()

    assert result == []
    assert captured["url"] == f"{BASE_URL}/api/internal/shed-visits/active"
    assert captured["headers"] == {"X-Internal-API-Key": API_KEY}
    assert captured["params"] is None


def test_fetch_forwards_schedule_family_query_param(monkeypatch):
    _configure(monkeypatch)
    captured = {}

    def _fake_get(url, headers=None, params=None, timeout=None, **kwargs):
        captured["params"] = params
        return _FakeGetResponse(200, json_body=[])

    monkeypatch.setattr(httpx, "get", _fake_get)

    client_module.fetch_active_shed_visits(schedule_family="MINOR")

    assert captured["params"] == {"schedule_family": "MINOR"}


def test_fetch_returns_parsed_list_on_success(monkeypatch):
    _configure(monkeypatch)
    body = [
        {
            "shed_visit_id": 501,
            "loco_number": "39126",
            "schedule_family": "MINOR",
            "schedule_variant": "IA",
            "status": "IN_PROGRESS",
            "arrival_at": "2026-09-04T10:00:00+00:00",
        }
    ]
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: _FakeGetResponse(200, json_body=body))

    result = client_module.fetch_active_shed_visits()

    assert result == body


def test_fetch_missing_config_raises_integration_error(monkeypatch):
    _configure(monkeypatch, base_url=None, api_key=API_KEY)
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: pytest.fail("must not attempt an HTTP call"))

    with pytest.raises(client_module.OperationsDashboardIntegrationError):
        client_module.fetch_active_shed_visits()


def test_fetch_connection_failure_raises_integration_error_not_empty_list(monkeypatch):
    _configure(monkeypatch)

    def _raise_connect_error(*a, **kw):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "get", _raise_connect_error)

    with pytest.raises(client_module.OperationsDashboardIntegrationError):
        client_module.fetch_active_shed_visits()


def test_fetch_timeout_raises_integration_error_not_empty_list(monkeypatch):
    _configure(monkeypatch)

    def _raise_timeout(*a, **kw):
        raise httpx.TimeoutException("timed out")

    monkeypatch.setattr(httpx, "get", _raise_timeout)

    with pytest.raises(client_module.OperationsDashboardIntegrationError):
        client_module.fetch_active_shed_visits()


def test_fetch_non_2xx_response_raises_integration_error_not_empty_list(monkeypatch):
    _configure(monkeypatch)
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: _FakeGetResponse(500))

    with pytest.raises(client_module.OperationsDashboardIntegrationError):
        client_module.fetch_active_shed_visits()


def test_fetch_malformed_json_body_raises_integration_error_not_empty_list(monkeypatch):
    _configure(monkeypatch)
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: _FakeGetResponse(200, raise_on_json=True))

    with pytest.raises(client_module.OperationsDashboardIntegrationError):
        client_module.fetch_active_shed_visits()


def test_fetch_unexpected_shape_raises_integration_error_not_empty_list(monkeypatch):
    _configure(monkeypatch)
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: _FakeGetResponse(200, json_body={"not": "a list"}))

    with pytest.raises(client_module.OperationsDashboardIntegrationError):
        client_module.fetch_active_shed_visits()


def test_fetch_api_key_never_appears_in_raised_exception_message(monkeypatch):
    _configure(monkeypatch)

    def _raise_connect_error(*a, **kw):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "get", _raise_connect_error)

    with pytest.raises(client_module.OperationsDashboardIntegrationError) as exc_info:
        client_module.fetch_active_shed_visits()

    assert API_KEY not in str(exc_info.value)


def test_fetch_api_key_never_appears_in_log_output(monkeypatch, caplog):
    _configure(monkeypatch)
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: _FakeGetResponse(500))

    with caplog.at_level("WARNING"):
        with pytest.raises(client_module.OperationsDashboardIntegrationError):
            client_module.fetch_active_shed_visits()

    for record in caplog.records:
        assert API_KEY not in record.getMessage()
