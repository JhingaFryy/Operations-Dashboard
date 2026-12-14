"""BL-DCMS Integration Phase 5B.4B (extended): Operations Dashboard now treats a checksheet's
SUBMITTED/UNDER_REVIEW/APPROVED lifecycle status as "satisfying" for shed-visit maintenance
purposes, and REJECTED (after having previously been SUBMITTED/UNDER_REVIEW) as a regression back
to "not satisfying". Before this phase, BL-DCMS only ever notified Operations Dashboard
(reconcile_shed_visit) after a checksheet reached APPROVED (see
tests/test_dashboard_reconciliation_callback.py) - leaving Dashboard's cached state stale for every
other status-changing transition. This file covers the newly-added notification points in
app/services/checksheet_service.py: change_checksheet_status() (SUBMITTED, UNDER_REVIEW, REJECTED)
and create_checksheet()'s "create already-SUBMITTED" path - see
_notify_dashboard_of_lifecycle_change() in that module.

Same in-memory SQLite fixture pattern as tests/test_checksheet_visit_integration.py and
tests/test_dashboard_reconciliation_callback.py - service functions called directly, no production
database touched, no real HTTP call anywhere in this file.
"""

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability  # noqa: F401
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.notification import Notification  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import (
    ChecksheetHeaderCreate,
    ChecksheetHeaderUpdate,
    ChecksheetStatus,
    ChecksheetStatusUpdate,
)
from app.services import checksheet_service as service_module


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


def _make_admin(db_session, employee_id="ADM1"):
    user = User(
        employee_id=employee_id, name="Admin", mobile=f"9{employee_id[-9:].zfill(9)}",
        email=None, password_hash="x", role="Admin", is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _make_locomotive(db_session, id=1, loco_number="39126"):
    loco = Locomotive(id=id, loco_number=loco_number, loco_model="WAG9HC", technology="3_PHASE", is_active=True)
    db_session.add(loco)
    db_session.commit()
    return loco


def _make_section(db_session, id=1, name="M4-HR"):
    section = Section(id=id, name=name)
    db_session.add(section)
    db_session.commit()
    return section


def _make_template(db_session, id=1, section_id=1):
    template = ChecksheetTemplate(
        id=id, template_code=f"TMPL-{id}", version=1, equipment_id=None, section_id=section_id,
        technology="3_PHASE", template_name="Common Page", is_active=True,
    )
    db_session.add(template)
    db_session.commit()
    # The TB/TA performa must also be CONFIGURED for the schedules these tests file it under:
    # create resolves stage templates through checksheet_template_applicability, the same resolver
    # the work list uses (app/services/checksheet_eligibility_service.py).
    for variant in ("IA", "IB"):
        for stage in ("TEST_BEFORE", "TEST_AFTER"):
            db_session.add(ChecksheetTemplateApplicability(
                template_id=id, schedule_family="MINOR", schedule_variant=variant,
                workflow_stage_type=stage, is_required=True, is_active=True))
    db_session.commit()
    return template


def _standard_fixtures(db_session):
    admin = _make_admin(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_template(db_session)
    return admin


def _create_draft(db_session, admin, **integration_fields):
    payload = ChecksheetHeaderCreate(
        locomotive_id=1, section_id=1, template_id=1, work_type="IOH", values=[], **integration_fields,
    )
    return service_module.create_checksheet(db_session, payload, admin)


def _spy_reconcile(monkeypatch, result=True):
    calls = []

    def _fake(shed_visit_id):
        calls.append(shed_visit_id)
        return result

    monkeypatch.setattr(service_module, "reconcile_shed_visit", _fake)
    return calls


def _submit(db_session, header_id, admin):
    return service_module.change_checksheet_status(
        db_session, header_id, ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), admin,
    )


def _move_to_under_review(db_session, header_id, admin):
    return service_module.change_checksheet_status(
        db_session, header_id, ChecksheetStatusUpdate(status=ChecksheetStatus.UNDER_REVIEW), admin,
    )


def _reject(db_session, header_id, admin, reason="Missing readings"):
    return service_module.change_checksheet_status(
        db_session, header_id, ChecksheetStatusUpdate(status=ChecksheetStatus.REJECTED, rejection_reason=reason), admin,
    )


# --------------------------------------------------------------------------------- SUBMITTED --


def test_submitted_with_shed_visit_id_triggers_callback(db_session, monkeypatch):
    admin = _standard_fixtures(db_session)
    created = _create_draft(
        db_session, admin, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )
    calls = _spy_reconcile(monkeypatch)

    result = _submit(db_session, created["id"], admin)

    assert result["status"] == "SUBMITTED"
    assert calls == [501]


def test_submitted_with_null_shed_visit_id_skips_callback_without_error(db_session, monkeypatch):
    admin = _standard_fixtures(db_session)
    created = _create_draft(db_session, admin)  # legacy: all four integration fields NULL
    calls = _spy_reconcile(monkeypatch)

    result = _submit(db_session, created["id"], admin)

    assert result["status"] == "SUBMITTED"
    assert calls == []


def test_create_checksheet_already_submitted_with_shed_visit_id_triggers_callback(db_session, monkeypatch):
    """create_checksheet can also create a checksheet already-SUBMITTED (skip DRAFT entirely) -
    that DRAFT->SUBMITTED transition must notify Dashboard exactly like change_checksheet_status's
    does."""
    admin = _standard_fixtures(db_session)
    calls = _spy_reconcile(monkeypatch)

    payload = ChecksheetHeaderCreate(
        locomotive_id=1, section_id=1, template_id=1, work_type="IOH", values=[],
        status=ChecksheetStatus.SUBMITTED,
        shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE",
    )
    result = service_module.create_checksheet(db_session, payload, admin)

    assert result["status"] == "SUBMITTED"
    assert calls == [501]


def test_create_checksheet_draft_never_calls_dashboard(db_session, monkeypatch):
    admin = _standard_fixtures(db_session)
    calls = _spy_reconcile(monkeypatch)

    _create_draft(
        db_session, admin, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )

    assert calls == []


# --------------------------------------------------------------------------------- UNDER_REVIEW --


def test_under_review_with_shed_visit_id_triggers_callback(db_session, monkeypatch):
    admin = _standard_fixtures(db_session)
    created = _create_draft(
        db_session, admin, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )
    _submit(db_session, created["id"], admin)
    calls = _spy_reconcile(monkeypatch)

    result = _move_to_under_review(db_session, created["id"], admin)

    assert result["status"] == "UNDER_REVIEW"
    assert calls == [501]


# ------------------------------------------------------------------------------------ REJECTED --


def test_rejected_triggers_callback(db_session, monkeypatch):
    admin = _standard_fixtures(db_session)
    created = _create_draft(
        db_session, admin, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )
    _submit(db_session, created["id"], admin)
    _move_to_under_review(db_session, created["id"], admin)
    calls = _spy_reconcile(monkeypatch)

    result = _reject(db_session, created["id"], admin)

    assert result["status"] == "REJECTED"
    assert calls == [501]


def test_rejected_legacy_checksheet_skips_callback(db_session, monkeypatch):
    admin = _standard_fixtures(db_session)
    created = _create_draft(db_session, admin)  # legacy
    _submit(db_session, created["id"], admin)
    _move_to_under_review(db_session, created["id"], admin)
    calls = _spy_reconcile(monkeypatch)

    result = _reject(db_session, created["id"], admin)

    assert result["status"] == "REJECTED"
    assert calls == []


# ------------------------------------------------------------------------------- resubmission --
# Follow-up: REJECTED -> SUBMITTED is now a legalized transition (a Supervisor rejection must let
# the technician correct the checksheet and resubmit it - see VALID_STATUS_TRANSITIONS and the
# submit branch of change_checksheet_status in app/services/checksheet_service.py). The generic
# status endpoint now accepts it for the same row, and - like every other transition reachable
# through change_checksheet_status - it fires the Dashboard reconciliation callback after commit.
# UNDER_REVIEW -> SUBMITTED remains invalid; only a prior REJECTED reopens submission.


def test_rejected_to_submitted_is_now_a_valid_transition_and_fires_callback(db_session, monkeypatch):
    admin = _standard_fixtures(db_session)
    created = _create_draft(
        db_session, admin, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )
    _submit(db_session, created["id"], admin)
    _move_to_under_review(db_session, created["id"], admin)
    _reject(db_session, created["id"], admin)
    calls = _spy_reconcile(monkeypatch)

    result = _submit(db_session, created["id"], admin)

    assert result["status"] == "SUBMITTED"
    assert db_session.get(ChecksheetHeader, created["id"]).status == "SUBMITTED"
    assert calls == [501]


def test_rejected_to_submitted_preserves_rejection_audit_fields(db_session, monkeypatch):
    """Resubmission reuses the same row - it must not clear the prior rejection's audit trail
    (reason/timestamp/actor), even though the checksheet is now active again."""
    admin = _standard_fixtures(db_session)
    created = _create_draft(
        db_session, admin, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )
    _submit(db_session, created["id"], admin)
    _move_to_under_review(db_session, created["id"], admin)
    _reject(db_session, created["id"], admin, reason="Missing torque readings")

    header_before = db_session.get(ChecksheetHeader, created["id"])
    assert header_before.rejection_reason == "Missing torque readings"
    assert header_before.rejected_at is not None
    assert header_before.rejected_by == admin.id

    _submit(db_session, created["id"], admin)

    header_after = db_session.get(ChecksheetHeader, created["id"])
    assert header_after.status == "SUBMITTED"
    assert header_after.rejection_reason == "Missing torque readings"
    assert header_after.rejected_at is not None
    assert header_after.rejected_by == admin.id

    # And the audit trail survives moving further along the lifecycle too.
    _move_to_under_review(db_session, created["id"], admin)
    header_further = db_session.get(ChecksheetHeader, created["id"])
    assert header_further.status == "UNDER_REVIEW"
    assert header_further.rejection_reason == "Missing torque readings"


def test_under_review_to_submitted_is_still_an_invalid_transition_and_fires_no_callback(db_session, monkeypatch):
    """Only a prior REJECTED reopens submission - UNDER_REVIEW must not be treated the same way."""
    admin = _standard_fixtures(db_session)
    created = _create_draft(
        db_session, admin, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )
    _submit(db_session, created["id"], admin)
    _move_to_under_review(db_session, created["id"], admin)
    calls = _spy_reconcile(monkeypatch)

    with pytest.raises(HTTPException):
        _submit(db_session, created["id"], admin)

    assert calls == []


def test_callback_http_failure_does_not_fail_resubmission(db_session, monkeypatch):
    """Same fail-open guarantee as every other transition: a Dashboard callback failure during
    REJECTED -> SUBMITTED must not fail the resubmission itself."""
    import httpx

    admin = _standard_fixtures(db_session)
    created = _create_draft(
        db_session, admin, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )
    _submit(db_session, created["id"], admin)
    _move_to_under_review(db_session, created["id"], admin)
    _reject(db_session, created["id"], admin)

    # Configure the integration only now: the setup transitions above must not fire a real
    # callback (they once reached the live OD on this server).
    _configure_dashboard_env(monkeypatch)
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: (_ for _ in ()).throw(httpx.ConnectError("refused")))

    result = _submit(db_session, created["id"], admin)

    assert result["status"] == "SUBMITTED"
    assert db_session.get(ChecksheetHeader, created["id"]).status == "SUBMITTED"


# --------------------------------------------------------------------------------- APPROVED -----
# APPROVED itself is exercised end-to-end (through the real digital-signature flow) in
# tests/test_dashboard_reconciliation_callback.py. Here we only confirm the generic status
# endpoint's pre-existing refusal (APPROVED must go through approve-and-sign) is unchanged and
# still fires no callback of its own.


def test_change_checksheet_status_still_refuses_approved_directly(db_session, monkeypatch):
    admin = _standard_fixtures(db_session)
    created = _create_draft(
        db_session, admin, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )
    _submit(db_session, created["id"], admin)
    _move_to_under_review(db_session, created["id"], admin)
    calls = _spy_reconcile(monkeypatch)

    with pytest.raises(HTTPException):
        service_module.change_checksheet_status(
            db_session, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.APPROVED), admin,
        )

    assert calls == []


# -------------------------------------------------------------------------- failure isolation --
# These use the REAL reconcile_shed_visit (not a spy) with httpx.post monkeypatched to fail, so the
# whole path (change_checksheet_status -> reconcile_shed_visit -> httpx.post) is exercised exactly
# as it would run in production, proving the failure is swallowed at the httpx layer and never
# reaches (or fails) the lifecycle transition.


def _configure_dashboard_env(monkeypatch):
    monkeypatch.setenv("OPERATIONS_DASHBOARD_BASE_URL", "http://127.0.0.1:8321")
    monkeypatch.setenv("OPERATIONS_INTERNAL_API_KEY", "test-key")


def test_callback_http_failure_does_not_fail_submission(db_session, monkeypatch):
    import httpx

    _configure_dashboard_env(monkeypatch)
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: (_ for _ in ()).throw(httpx.ConnectError("refused")))
    # Creating a TEST_BEFORE draft also records the stage start on Dashboard (migration 012) - same
    # failure, same guarantee.
    monkeypatch.setattr(httpx, "request", lambda *a, **kw: (_ for _ in ()).throw(httpx.ConnectError("refused")))

    admin = _standard_fixtures(db_session)
    created = _create_draft(
        db_session, admin, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )

    result = _submit(db_session, created["id"], admin)

    assert result["status"] == "SUBMITTED"
    db_session.refresh(db_session.get(ChecksheetHeader, created["id"]))
    assert db_session.get(ChecksheetHeader, created["id"]).status == "SUBMITTED"


def test_callback_http_failure_does_not_fail_rejection(db_session, monkeypatch):
    import httpx

    admin = _standard_fixtures(db_session)
    created = _create_draft(
        db_session, admin, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )
    _submit(db_session, created["id"], admin)
    _move_to_under_review(db_session, created["id"], admin)

    # Configure the integration only now: the setup transitions above must not fire a real
    # callback (they once reached the live OD on this server).
    _configure_dashboard_env(monkeypatch)
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: (_ for _ in ()).throw(httpx.ConnectError("refused")))

    result = _reject(db_session, created["id"], admin)

    assert result["status"] == "REJECTED"
    assert db_session.get(ChecksheetHeader, created["id"]).status == "REJECTED"


def test_callback_http_error_response_does_not_fail_submission(db_session, monkeypatch):
    import httpx

    _configure_dashboard_env(monkeypatch)

    class _FakeResponse:
        status_code = 500

    monkeypatch.setattr(httpx, "post", lambda *a, **kw: _FakeResponse())
    monkeypatch.setattr(httpx, "request", lambda *a, **kw: _FakeResponse())   # stage-start record (migration 012)

    admin = _standard_fixtures(db_session)
    created = _create_draft(
        db_session, admin, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )

    result = _submit(db_session, created["id"], admin)

    assert result["status"] == "SUBMITTED"


# --------------------------------------------------------------- commit-before-callback ordering --


def test_callback_not_attempted_if_commit_fails(db_session, monkeypatch):
    """If persistence itself fails, the callback must never be attempted at all."""
    admin = _standard_fixtures(db_session)
    created = _create_draft(
        db_session, admin, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )
    calls = _spy_reconcile(monkeypatch)

    def _boom():
        raise RuntimeError("simulated commit failure")

    monkeypatch.setattr(db_session, "commit", _boom)

    with pytest.raises(RuntimeError):
        _submit(db_session, created["id"], admin)

    assert calls == []


def test_callback_not_attempted_on_invalid_transition(db_session, monkeypatch):
    """DRAFT -> UNDER_REVIEW directly (skipping SUBMITTED) is not a valid transition - it must be
    rejected before any commit, and must never fire a callback."""
    admin = _standard_fixtures(db_session)
    created = _create_draft(
        db_session, admin, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )
    calls = _spy_reconcile(monkeypatch)

    with pytest.raises(HTTPException):
        _move_to_under_review(db_session, created["id"], admin)

    assert calls == []


# ----------------------------------------------------------------------------------- duplicates --


def test_repeated_reconciliation_calls_for_same_visit_are_harmless(db_session, monkeypatch):
    """SUBMITTED then quickly UNDER_REVIEW then REJECTED each fire a callback for the same
    shed_visit_id - proving the flow tolerates back-to-back calls for one visit without error or
    any bad side effect on BL-DCMS's own state."""
    admin = _standard_fixtures(db_session)
    created = _create_draft(
        db_session, admin, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )
    calls = _spy_reconcile(monkeypatch)

    _submit(db_session, created["id"], admin)
    _move_to_under_review(db_session, created["id"], admin)
    result = _reject(db_session, created["id"], admin)

    assert calls == [501, 501, 501]
    assert result["status"] == "REJECTED"
    assert db_session.get(ChecksheetHeader, created["id"]).status == "REJECTED"


def test_calling_reconcile_shed_visit_twice_directly_is_harmless(monkeypatch):
    """Lowest-level duplicate-safety check on the real client function itself (no dedup machinery
    exists or is needed - Dashboard's reconciliation is idempotent, see
    app/services/operations_dashboard_client.py's own docstring)."""
    import httpx

    from app.services import operations_dashboard_client as client_module

    monkeypatch.setenv("OPERATIONS_DASHBOARD_BASE_URL", "http://127.0.0.1:8321")
    monkeypatch.setenv("OPERATIONS_INTERNAL_API_KEY", "test-key")

    class _FakeResponse:
        status_code = 200

    monkeypatch.setattr(httpx, "post", lambda *a, **kw: _FakeResponse())

    assert client_module.reconcile_shed_visit(501) is True
    assert client_module.reconcile_shed_visit(501) is True


# ---------------------------------------------------------------------------- editability -------
# A REJECTED checksheet must be correctable before resubmission (see update_checksheet's status
# gate in app/services/checksheet_service.py, widened to allow REJECTED alongside DRAFT).


def test_rejected_checksheet_can_be_edited_by_owning_technician(db_session, monkeypatch):
    admin = _standard_fixtures(db_session)
    created = _create_draft(
        db_session, admin, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )
    _submit(db_session, created["id"], admin)
    _move_to_under_review(db_session, created["id"], admin)
    _reject(db_session, created["id"], admin)

    result = service_module.update_checksheet(
        db_session, created["id"], ChecksheetHeaderUpdate(work_type="POH"), admin,
    )

    assert result["status"] == "REJECTED"
    assert db_session.get(ChecksheetHeader, created["id"]).work_type == "POH"


def test_rejected_checksheet_edit_then_resubmit_succeeds(db_session, monkeypatch):
    admin = _standard_fixtures(db_session)
    created = _create_draft(
        db_session, admin, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )
    _submit(db_session, created["id"], admin)
    _move_to_under_review(db_session, created["id"], admin)
    _reject(db_session, created["id"], admin)

    service_module.update_checksheet(
        db_session, created["id"], ChecksheetHeaderUpdate(work_type="POH"), admin,
    )
    calls = _spy_reconcile(monkeypatch)
    result = _submit(db_session, created["id"], admin)

    assert result["status"] == "SUBMITTED"
    assert result["work_type"] == "POH"
    assert calls == [501]


def test_draft_checksheet_can_still_be_edited(db_session, monkeypatch):
    """Sanity check that widening the gate to include REJECTED did not remove DRAFT editability."""
    admin = _standard_fixtures(db_session)
    created = _create_draft(db_session, admin)

    result = service_module.update_checksheet(
        db_session, created["id"], ChecksheetHeaderUpdate(work_type="POH"), admin,
    )

    assert result["status"] == "DRAFT"
    assert result["work_type"] == "POH"


def test_submitted_checksheet_cannot_be_edited(db_session, monkeypatch):
    admin = _standard_fixtures(db_session)
    created = _create_draft(db_session, admin)
    _submit(db_session, created["id"], admin)

    with pytest.raises(HTTPException):
        service_module.update_checksheet(
            db_session, created["id"], ChecksheetHeaderUpdate(work_type="POH"), admin,
        )


def test_approved_checksheet_cannot_be_edited_and_remains_terminal(db_session, monkeypatch):
    """APPROVED must stay both unreachable-from and unable-to-transition-out-of, and immutable."""
    admin = _standard_fixtures(db_session)
    created = _create_draft(db_session, admin)
    header = db_session.get(ChecksheetHeader, created["id"])
    header.status = ChecksheetStatus.APPROVED.value
    db_session.commit()

    with pytest.raises(HTTPException):
        service_module.update_checksheet(
            db_session, created["id"], ChecksheetHeaderUpdate(work_type="POH"), admin,
        )

    for target in (ChecksheetStatus.SUBMITTED, ChecksheetStatus.UNDER_REVIEW, ChecksheetStatus.REJECTED):
        with pytest.raises(HTTPException):
            service_module.change_checksheet_status(
                db_session, created["id"], ChecksheetStatusUpdate(status=target, rejection_reason="x"), admin,
            )

    assert db_session.get(ChecksheetHeader, created["id"]).status == ChecksheetStatus.APPROVED.value
