"""Shared test fixtures for the production-reset phase.

From the reset onward create_checksheet() requires every new checksheet to belong to a CURRENT
ACTIVE shed visit (checksheet_service._ensure_active_shed_visit_ownership). BL-DCMS resolves
active visits over the Operations Dashboard integration boundary, not from a local table - and
these unit tests run against an in-memory SQLite schema built from Base.metadata, which has no
`shed_visits` table at all - so the gate cannot be satisfied naturally here.

The pre-existing checksheet tests were written to prove OTHER things (status lifecycle,
reconciliation callbacks, list filtering, cross-section authorization) and reuse the same visit
ids across tests with deliberately different locomotives and schedule variants, so no single
stubbed active-visit list can satisfy all of them. Rather than distort those tests to carry
visit plumbing they are not about, this autouse fixture bypasses the ownership gate for them.

The gate itself is NOT left untested: tests/test_active_shed_visit_ownership.py exercises the
real _ensure_active_shed_visit_ownership against the real create_checksheet, including every
rejection path, and opts out of this fixture via the `real_visit_ownership` marker.
"""

import os
import secrets
import tempfile
from pathlib import Path

import pytest

# Importing the application configures logging, and app.core.logging writes to backend/logs unless
# told otherwise - which on this deployment IS the live log directory. Point it at a throwaway
# directory before anything imports the app, so a test run never appends to production logs.
os.environ.setdefault(
    "BLDCMS_LOG_DIR",
    tempfile.mkdtemp(prefix="bldcms-test-logs-"),
)
Path(os.environ["BLDCMS_LOG_DIR"]).mkdir(parents=True, exist_ok=True)

# The SAME protection for the database. Importing the application imports app.database.database,
# which connects and runs Base.metadata.create_all() AT IMPORT TIME. That module used to fall back to
# a hardcoded production connection string when DATABASE_URL was unset, so a bare `pytest` silently
# ran create_all() against the live database. The fallback is gone (it now refuses to start without
# DATABASE_URL); this makes a bare `pytest` work again by defaulting to a throwaway SQLite file, and
# refuses outright to run the suite against anything that is not SQLite - including a DATABASE_URL a
# developer happens to have exported in their shell.
os.environ.setdefault(
    "DATABASE_URL",
    "sqlite:///" + str(Path(tempfile.mkdtemp(prefix="bldcms-test-db-")) / "test.db"),
)
if not os.environ["DATABASE_URL"].startswith("sqlite") and os.environ.get(
    "BLDCMS_ALLOW_NON_SQLITE_TESTS"
) != "1":
    raise pytest.UsageError(
        "Refusing to run the test suite: DATABASE_URL is not SQLite. The application runs "
        "create_all() against it at import time. Unset DATABASE_URL to use a throwaway SQLite "
        "database, or set BLDCMS_ALLOW_NON_SQLITE_TESTS=1 for a deliberate non-SQLite run."
    )

# app.security.jwt refuses to import without JWT_SECRET_KEY - there is no built-in default key any
# more (the old one lived in source, which made every token it signed forgeable). The suite gets a
# fresh random key per run: nothing in the tests depends on a particular key, and a per-run key also
# proves no test quietly relies on a value baked into the source.
os.environ.setdefault("JWT_SECRET_KEY", secrets.token_hex(32))

from app.services import checksheet_service as _checksheet_service  # noqa: E402


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "real_submission_scope: run against the real submit-time scope guard (PPIO planning) "
        "instead of the autouse bypass in conftest.",
    )
    config.addinivalue_line(
        "markers",
        "real_visit_ownership: run against the real active-shed-visit ownership gate "
        "instead of the autouse bypass in conftest.",
    )
    config.addinivalue_line(
        "markers",
        "real_frozen_package_client: call the real Operations Dashboard frozen-package client "
        "(with its HTTP faked) instead of the autouse 'no package yet' answer.",
    )
    config.addinivalue_line(
        "markers",
        "real_maintenance_state_client: call the real Operations Dashboard maintenance-state client "
        "instead of the autouse 'maintenance complete' answer.",
    )


@pytest.fixture(autouse=True)
def no_frozen_work_package_by_default(request, monkeypatch):
    """A MINOR visit's frozen work package comes from Operations Dashboard
    (app/services/frozen_work_package.py). Tests that are not about it see "no package yet", i.e. the
    visit resolves live configuration exactly as before; tests about frozen scope set their own
    answer, and `real_frozen_package_client` opts out to exercise the HTTP client itself."""
    if request.node.get_closest_marker("real_frozen_package_client"):
        return
    from app.services import operations_dashboard_client

    monkeypatch.setattr(operations_dashboard_client, "fetch_frozen_work_package",
                        lambda shed_visit_id: {"shed_visit_id": shed_visit_id, "frozen": False, "requirements": []})


@pytest.fixture(autouse=True)
def maintenance_complete_by_default(request, monkeypatch):
    """Migration 091 / gate B3: Test After final submission and signing consult Operations Dashboard's
    maintenance state. Tests that are not about it see a state that is complete exactly when the visit they
    report has its inspection completed (one fixed digest each); tests about B3 set their own answer, and
    `real_maintenance_state_client` opts out to exercise the HTTP client itself."""
    if request.node.get_closest_marker("real_maintenance_state_client"):
        return
    from app.services import operations_dashboard_client

    def default_state(shed_visit_id):
        # Mirrors the pre-B3 proxy exactly: complete only when the visit the test reports says
        # inspection_completed is True;
        # a visit the test does not report at all counts as complete.
        complete = True
        try:
            for v in operations_dashboard_client.fetch_active_shed_visits() or []:
                get = v.get if isinstance(v, dict) else (lambda k, d=None, _v=v: getattr(_v, k, d))
                if get("shed_visit_id") == shed_visit_id:
                    complete = get("inspection_completed") is True
        except Exception:
            pass
        return {"shed_visit_id": shed_visit_id, "complete": complete,
                "digest": "m1:conftest-complete" if complete else "m1:conftest-incomplete",
                "inspection_stage_status": "COMPLETED" if complete else "IN_PROGRESS",
                "unresolved_booking_ids": [], "reasons": [] if complete else ["INSPECTION_NOT_COMPLETED"]}

    monkeypatch.setattr(operations_dashboard_client, "fetch_maintenance_state", default_state)


@pytest.fixture(autouse=True)
def bypass_active_visit_ownership(request, monkeypatch):
    if request.node.get_closest_marker("real_visit_ownership"):
        return
    monkeypatch.setattr(
        _checksheet_service, "_ensure_active_shed_visit_ownership", lambda db, checksheet: None
    )


@pytest.fixture(autouse=True)
def bypass_submission_scope_guard(request, monkeypatch):
    """PPIO centralized planning (2026-11-26) added a submit-time scope guard
    (app/services/visit_schedule_scope.ensure_submission_in_scope) that asks Operations Dashboard for
    the visit's current schedule and frozen package. Exactly like the creation ownership gate above,
    the pre-existing submission tests carry no visit plumbing, so it is bypassed for them.

    It is NOT left untested: tests/test_ppio_planning_phase1.py runs the real guard (planned, schedule
    changed, unplanned, requirement deactivated, Optional/AMC, Operations Dashboard down, closed visit,
    no package) by opting out with the `real_submission_scope` marker."""
    if request.node.get_closest_marker("real_submission_scope"):
        return
    from app.services import visit_schedule_scope

    monkeypatch.setattr(visit_schedule_scope, "ensure_submission_in_scope", lambda db, header: None)


# --------------------------------------------------------------------------- network isolation --
# The BL-DCMS suite must NEVER reach a real Operations Dashboard (or anything else) over the
# network. It once did: tests that configured OPERATIONS_DASHBOARD_BASE_URL=http://127.0.0.1:8321
# without faking every HTTP call on the path sent real, (fortunately) unauthenticated requests to
# the LIVE production OD on this server. Two layers, both autouse and test-only:
#   1. the OD integration starts every test UNCONFIGURED (no base URL / key in the environment), so
#      a test must opt in explicitly to exercise the client at all;
#   2. any attempt to open a real socket or send through httpx's real transport fails the test
#      loudly. Tests that fake httpx.post/get/request themselves never reach either.
# Production code is not touched - this is fixture-only.

import socket as _socket

import httpx as _httpx


class RealNetworkCallAttempted(AssertionError):
    pass


@pytest.fixture(autouse=True)
def forbid_real_network(monkeypatch):
    for name in ("OPERATIONS_DASHBOARD_BASE_URL", "OPERATIONS_INTERNAL_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    def _blocked_transport(self, request):
        raise RealNetworkCallAttempted(f"test attempted a real HTTP call: {request.method} {request.url}")

    def _blocked_connect(self, address):
        if self.family in (_socket.AF_INET, _socket.AF_INET6):
            raise RealNetworkCallAttempted(f"test attempted a real socket connection to {address!r}")
        return _real_connect(self, address)

    _real_connect = _socket.socket.connect
    monkeypatch.setattr(_httpx.HTTPTransport, "handle_request", _blocked_transport)
    monkeypatch.setattr(_socket.socket, "connect", _blocked_connect)
