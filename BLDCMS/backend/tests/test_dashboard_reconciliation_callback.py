"""BL-DCMS Integration Phase 5B.4B: callback to Operations Dashboard after a checksheet reaches
APPROVED.

Uses the same in-memory SQLite fixture pattern as tests/test_checksheet_visit_integration.py -
service functions called directly, no production database touched. The cryptographic
signing/verification helpers (finalize_with_cms, extract_signer_certificate_info/der,
verify_signed_pdf, get_trust_settings, compute_signature_hash) and pdf_service.save_pdf_bytes are
monkeypatched to simulate a successful emBridge round trip without a real ProxKey/CMS blob or
writing to the real storage/pdfs directory - this file is about the Dashboard-callback wiring
around complete_signature(), not the crypto engine itself (which has no existing test coverage to
extend and is out of scope for this phase)."""

import base64
from datetime import datetime, timedelta, timezone

import pytest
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
from app.schemas.digital_signature_v2 import CompleteSignatureRequestV2
from app.services import digital_signature_v2_service as service_module
from app.services.digital_signature.base import CertificateInfo, VerificationStatus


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
    return template


def _make_header_under_review(db_session, id=1, **integration_fields):
    """technician_mobile deliberately matches no created User row - header.technician resolves to
    None, so complete_signature's create_notification branch is skipped without needing a
    Technician user in every test."""
    header = ChecksheetHeader(
        id=id, locomotive_id=1, section_id=1, template_id=1,
        technician_mobile="9999999999", work_type="IOH", status="UNDER_REVIEW",
        **integration_fields,
    )
    db_session.add(header)
    db_session.commit()
    db_session.refresh(header)
    return header


def _complete_signature_payload(serial="ABC123", issuer="CN=Test CA", subject="CN=Test Supervisor"):
    return CompleteSignatureRequestV2(
        prepared_pdf_base64=base64.b64encode(b"%PDF-prepared").decode(),
        reserved_region_start=0,
        reserved_region_end=1,
        signed_cms_base64=base64.b64encode(b"fake-cms-blob").decode(),
        certificate_subject=subject,
        certificate_issuer=issuer,
        certificate_serial_number=serial,
        certificate_der_base64=None,
        token_label="ProxKey Token",
    )


def _patch_successful_signing_flow(monkeypatch, serial="ABC123", issuer="CN=Test CA", subject="CN=Test Supervisor"):
    """Makes complete_signature() take its full success path without a real emBridge round trip -
    everything patched here sits strictly BEFORE the db.commit() that sets header.status =
    APPROVED, so none of it affects what's being tested (the callback fires only after that
    commit, using real database state)."""
    now = datetime.now(timezone.utc)

    monkeypatch.setattr(service_module, "_check_completeness", lambda db, header: None)
    monkeypatch.setattr(service_module, "finalize_with_cms", lambda prepared, region, cms: b"%PDF-fake-signed")
    monkeypatch.setattr(
        service_module,
        "extract_signer_certificate_info",
        lambda pdf_bytes: CertificateInfo(
            certificate_id="X", subject=subject, issuer=issuer, serial_number=serial,
            thumbprint="deadbeefcafe", valid_from=now - timedelta(days=1), valid_to=now + timedelta(days=365), label=subject,
        ),
    )
    monkeypatch.setattr(service_module, "extract_signer_certificate_der", lambda pdf_bytes: None)
    monkeypatch.setattr(service_module, "get_trust_settings", lambda db: (None, False))
    monkeypatch.setattr(service_module, "load_trust_roots", lambda path: None)
    monkeypatch.setattr(service_module, "verify_signed_pdf", lambda *a, **kw: VerificationStatus.VALID)
    monkeypatch.setattr(service_module, "compute_signature_hash", lambda pdf_bytes: "signature-hash-123")
    monkeypatch.setattr(service_module.pdf_service, "save_pdf_bytes", lambda pdf_bytes, file_name_hint: "/tmp/fake-signed.pdf")


def _spy_reconcile(monkeypatch, result=True):
    calls = []

    def _fake(shed_visit_id):
        calls.append(shed_visit_id)
        return result

    monkeypatch.setattr(service_module, "reconcile_shed_visit", _fake)
    return calls


# ------------------------------------------------------------------------- callback trigger --


def test_approved_integrated_checksheet_triggers_exactly_one_callback(db_session, monkeypatch):
    admin = _make_admin(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_template(db_session)
    header = _make_header_under_review(
        db_session, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE",
    )
    _patch_successful_signing_flow(monkeypatch)
    calls = _spy_reconcile(monkeypatch)

    service_module.complete_signature(db_session, header.id, _complete_signature_payload(), admin, "127.0.0.1")

    assert calls == [501]


def test_callback_uses_shed_visit_id_from_header_not_any_other_field(db_session, monkeypatch):
    admin = _make_admin(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_template(db_session)
    header = _make_header_under_review(
        db_session, shed_visit_id=777, schedule_family="MINOR", schedule_variant="IB",
        workflow_stage_type="SCHEDULE_INSPECTION",
    )
    _patch_successful_signing_flow(monkeypatch)
    calls = _spy_reconcile(monkeypatch)

    service_module.complete_signature(db_session, header.id, _complete_signature_payload(), admin, "127.0.0.1")

    assert calls == [777]


# ------------------------------------------------------------------------------- no callback --


def test_legacy_checksheet_shed_visit_id_null_never_calls_dashboard(db_session, monkeypatch):
    admin = _make_admin(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_template(db_session)
    header = _make_header_under_review(db_session)  # all four integration fields left NULL

    _patch_successful_signing_flow(monkeypatch)
    calls = _spy_reconcile(monkeypatch)

    result = service_module.complete_signature(
        db_session, header.id, _complete_signature_payload(), admin, "127.0.0.1"
    )

    assert calls == []
    assert result["status"] == "APPROVED"  # legacy signing itself is completely unaffected


def test_submitted_checksheet_never_calls_dashboard(db_session, monkeypatch):
    """SUBMITTED (not yet UNDER_REVIEW) is rejected by _load_header_for_signing before any
    signing/callback logic runs at all."""
    from fastapi import HTTPException

    admin = _make_admin(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_template(db_session)
    header = _make_header_under_review(db_session, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE")
    header.status = "SUBMITTED"
    db_session.commit()

    _patch_successful_signing_flow(monkeypatch)
    calls = _spy_reconcile(monkeypatch)

    with pytest.raises(HTTPException):
        service_module.complete_signature(db_session, header.id, _complete_signature_payload(), admin, "127.0.0.1")

    assert calls == []


def test_signature_verification_failure_never_calls_dashboard(db_session, monkeypatch):
    from fastapi import HTTPException

    admin = _make_admin(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_template(db_session)
    header = _make_header_under_review(
        db_session, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
    )
    _patch_successful_signing_flow(monkeypatch)
    monkeypatch.setattr(service_module, "verify_signed_pdf", lambda *a, **kw: VerificationStatus.INVALID)
    calls = _spy_reconcile(monkeypatch)

    with pytest.raises(HTTPException):
        service_module.complete_signature(db_session, header.id, _complete_signature_payload(), admin, "127.0.0.1")

    assert calls == []
    db_session.refresh(header)
    assert header.status == "UNDER_REVIEW"  # rejected, never half-approved


def test_signing_exception_never_calls_dashboard(db_session, monkeypatch):
    """finalize_with_cms raising (a malformed/corrupt CMS blob from emBridge) must not reach the
    callback - the exception is caught and re-raised as a controlled HTTPException well before the
    commit/callback point."""
    from fastapi import HTTPException

    admin = _make_admin(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_template(db_session)
    header = _make_header_under_review(
        db_session, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
    )
    _patch_successful_signing_flow(monkeypatch)

    def _boom(prepared, region, cms):
        raise ValueError("corrupt CMS")

    monkeypatch.setattr(service_module, "finalize_with_cms", _boom)
    calls = _spy_reconcile(monkeypatch)

    with pytest.raises(HTTPException):
        service_module.complete_signature(db_session, header.id, _complete_signature_payload(), admin, "127.0.0.1")

    assert calls == []


# ------------------------------------------------------------------------- transaction order --


def test_callback_observes_already_committed_approved_state(db_session, monkeypatch):
    """The spy re-queries the header's status via a completely separate session at the moment the
    callback fires - proving the APPROVED write is durably committed (not just staged in the
    original session's identity map) before Dashboard would be asked to look it up."""
    admin = _make_admin(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_template(db_session)
    header = _make_header_under_review(
        db_session, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
    )
    _patch_successful_signing_flow(monkeypatch)

    engine = db_session.get_bind()
    OtherSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    observed_statuses = []

    def _observing_reconcile(shed_visit_id):
        other_db = OtherSessionLocal()
        try:
            fresh = other_db.query(ChecksheetHeader).filter(ChecksheetHeader.id == header.id).one()
            observed_statuses.append(fresh.status)
        finally:
            other_db.close()
        return True

    monkeypatch.setattr(service_module, "reconcile_shed_visit", _observing_reconcile)

    service_module.complete_signature(db_session, header.id, _complete_signature_payload(), admin, "127.0.0.1")

    assert observed_statuses == ["APPROVED"]


# ------------------------------------------------------------------------- failure isolation --


@pytest.mark.parametrize("outcome", ["exception", "returns_false"])
def test_callback_failure_never_undoes_approved_status(db_session, monkeypatch, outcome):
    admin = _make_admin(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_template(db_session)
    header = _make_header_under_review(
        db_session, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
    )
    _patch_successful_signing_flow(monkeypatch)

    if outcome == "exception":
        def _fake(shed_visit_id):
            raise RuntimeError("simulated Dashboard callback crash")
    else:
        def _fake(shed_visit_id):
            return False  # reconcile_shed_visit's own real contract: never raises, returns False

    monkeypatch.setattr(service_module, "reconcile_shed_visit", _fake)

    if outcome == "exception":
        # reconcile_shed_visit's real implementation never raises (see
        # tests/test_operations_dashboard_client.py) - this branch simulates what would happen if
        # it somehow did, to prove complete_signature's own success response is not conditioned on
        # the callback succeeding. (If this is judged too strict for a later phase's real
        # implementation to keep guaranteeing, the assertion below is the contract this test
        # locks in: signing success must never depend on the callback.)
        with pytest.raises(RuntimeError):
            service_module.complete_signature(db_session, header.id, _complete_signature_payload(), admin, "127.0.0.1")
    else:
        result = service_module.complete_signature(db_session, header.id, _complete_signature_payload(), admin, "127.0.0.1")
        assert result["status"] == "APPROVED"

    db_session.refresh(header)
    assert header.status == "APPROVED"
    assert header.approved_at is not None


# --------------------------------------------------------------------------------- idempotency --


def test_bldcms_does_not_fire_duplicate_callbacks_for_one_approval(db_session, monkeypatch):
    admin = _make_admin(db_session)
    _make_locomotive(db_session)
    _make_section(db_session)
    _make_template(db_session)
    header = _make_header_under_review(
        db_session, shed_visit_id=501, schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE"
    )
    _patch_successful_signing_flow(monkeypatch)
    calls = _spy_reconcile(monkeypatch)

    service_module.complete_signature(db_session, header.id, _complete_signature_payload(), admin, "127.0.0.1")

    assert len(calls) == 1
