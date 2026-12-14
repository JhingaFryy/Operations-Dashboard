"""Regression guard: the BL-DCMS test suite must never contact a real Operations Dashboard.

tests/conftest.py's autouse `forbid_real_network` fixture leaves the OD integration unconfigured
by default and fails any real HTTP transport call or TCP socket connection. These tests prove the
guard is active, so a future test that forgets to fake the integration fails instead of silently
calling the live service on this host.
"""

import socket

import httpx
import pytest

from app.services import operations_dashboard_client as client_module



def test_od_integration_is_unconfigured_by_default():
    assert client_module._base_url() is None
    assert client_module._api_key() is None
    # Unconfigured => the client short-circuits without any network I/O.
    assert client_module.reconcile_shed_visit(501) is False


def test_real_http_call_to_local_od_is_blocked():
    with pytest.raises(AssertionError, match="test attempted a real"):
        httpx.post("http://127.0.0.1:8321/api/internal/shed-visits/501/reconcile-checksheet-stages")


def test_configured_client_without_a_fake_is_blocked_not_sent(monkeypatch):
    monkeypatch.setenv("OPERATIONS_DASHBOARD_BASE_URL", "http://127.0.0.1:8321")
    monkeypatch.setenv("OPERATIONS_INTERNAL_API_KEY", "test-key")
    with pytest.raises(AssertionError, match="test attempted a real"):
        httpx.get("http://127.0.0.1:8321/api/internal/shed-visits/active")


def test_raw_socket_connection_is_blocked():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(AssertionError, match="test attempted a real"):
            sock.connect(("127.0.0.1", 8321))
    finally:
        sock.close()
