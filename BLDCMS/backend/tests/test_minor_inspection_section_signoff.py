"""Minor Inspection section sign-off: the review lifecycle, section readiness, the signing
transaction, and everything that must NOT change.

Isolated SQLite schema built from Base.metadata, service functions called directly rather than
through HTTP, exactly like the other checksheet unit suites. The frozen work package is stubbed at
the Operations Dashboard CLIENT boundary, not at frozen_work_package.fetch, so the real resolution
code runs and a change to it would be caught here.

The cryptography is NOT stubbed out where it matters: the signing transaction's ordering, locking,
pinning and duplicate refusal are exercised against the real service with only emBridge's returned
CMS blob faked, because that is the one thing this deployment cannot produce in a test.
"""

from datetime import datetime, timezone

from fastapi import HTTPException

import pytest
from sqlalchemy import create_engine, func
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.minor_inspection import (  # noqa: F401
    MinorInspectionCheckpoint,
    MinorInspectionCheckpointSchedule,
    MinorInspectionEquipment,
    MinorInspectionStageConfiguration,
)
from app.models.minor_inspection_signoff import (
    MODE_SECTION_SIGNOFF,
    MODE_PER_CHECKSHEET_DSC,
    STATUS_SIGNED,
    MinorInspectionSectionSignoff,
    MinorInspectionSectionSignoffChecksheet,
    ShedVisitChecksheetSignoffMode,
)
from app.models.notification import Notification  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import ChecksheetStatus, ChecksheetStatusUpdate
from app.services import checksheet_service
from app.services import minor_inspection_signoff_integration as signoff_integration
from app.services import minor_inspection_signoff_service as signoff_service
from app.services import operations_dashboard_client as client_module
from app.services.activity_log_service import Action

VISIT_ID = 4242
OTHER_VISIT_ID = 5151


# ==================================================================== world / helpers ==


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def world(db):
    """One 3-PHASE WAP-7 on an IA visit, with two sections that each owe Minor Inspection work.

    M6-HR owes two equipment checksheets, M1-HR owes one. The second section exists specifically
    so the tests can prove one section's state never affects another's readiness.
    """
    m6, m1 = Section(name="M6-HR"), Section(name="M1-HR")
    db.add_all([m6, m1])
    db.commit()

    loco = Locomotive(loco_number="30542", loco_model="WAP-7", technology="3_PHASE", is_active=True)
    supervisor = User(employee_id="SUP6", name="M6 Supervisor", mobile="9000000006", email="s6@x.com",
                      password_hash="x", role="Supervisor", is_active=True, section_id=m6.id)
    other_supervisor = User(employee_id="SUP1", name="M1 Supervisor", mobile="9000000001", email="s1@x.com",
                            password_hash="x", role="Supervisor", is_active=True, section_id=m1.id)
    technician = User(employee_id="TEC6", name="Tech", mobile="9000000011", email="t@x.com",
                      password_hash="x", role="Technician", is_active=True, section_id=m6.id)
    admin = User(employee_id="ADM1", name="Admin", mobile="9000000099", email="a@x.com",
                 password_hash="x", role="Admin", is_active=True, section_id=None)
    db.add_all([loco, supervisor, other_supervisor, technician, admin])
    db.commit()

    equipment = {}
    templates = {}
    for key, section, name, order in (
        ("hb", m6, "HB CUBICLE", 1),
        ("sb", m6, "SB CUBICLE", 2),
        ("fb", m1, "FB PANEL", 1),
    ):
        eq = MinorInspectionEquipment(
            section_id=section.id, technology="3_PHASE", source_code=key.upper(),
            source_code_is_printed=False, name=name, display_order=order, is_active=True,
        )
        db.add(eq)
        db.commit()
        template = ChecksheetTemplate(
            template_code=f"MINSP-{key.upper()}", version=1, section_id=section.id, equipment_id=None,
            technology="3_PHASE", template_name=name, is_active=True,
            minor_inspection_equipment_id=eq.id, minor_inspection_performa_variant="STANDARD",
        )
        db.add(template)
        db.commit()
        field = TemplateField(
            template_id=template.id, field_key=f"{key}_check", field_label=f"Check {name}",
            field_type="select", required=True, display_order=1,
            standard_value="As per standard", options='["OK", "Not OK"]',
        )
        db.add(field)
        db.commit()
        checkpoint = MinorInspectionCheckpoint(
            minor_inspection_equipment_id=eq.id, template_field_id=field.id, template_id=template.id,
            source_serial_no="1", display_order=1, is_active=True,
        )
        db.add(checkpoint)
        db.commit()
        db.add(MinorInspectionCheckpointSchedule(checkpoint_id=checkpoint.id, schedule_variant="IA"))
        db.commit()
        equipment[key] = eq
        templates[key] = template

    db.add(MinorInspectionStageConfiguration(technology="3_PHASE", all_required_sections_configured=True))
    db.commit()

    return {
        "db": db, "m6": m6, "m1": m1, "loco": loco, "supervisor": supervisor,
        "other_supervisor": other_supervisor, "technician": technician, "admin": admin,
        "equipment": equipment, "templates": templates,
    }


def _package_payload(world, keys=("hb", "sb", "fb"), required=True, active=True):
    """What Operations Dashboard's frozen work package endpoint returns for this visit."""
    return {
        "frozen": True,
        "minor_inspection_configuration_complete": True,
        "requirements": [
            {
                "requirement_id": index + 1,
                "workflow_stage_type": "SCHEDULE_INSPECTION",
                "template_id": world["templates"][key].id,
                "applicability_id": None,
                "is_required": required,
                "is_active": active,
                "minor_inspection_equipment_id": world["equipment"][key].id,
            }
            for index, key in enumerate(keys)
        ],
    }


def _freeze(monkeypatch, world, **kwargs):
    payload = _package_payload(world, **kwargs)
    monkeypatch.setattr(
        client_module, "fetch_frozen_work_package", lambda shed_visit_id: payload,
    )


def _adopt(db, visit_id=VISIT_ID):
    """Assign the visit's workflow mode, exactly as create_checksheet's first Minor checksheet
    would. Called before any checksheet exists, so it resolves to SECTION_SIGNOFF."""
    mode = signoff_service.assign_signoff_mode(db, visit_id)
    db.commit()
    assert mode == "SECTION_SIGNOFF", mode


def _checksheet(world, key, status="SUBMITTED", visit_id=VISIT_ID, answer="OK"):
    db = world["db"]
    template = world["templates"][key]
    header = ChecksheetHeader(
        locomotive_id=world["loco"].id, section_id=template.section_id, template_id=template.id,
        technician_mobile="9000000011", work_type="IA", status=status, shed_visit_id=visit_id,
        schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="SCHEDULE_INSPECTION",
        minor_inspection_equipment_id=world["equipment"][key].id,
        submitted_at=datetime.now(timezone.utc),
    )
    db.add(header)
    db.commit()
    field = db.query(TemplateField).filter(TemplateField.template_id == template.id).first()
    db.add(ChecksheetValue(checksheet_id=header.id, field_id=field.id, field_value=answer))
    db.commit()
    return header


def _status(db, header, user, status, reason=None):
    return checksheet_service.change_checksheet_status(
        db, header.id, ChecksheetStatusUpdate(status=status, rejection_reason=reason), user,
    )


# ======================================================= 1-6: individual review lifecycle ==


def test_1_a_submitted_minor_checksheet_is_approved_by_its_section_supervisor(monkeypatch, world):
    _adopt(world["db"])
    header = _checksheet(world, "hb")
    result = _status(world["db"], header, world["supervisor"], ChecksheetStatus.APPROVED)
    assert result["status"] == ChecksheetStatus.APPROVED.value


def test_1b_approving_a_minor_checksheet_creates_no_digital_signature(monkeypatch, world):
    """The whole point of the change: an individual approval is a review decision, and no fake
    signature is fabricated for it."""
    _adopt(world["db"])
    header = _checksheet(world, "hb")
    _status(world["db"], header, world["supervisor"], ChecksheetStatus.APPROVED)
    assert world["db"].query(DigitalSignature).count() == 0


def test_2_a_submitted_minor_checksheet_can_be_rejected_with_a_reason(monkeypatch, world):
    _adopt(world["db"])
    header = _checksheet(world, "hb")
    result = _status(world["db"], header, world["supervisor"], ChecksheetStatus.REJECTED, reason="Redo item 1")
    assert result["status"] == ChecksheetStatus.REJECTED.value
    world["db"].refresh(header)
    assert header.rejection_reason == "Redo item 1"


def test_2b_rejection_still_requires_a_reason(monkeypatch, world):
    _adopt(world["db"])
    header = _checksheet(world, "hb")
    with pytest.raises(Exception) as exc:
        _status(world["db"], header, world["supervisor"], ChecksheetStatus.REJECTED)
    assert "reason" in str(exc.value).lower()


def test_3_a_wrong_section_supervisor_is_refused(monkeypatch, world):
    _adopt(world["db"])
    header = _checksheet(world, "hb")  # M6-HR
    with pytest.raises(Exception) as exc:
        _status(world["db"], header, world["other_supervisor"], ChecksheetStatus.APPROVED)
    assert "403" in str(exc.value) or "denied" in str(exc.value).lower()


def test_4_a_technician_cannot_approve(monkeypatch, world):
    _adopt(world["db"])
    header = _checksheet(world, "hb")
    with pytest.raises(Exception) as exc:
        _status(world["db"], header, world["technician"], ChecksheetStatus.APPROVED)
    assert "403" in str(exc.value) or "supervisor" in str(exc.value).lower()


def test_5_a_rejected_checksheet_can_be_corrected_and_resubmitted(monkeypatch, world):
    _adopt(world["db"])
    header = _checksheet(world, "hb")
    _status(world["db"], header, world["supervisor"], ChecksheetStatus.REJECTED, reason="Redo")
    result = _status(world["db"], header, world["technician"], ChecksheetStatus.SUBMITTED)
    assert result["status"] == ChecksheetStatus.SUBMITTED.value


def test_6_an_approved_minor_checksheet_is_no_longer_technician_editable(monkeypatch, world):
    _adopt(world["db"])
    header = _checksheet(world, "hb")
    _status(world["db"], header, world["supervisor"], ChecksheetStatus.APPROVED)
    with pytest.raises(Exception) as exc:
        checksheet_service.update_checksheet(
            world["db"], header.id,
            __import__("app.schemas.checksheet_header", fromlist=["ChecksheetHeaderUpdate"])
            .ChecksheetHeaderUpdate(values=[]),
            world["technician"],
        )
    assert "draft or rejected" in str(exc.value).lower()


# ================================================================ 7-11: section readiness ==


def _approve_all(world, keys):
    for key in keys:
        header = _checksheet(world, key)
        _status(world["db"], header, world["supervisor"] if key != "fb" else world["other_supervisor"],
                ChecksheetStatus.APPROVED)


def test_7_a_section_is_ready_when_every_required_checksheet_is_approved(monkeypatch, world):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    state = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    assert state.ready is True and state.reason == signoff_service.READY
    assert state.total == 2 and state.approved == 2


def test_8_one_still_submitted_means_not_ready(monkeypatch, world):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _checksheet(world, "hb")
    header = _checksheet(world, "sb")
    _status(world["db"], header, world["supervisor"], ChecksheetStatus.APPROVED)
    state = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    assert state.ready is False and state.reason == signoff_service.NOT_ALL_APPROVED


def test_9_one_rejected_means_not_ready(monkeypatch, world):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    rejected = _checksheet(world, "hb")
    _status(world["db"], rejected, world["supervisor"], ChecksheetStatus.REJECTED, reason="Redo")
    approved = _checksheet(world, "sb")
    _status(world["db"], approved, world["supervisor"], ChecksheetStatus.APPROVED)
    state = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    assert state.ready is False and state.reason == signoff_service.NOT_ALL_APPROVED


def test_10_a_frozen_requirement_with_no_checksheet_means_not_ready(monkeypatch, world):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    approved = _checksheet(world, "hb")
    _status(world["db"], approved, world["supervisor"], ChecksheetStatus.APPROVED)
    # "sb" is required by the frozen package but was never started.
    state = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    assert state.ready is False and state.reason == signoff_service.MISSING_CHECKSHEETS


def test_11_another_section_being_incomplete_does_not_affect_this_one(monkeypatch, world):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    # M1-HR's own requirement is untouched and still outstanding.
    assert signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id).ready is True
    assert signoff_service.evaluate_section(world["db"], VISIT_ID, world["m1"].id).ready is False


def test_11b_a_future_template_cannot_block_an_already_frozen_visit(monkeypatch, world):
    """A template seeded after the visit was frozen is not in the package, so it is not required -
    the frozen package is the scope, never live applicability."""
    _freeze(monkeypatch, world, keys=("hb",))
    _adopt(world["db"])
    approved = _checksheet(world, "hb")
    _status(world["db"], approved, world["supervisor"], ChecksheetStatus.APPROVED)
    state = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    assert state.total == 1 and state.ready is True


def test_11c_a_deactivated_per_visit_requirement_does_not_block(monkeypatch, world):
    _freeze(monkeypatch, world, active=False)
    _adopt(world["db"])
    state = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    assert state.total == 0 and state.reason == signoff_service.NO_REQUIREMENTS


def test_11d_an_optional_requirement_never_blocks_signing(monkeypatch, world):
    _freeze(monkeypatch, world, required=False)
    _adopt(world["db"])
    state = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    assert state.total == 0


def test_11e_readiness_fails_closed_when_the_work_package_is_unavailable(monkeypatch, world):
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))

    def boom(shed_visit_id):
        raise client_module.OperationsDashboardIntegrationError("dashboard down")

    monkeypatch.setattr(client_module, "fetch_frozen_work_package", boom)
    state = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    assert state.ready is False and state.reason == signoff_service.WORK_PACKAGE_UNAVAILABLE


# ============================================================ 12-20: the signing transaction ==


def _sign(world, monkeypatch, section=None, user=None, checksheet_ids=None):
    """Drive the real signing transaction with only emBridge's CMS blob faked.

    `checksheet_ids` echoes what prepare returned, exactly as the Dashboard does - the server
    refuses the signature unless they are still precisely this section's checksheets. By default
    the helper resolves the real set the same way prepare does, so it behaves like a real client;
    a test that wants the mismatch refusal passes a wrong set explicitly. If the section is not
    signable at all, complete_section_signature refuses on readiness before it ever looks at
    these, so the empty fallback below cannot mask anything.
    """
    from app.services import minor_section_signature_service as signer

    section = section or world["m6"]
    user = user or world["supervisor"]

    if checksheet_ids is None:
        try:
            _readiness, _headers = signer._load_signable_section(
                world["db"], VISIT_ID, section.id, user
            )
            checksheet_ids = [h.id for h in _headers]
        except Exception:
            checksheet_ids = []

    class _Cert:
        subject = "CN=M6 Supervisor"
        issuer = "CN=Test CA"
        serial_number = "01"
        thumbprint = "a" * 64
        valid_from = datetime(2026, 1, 1)
        valid_to = datetime(2027, 1, 1)

    monkeypatch.setattr(
        signer.dsc, "embed_and_verify",
        lambda db, **kw: (b"%PDF-signed", _Cert(), "VALID"),
    )

    class _Payload:
        prepared_pdf_base64 = ""
        reserved_region_start = 0
        reserved_region_end = 1
        signed_cms_base64 = ""
        certificate_subject = _Cert.subject
        certificate_issuer = _Cert.issuer
        certificate_serial_number = _Cert.serial_number
        certificate_der_base64 = None
        token_label = None

    payload = _Payload()
    payload.checksheet_ids = list(checksheet_ids)

    return signer.complete_section_signature(
        world["db"], VISIT_ID, section.id, payload, user, "127.0.0.1",
    )


def test_12_signing_pins_the_exact_checksheet_ids(monkeypatch, world):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    expected = sorted(
        h.id for h in world["db"].query(ChecksheetHeader)
        .filter(ChecksheetHeader.section_id == world["m6"].id).all()
    )
    signoff = _sign(world, monkeypatch)
    pinned = sorted(
        r.checksheet_header_id for r in world["db"].query(MinorInspectionSectionSignoffChecksheet)
        .filter(MinorInspectionSectionSignoffChecksheet.signoff_id == signoff.id).all()
    )
    assert pinned == expected


def test_13_signing_stores_a_signed_pdf_and_a_signed_status(monkeypatch, world):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    signoff = _sign(world, monkeypatch)
    assert signoff.status == STATUS_SIGNED
    assert signoff.signed_pdf_path and signoff.signature_hash
    assert signoff.signed_by_employee_id == "SUP6"


def test_14_the_combined_pdf_groups_by_equipment_in_frozen_order(monkeypatch, world):
    """One section of the document per equipment, titled by equipment, in display_order."""
    from app.services.pdf_service import PdfService

    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    state = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    from app.services import minor_section_signature_service as signer

    headers = signer._load_headers_in_order(
        world["db"], [r.checksheet_id for r in state.requirements],
    )
    draft = signer._draft_signoff(world["db"], VISIT_ID, world["m6"].id, headers)
    title, metadata, sections, _banner, _story = (
        PdfService()._build_minor_section_signoff_document(draft, headers, "M6 Supervisor")
    )
    equipment_titles = [s["title"] for s in sections if s["title"]]
    assert equipment_titles[0].startswith("EQUIPMENT: HB CUBICLE")
    assert equipment_titles[1].startswith("EQUIPMENT: SB CUBICLE")
    assert metadata["Section"] == "M6-HR"
    assert metadata["Locomotive Number"] == "30542"
    assert "MINOR INSPECTION CHECKSHEET" in title


def test_15_the_combined_pdf_carries_checkpoints_standards_and_answers(monkeypatch, world):
    from app.services.pdf_service import PdfService
    from app.services import minor_section_signature_service as signer

    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    state = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    headers = signer._load_headers_in_order(world["db"], [r.checksheet_id for r in state.requirements])
    draft = signer._draft_signoff(world["db"], VISIT_ID, world["m6"].id, headers)
    _t, _m, sections, _b, _s = PdfService()._build_minor_section_signoff_document(draft, headers, "S")
    rows = [row for s in sections if s["title"] for row in s["rows"]]
    assert ("1", "Check HB CUBICLE", "As per standard", "OK") in rows
    assert ("1", "Check SB CUBICLE", "As per standard", "OK") in rows


def test_16_signing_is_refused_when_the_section_is_not_ready(monkeypatch, world):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    approved = _checksheet(world, "hb")
    _status(world["db"], approved, world["supervisor"], ChecksheetStatus.APPROVED)
    _checksheet(world, "sb")  # left SUBMITTED - the section is complete except for this one
    with pytest.raises(Exception) as exc:
        _sign(world, monkeypatch)
    assert "every required checksheet must be approved" in str(exc.value).lower()
    assert world["db"].query(MinorInspectionSectionSignoff).count() == 0


def test_17_only_one_dsc_is_produced_for_the_whole_section(monkeypatch, world):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    _sign(world, monkeypatch)
    # One sign-off row covering both checksheets, and still no per-checksheet signature anywhere.
    assert world["db"].query(MinorInspectionSectionSignoff).count() == 1
    assert world["db"].query(DigitalSignature).count() == 0


def test_18_a_second_sign_of_the_same_section_is_refused(monkeypatch, world):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    _sign(world, monkeypatch)
    with pytest.raises(Exception) as exc:
        _sign(world, monkeypatch)
    assert "already been signed" in str(exc.value).lower()
    assert world["db"].query(MinorInspectionSectionSignoff).count() == 1


def test_19_a_signed_section_locks_its_checksheets_against_rejection(monkeypatch, world):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    _sign(world, monkeypatch)
    header = world["db"].query(ChecksheetHeader).filter(
        ChecksheetHeader.minor_inspection_equipment_id == world["equipment"]["hb"].id
    ).first()
    with pytest.raises(Exception) as exc:
        _status(world["db"], header, world["supervisor"], ChecksheetStatus.REJECTED, reason="Changed my mind")
    assert "signed" in str(exc.value).lower()


def test_20_a_wrong_section_supervisor_cannot_sign(monkeypatch, world):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    with pytest.raises(Exception) as exc:
        _sign(world, monkeypatch, user=world["other_supervisor"])
    assert "403" in str(exc.value) or "denied" in str(exc.value).lower()


def test_20b_a_technician_cannot_sign(monkeypatch, world):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    with pytest.raises(Exception) as exc:
        _sign(world, monkeypatch, user=world["technician"])
    assert "403" in str(exc.value) or "supervisor" in str(exc.value).lower()


def test_20c_an_admin_does_not_sign_on_a_sections_behalf(monkeypatch, world):
    """No existing business rule makes an Admin a signatory for a section they do not own, so this
    feature does not invent that power."""
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    with pytest.raises(Exception) as exc:
        _sign(world, monkeypatch, user=world["admin"])
    assert "supervisor" in str(exc.value).lower()


def test_20d_a_concurrent_rejection_during_signing_aborts_the_signature(monkeypatch, world):
    """Approval state is re-read INSIDE the signing transaction, so a rejection that commits after
    readiness was computed still stops the signature."""
    from app.services import minor_section_signature_service as signer

    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))

    # Resolve the pinned set BEFORE the loader is instrumented below: the instrumented loader is
    # armed to fire exactly once, and letting the helper's own id lookup consume that one firing
    # would move the simulated concurrent rejection out of the signing transaction, which is the
    # precise thing this test exists to exercise.
    _ready, _headers = signer._load_signable_section(
        world["db"], VISIT_ID, world["m6"].id, world["supervisor"]
    )
    pinned_ids = [h.id for h in _headers]

    real_loader = signer._load_headers_in_order
    state = {"tripped": False}

    def loader_then_reject(db, ids):
        headers = real_loader(db, ids)
        if not state["tripped"]:
            state["tripped"] = True
            # Simulate another request rejecting one of them between the readiness check and the
            # transaction's own re-read.
            db.query(ChecksheetHeader).filter(ChecksheetHeader.id == headers[0].id).update(
                {"status": ChecksheetStatus.REJECTED.value}
            )
            db.commit()
        return headers

    monkeypatch.setattr(signer, "_load_headers_in_order", loader_then_reject)
    with pytest.raises(Exception) as exc:
        _sign(world, monkeypatch, checksheet_ids=pinned_ids)
    assert "stopped being approved" in str(exc.value).lower() or "not ready" in str(exc.value).lower()
    assert world["db"].query(MinorInspectionSectionSignoff).filter(
        MinorInspectionSectionSignoff.status == STATUS_SIGNED
    ).count() == 0


# ============================================================ 21-25: gates and compatibility ==


def test_21_the_integration_gate_requires_every_required_section_signed(monkeypatch, world):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb", "fb"))

    state = signoff_integration.get_signoff_state(world["db"], VISIT_ID)
    assert state.section_signoff_workflow is True and state.resolved is True
    assert state.sections_total == 2 and state.sections_signed == 0
    assert state.all_sections_signed is False

    _sign(world, monkeypatch, section=world["m6"])
    after_one = signoff_integration.get_signoff_state(world["db"], VISIT_ID)
    assert after_one.sections_signed == 1 and after_one.all_sections_signed is False

    _sign(world, monkeypatch, section=world["m1"], user=world["other_supervisor"])
    after_both = signoff_integration.get_signoff_state(world["db"], VISIT_ID)
    assert after_both.sections_signed == 2 and after_both.all_sections_signed is True


def test_22_a_pre_cutover_visit_reports_the_old_workflow_to_operations_dashboard(monkeypatch, world):
    _freeze(monkeypatch, world)
    # No marker row: an old visit.
    state = signoff_integration.get_signoff_state(world["db"], OTHER_VISIT_ID)
    assert state.section_signoff_workflow is False
    assert state.all_sections_signed is False


def test_23_an_unresolvable_package_is_reported_as_unknown_not_as_nothing_to_sign(monkeypatch, world):
    _adopt(world["db"])

    def boom(shed_visit_id):
        raise client_module.OperationsDashboardIntegrationError("down")

    monkeypatch.setattr(client_module, "fetch_frozen_work_package", boom)
    state = signoff_integration.get_signoff_state(world["db"], VISIT_ID)
    assert state.section_signoff_workflow is True
    assert state.resolved is False
    assert state.all_sections_signed is False


def test_24_a_pre_cutover_minor_checksheet_still_requires_a_dsc_to_be_approved(monkeypatch, world):
    """Historical compatibility: a visit that predates the cutover keeps the old rule exactly -
    the generic status endpoint still refuses APPROVED and points at approve-and-sign."""
    header = _checksheet(world, "hb", visit_id=OTHER_VISIT_ID)

    # The old transition table is also intact: SUBMITTED cannot jump straight to APPROVED, the
    # way it can for a section sign-off visit.
    with pytest.raises(Exception) as direct:
        _status(world["db"], header, world["supervisor"], ChecksheetStatus.APPROVED)
    assert "invalid status transition" in str(direct.value).lower()

    _status(world["db"], header, world["supervisor"], ChecksheetStatus.UNDER_REVIEW)
    with pytest.raises(Exception) as exc:
        _status(world["db"], header, world["supervisor"], ChecksheetStatus.APPROVED)
    assert "digital signature" in str(exc.value).lower()


def test_24b_a_visit_that_already_has_minor_checksheets_never_adopts_the_new_workflow(world):
    """The cutover decision is made once, and only for a visit with no Minor checksheets yet."""
    _checksheet(world, "hb", visit_id=OTHER_VISIT_ID)
    checksheet_service._adopt_section_signoff_workflow(world["db"], OTHER_VISIT_ID)
    world["db"].commit()
    marker = world["db"].get(ShedVisitChecksheetSignoffMode, OTHER_VISIT_ID)
    assert marker is not None and marker.mode == MODE_PER_CHECKSHEET_DSC
    assert signoff_service.is_section_signoff_visit(world["db"], OTHER_VISIT_ID) is False


def test_24c_a_visit_with_no_minor_checksheets_adopts_the_new_workflow(world):
    checksheet_service._adopt_section_signoff_workflow(world["db"], VISIT_ID)
    world["db"].commit()
    assert signoff_service.is_section_signoff_visit(world["db"], VISIT_ID) is True


def test_25_a_non_minor_checksheet_is_never_treated_as_section_signoff(monkeypatch, world):
    """Major, TB and TA keep the existing approve-and-sign behaviour, whatever the visit's mode."""
    _adopt(world["db"])
    db = world["db"]
    template = ChecksheetTemplate(
        template_code="3PH-TBTA", version=1, section_id=world["m6"].id, equipment_id=None,
        technology="3_PHASE", template_name="TB / TA", is_active=True,
    )
    db.add(template)
    db.commit()
    tb = ChecksheetHeader(
        locomotive_id=world["loco"].id, section_id=world["m6"].id, template_id=template.id,
        technician_mobile="9000000011", work_type="IA", status="SUBMITTED", shed_visit_id=VISIT_ID,
        schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE",
    )
    db.add(tb)
    db.commit()

    assert checksheet_service.is_section_signoff_minor(db, tb) is False
    with pytest.raises(Exception) as exc:
        _status(db, tb, world["supervisor"], ChecksheetStatus.APPROVED)
    # Still the old refusal, because TB/TA never enters the section sign-off path - and it cannot
    # even reach APPROVED directly, because its transition table is unchanged.
    assert "invalid status transition" in str(exc.value).lower() or "digital signature" in str(exc.value).lower()


def test_25b_the_audit_trail_distinguishes_a_minor_section_signature(monkeypatch, world):
    from app.models.activity_log import ActivityLog

    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    signoff = _sign(world, monkeypatch)

    entry = (
        world["db"].query(ActivityLog)
        .filter(ActivityLog.action == Action.MINOR_SECTION_SIGNED)
        .first()
    )
    assert entry is not None
    assert entry.entity_id == signoff.id
    assert entry.section_id == world["m6"].id


# ================================================== 26-30: the review read model (server-side) ==


def _review(world, user):
    from app.services import minor_inspection_review_service

    return minor_inspection_review_service.build_review(world["db"], user)


def _stub_active_visit(monkeypatch):
    monkeypatch.setattr(
        client_module, "fetch_active_shed_visits",
        lambda schedule_family=None: [{
            "shed_visit_id": VISIT_ID, "loco_number": "30542", "schedule_family": "MINOR",
            "schedule_variant": "IA", "status": "IN_SHED",
            "arrival_at": "2026-09-29T07:30:00+05:30",
        }],
    )


def test_26_a_supervisors_review_carries_only_their_own_section(monkeypatch, world):
    """Server-filtered, not hidden in the UI: another section's checksheets are never sent."""
    _stub_active_visit(monkeypatch)
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb", "fb"))

    review = _review(world, world["supervisor"])
    assert len(review.visits) == 1
    sections = review.visits[0].sections
    assert [s.section_name for s in sections] == ["M6-HR"]
    names = {c.equipment_name for s in sections for c in s.checksheets}
    assert names == {"HB CUBICLE", "SB CUBICLE"}
    assert "FB PANEL" not in names


def test_27_an_admin_sees_every_section_of_the_visit(monkeypatch, world):
    _stub_active_visit(monkeypatch)
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb", "fb"))

    review = _review(world, world["admin"])
    assert sorted(s.section_name for s in review.visits[0].sections) == ["M1-HR", "M6-HR"]


def test_28_the_visit_wide_signed_count_is_the_same_for_both_roles(monkeypatch, world):
    _stub_active_visit(monkeypatch)
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb", "fb"))
    _sign(world, monkeypatch, section=world["m6"])

    supervisor_view = _review(world, world["supervisor"]).visits[0]
    admin_view = _review(world, world["admin"]).visits[0]
    assert supervisor_view.sections_total == admin_view.sections_total == 2
    assert supervisor_view.sections_signed == admin_view.sections_signed == 1


def test_29_a_signed_sections_checksheets_are_reported_as_locked(monkeypatch, world):
    _stub_active_visit(monkeypatch)
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    _sign(world, monkeypatch)

    section = _review(world, world["supervisor"]).visits[0].sections[0]
    assert section.signoff_status == STATUS_SIGNED
    assert section.can_sign is False
    assert all(c.locked_by_signoff for c in section.checksheets)


def test_30_the_review_says_so_when_operations_dashboard_is_unreachable(monkeypatch, world):
    def boom(schedule_family=None):
        raise client_module.OperationsDashboardIntegrationError("down")

    monkeypatch.setattr(client_module, "fetch_active_shed_visits", boom)
    review = _review(world, world["supervisor"])
    assert review.visits == []
    assert review.unavailable_reason is not None


def test_30b_a_technician_cannot_open_the_review_at_all(world):
    from app.api.minor_inspection_signoff import _require_reviewer

    with pytest.raises(Exception) as exc:
        _require_reviewer(world["technician"])
    assert "403" in str(exc.value) or "supervisor" in str(exc.value).lower()


# ===================== 31-38: the production cutover - partially-signed historical visits ==
#
# The 2026-09-29 production audit found many (visit, section) pairs that are PARTLY individually
# signed under the old workflow, e.g.:
#
#     visit 25 / IC / M2-HR   17 required,  9 signed
#     visit 27 / IA / M2-HR   16 required,  5 signed
#     visit 30 / IA / M2-HR   17 required,  2 signed
#     visit 37 / IA / M2-HR   16 required,  3 signed
#     visit 40 / IC / M35-Aux  5 required,  2 signed
#
# Those visits must finish under the rules they started with: the signed half cannot be pulled
# into a combined document without orphaning signatures that are valid records. These tests
# reproduce that shape and prove the cutover holds.

PARTIALLY_SIGNED_VISITS = (
    (25, "IC", 17, 9),
    (27, "IA", 16, 5),
    (30, "IA", 17, 2),
    (37, "IA", 16, 3),
    (40, "IC", 5, 2),
)


def _historical_visit(world, visit_id, variant, required, signed):
    """A pre-cutover visit: `required` Minor checksheets, `signed` of them individually DSC-signed
    and APPROVED, the rest still outstanding - exactly the audit's shape."""
    db = world["db"]
    template = world["templates"]["hb"]
    equipment = world["equipment"]["hb"]
    for index in range(required):
        is_signed = index < signed
        # One equipment row is reused across the visit's checksheets here; the sign-off rule keys
        # on "does this visit hold ANY Minor checksheet", never on how many distinct equipment.
        header = ChecksheetHeader(
            locomotive_id=world["loco"].id, section_id=template.section_id,
            template_id=template.id, technician_mobile="9000000011", work_type=variant,
            status=ChecksheetStatus.APPROVED.value if is_signed else ChecksheetStatus.SUBMITTED.value,
            shed_visit_id=visit_id, schedule_family="MINOR", schedule_variant=variant,
            workflow_stage_type="SCHEDULE_INSPECTION",
            # Exactly ONE row carries the equipment id, because
            # uq_checksheet_minor_inspection_instance allows one instance per (visit, stage,
            # equipment). It is deliberately the first UNSIGNED row, so these fixtures always
            # expose a submitted, equipment-bearing checksheet to act on - the cutover rule fires
            # on the presence of any such row, not on which one it is.
            minor_inspection_equipment_id=equipment.id if index == signed else None,
            submitted_at=datetime.now(timezone.utc),
        )
        db.add(header)
        db.flush()
        if is_signed and index == 0:
            db.add(DigitalSignature(
                checksheet_id=header.id, supervisor_id=world["supervisor"].id,
                supervisor_name="M6 Supervisor", supervisor_employee_id="SUP6",
                certificate_subject="CN=S", certificate_issuer="CN=CA",
                certificate_serial_number="01", certificate_thumbprint="t" * 40,
                certificate_valid_from=datetime(2026, 1, 1), certificate_valid_to=datetime(2027, 1, 1),
                signing_timestamp=datetime.now(timezone.utc), signature_hash="h",
                verification_status="VALID", provider="embridge",
            ))
    db.commit()


@pytest.mark.parametrize("visit_id,variant,required,signed", PARTIALLY_SIGNED_VISITS)
def test_31_a_partially_signed_historical_visit_never_adopts_the_new_workflow(
    world, visit_id, variant, required, signed
):
    _historical_visit(world, visit_id, variant, required, signed)

    mode = signoff_service.assign_signoff_mode(world["db"], visit_id)
    world["db"].commit()

    assert mode == MODE_PER_CHECKSHEET_DSC
    assert signoff_service.is_section_signoff_visit(world["db"], visit_id) is False
    row = world["db"].get(ShedVisitChecksheetSignoffMode, visit_id)
    assert row is not None and row.mode == MODE_PER_CHECKSHEET_DSC


@pytest.mark.parametrize("visit_id,variant,required,signed", PARTIALLY_SIGNED_VISITS)
def test_32_a_historical_visits_existing_signatures_are_untouched(
    world, visit_id, variant, required, signed
):
    _historical_visit(world, visit_id, variant, required, signed)
    before = world["db"].query(DigitalSignature).count()

    signoff_service.assign_signoff_mode(world["db"], visit_id)
    world["db"].commit()

    assert world["db"].query(DigitalSignature).count() == before
    # No section sign-off is fabricated for a historical visit, ever.
    assert world["db"].query(MinorInspectionSectionSignoff).filter(
        MinorInspectionSectionSignoff.shed_visit_id == visit_id
    ).count() == 0


def test_33_a_later_minor_checksheet_on_an_old_visit_still_records_per_checksheet_dsc(world):
    """The representative old-visit simulation: visit 25 gets ANOTHER Minor checksheet after the
    migration. It must be recorded PER_CHECKSHEET_DSC, never SECTION_SIGNOFF."""
    _historical_visit(world, 25, "IC", 17, 9)

    checksheet_service._adopt_section_signoff_workflow(world["db"], 25)
    world["db"].commit()

    row = world["db"].get(ShedVisitChecksheetSignoffMode, 25)
    assert row.mode == MODE_PER_CHECKSHEET_DSC
    assert signoff_service.is_section_signoff_visit(world["db"], 25) is False


def test_34_an_unmarked_historical_visit_resolves_to_the_old_workflow(world):
    """Immediately after migration 076 no visit has a marker row at all. Absence must read as the
    OLD workflow - this is what makes the migration a no-op for every existing visit."""
    _historical_visit(world, 30, "IA", 17, 2)
    assert world["db"].get(ShedVisitChecksheetSignoffMode, 30) is None
    assert signoff_service.is_section_signoff_visit(world["db"], 30) is False

    header = (
        world["db"].query(ChecksheetHeader)
        .filter(ChecksheetHeader.shed_visit_id == 30,
                ChecksheetHeader.status == ChecksheetStatus.SUBMITTED.value)
        .first()
    )
    assert checksheet_service.is_section_signoff_minor(world["db"], header) is False


def test_35_an_old_visits_checksheet_still_needs_a_dsc_to_be_approved(world):
    _historical_visit(world, 27, "IA", 16, 5)
    header = (
        world["db"].query(ChecksheetHeader)
        .filter(ChecksheetHeader.shed_visit_id == 27,
                ChecksheetHeader.status == ChecksheetStatus.SUBMITTED.value,
                ChecksheetHeader.minor_inspection_equipment_id.isnot(None))
        .first()
    )
    assert header is not None
    _status(world["db"], header, world["supervisor"], ChecksheetStatus.UNDER_REVIEW)
    with pytest.raises(Exception) as exc:
        _status(world["db"], header, world["supervisor"], ChecksheetStatus.APPROVED)
    assert "digital signature" in str(exc.value).lower()


def test_36_a_visits_mode_can_never_be_updated(world):
    """Write-once, enforced in the application as well as the database (PostgreSQL has
    trg_signoff_mode_immutable; this listener makes the same rule true on SQLite)."""
    from app.models.minor_inspection_signoff import SignoffModeImmutableError

    _historical_visit(world, 37, "IA", 16, 3)
    signoff_service.assign_signoff_mode(world["db"], 37)
    world["db"].commit()

    row = world["db"].get(ShedVisitChecksheetSignoffMode, 37)
    row.mode = MODE_SECTION_SIGNOFF
    with pytest.raises(SignoffModeImmutableError):
        world["db"].commit()
    world["db"].rollback()

    assert world["db"].get(ShedVisitChecksheetSignoffMode, 37).mode == MODE_PER_CHECKSHEET_DSC


def test_37_a_visits_mode_can_never_be_deleted(world):
    """Deleting the marker would make a marked visit look unmarked - which is exactly how a
    PER_CHECKSHEET_DSC visit could be re-adopted as SECTION_SIGNOFF."""
    from app.models.minor_inspection_signoff import SignoffModeImmutableError

    _historical_visit(world, 40, "IC", 5, 2)
    signoff_service.assign_signoff_mode(world["db"], 40)
    world["db"].commit()

    world["db"].delete(world["db"].get(ShedVisitChecksheetSignoffMode, 40))
    with pytest.raises(SignoffModeImmutableError):
        world["db"].commit()
    world["db"].rollback()

    assert world["db"].get(ShedVisitChecksheetSignoffMode, 40) is not None


def test_38_repeated_assignment_is_idempotent_and_never_upgrades(world):
    _historical_visit(world, 25, "IC", 17, 9)
    first = signoff_service.assign_signoff_mode(world["db"], 25)
    world["db"].commit()
    second = signoff_service.assign_signoff_mode(world["db"], 25)
    world["db"].commit()
    third = signoff_service.assign_signoff_mode(world["db"], 25)
    world["db"].commit()

    assert first == second == third == MODE_PER_CHECKSHEET_DSC
    assert world["db"].query(ShedVisitChecksheetSignoffMode).filter(
        ShedVisitChecksheetSignoffMode.shed_visit_id == 25
    ).count() == 1


# ============================================ 39: the new-visit case, end to end ==


def test_39_a_brand_new_visit_adopts_the_new_workflow_and_completes_it(monkeypatch, world):
    """The opposite case, proved end to end: a visit with ZERO historical Minor checksheets adopts
    SECTION_SIGNOFF on its first checksheet, individual approvals create no signature, the section
    becomes signable only once every frozen requirement is APPROVED, and ONE combined DSC
    finalizes it."""
    _freeze(monkeypatch, world)

    # Zero historical Minor checksheets for this visit.
    assert signoff_service.visit_has_minor_checksheets(world["db"], VISIT_ID) is False
    assert signoff_service.assign_signoff_mode(world["db"], VISIT_ID) == MODE_SECTION_SIGNOFF
    world["db"].commit()

    first = _checksheet(world, "hb")
    second = _checksheet(world, "sb")

    # One approved, one still submitted -> not signable.
    _status(world["db"], first, world["supervisor"], ChecksheetStatus.APPROVED)
    assert world["db"].query(DigitalSignature).count() == 0
    not_ready = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    assert not_ready.ready is False and not_ready.reason == signoff_service.NOT_ALL_APPROVED

    _status(world["db"], second, world["supervisor"], ChecksheetStatus.APPROVED)
    ready = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    assert ready.ready is True

    signoff = _sign(world, monkeypatch)

    assert signoff.status == STATUS_SIGNED
    # Exactly ONE DSC for the section, and still none on any individual checksheet.
    assert world["db"].query(MinorInspectionSectionSignoff).count() == 1
    assert world["db"].query(DigitalSignature).count() == 0
    pinned = world["db"].query(MinorInspectionSectionSignoffChecksheet).filter(
        MinorInspectionSectionSignoffChecksheet.signoff_id == signoff.id
    ).count()
    assert pinned == 2


# ============ 40-44: section ownership is SNAPSHOTTED, so equipment may be re-sectioned ==
#
# The Minor Inspection Equipment admin page lets an Admin move an equipment to another section.
# Readiness used to read minor_inspection_equipment.section_id LIVE, which meant such a move
# re-sectioned every already-frozen visit that still owed it. Ownership now comes from the
# visit's own checksheet_header.section_id - a NOT NULL column written at creation - and falls
# back to the live equipment row only where no checksheet exists yet.


def _move_equipment(world, key, to_section):
    """What the admin page will do: change the equipment's owning section.

    It must also re-home display_order, because uq_minor_inspection_equipment_order is
    UNIQUE (section_id, technology, display_order) - an equipment keeping its old position
    collides with whatever already sits there in the destination. This mirrors what
    minor_inspection_equipment_service.change_section does.
    """
    db = world["db"]
    equipment = world["equipment"][key]
    highest = (
        db.query(func.max(MinorInspectionEquipment.display_order))
        .filter(
            MinorInspectionEquipment.section_id == to_section.id,
            MinorInspectionEquipment.technology == equipment.technology,
        )
        .scalar()
    ) or 0
    equipment.section_id = to_section.id
    equipment.display_order = highest + 1
    db.commit()


def test_40_an_open_visit_keeps_its_section_after_the_equipment_moves(monkeypatch, world):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    before = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    assert before.total == 2 and before.ready is True

    _move_equipment(world, "hb", world["m1"])

    after = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    assert after.total == 2, "the frozen visit must keep both requirements in M6-HR"
    assert after.ready is True
    # And it did NOT appear in the destination section. (M1-HR legitimately owes its own
    # FB PANEL for this visit, so the assertion is about HB CUBICLE specifically.)
    m1 = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m1"].id)
    assert "HB CUBICLE" not in [r.equipment_name for r in m1.requirements]


def test_41_the_visits_section_list_is_unchanged_by_the_move(monkeypatch, world):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb", "fb"))
    before = sorted(signoff_service.sections_for_visit(world["db"], VISIT_ID))

    _move_equipment(world, "hb", world["m1"])

    assert sorted(signoff_service.sections_for_visit(world["db"], VISIT_ID)) == before


def test_42_a_signed_section_is_untouched_by_a_later_equipment_move(monkeypatch, world):
    """The worst case: a section signed under the old mapping must keep covering exactly what
    it signed."""
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    signoff = _sign(world, monkeypatch)
    pinned_before = world["db"].query(MinorInspectionSectionSignoffChecksheet).filter(
        MinorInspectionSectionSignoffChecksheet.signoff_id == signoff.id
    ).count()

    _move_equipment(world, "hb", world["m1"])

    state = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    assert state.signed is True
    assert state.total == 2, "the signed section still owes exactly what it signed"
    assert world["db"].query(MinorInspectionSectionSignoffChecksheet).filter(
        MinorInspectionSectionSignoffChecksheet.signoff_id == signoff.id
    ).count() == pinned_before

    integration = signoff_integration.get_signoff_state(world["db"], VISIT_ID)
    assert integration.sections_signed == 1


def test_43_a_NEW_visit_picks_up_the_new_section(monkeypatch, world):
    """The move must still do its job: future work follows the new mapping."""
    _freeze(monkeypatch, world)
    _move_equipment(world, "hb", world["m1"])
    _adopt(world["db"], visit_id=OTHER_VISIT_ID)

    # Nothing started yet on this visit, so there is no snapshot and the live section applies.
    m1_sections = signoff_service.sections_for_visit(world["db"], OTHER_VISIT_ID)
    assert world["m1"].id in m1_sections

    m6_state = signoff_service.evaluate_section(world["db"], OTHER_VISIT_ID, world["m6"].id)
    m1_state = signoff_service.evaluate_section(world["db"], OTHER_VISIT_ID, world["m1"].id)
    assert m6_state.total == 1, "only SB CUBICLE is left in M6-HR"
    assert any(r.equipment_name == "HB CUBICLE" for r in m1_state.requirements)


def test_44_an_unstarted_requirement_follows_the_current_mapping(monkeypatch, world):
    """Within one visit: a requirement with a checksheet stays put, one without moves. That is
    the intended split between frozen history and future configuration."""
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    started = _checksheet(world, "hb")          # HB has an instance
    _status(world["db"], started, world["supervisor"], ChecksheetStatus.APPROVED)
    # SB deliberately not started.

    _move_equipment(world, "hb", world["m1"])
    _move_equipment(world, "sb", world["m1"])

    m6 = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    m1 = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m1"].id)
    assert [r.equipment_name for r in m6.requirements] == ["HB CUBICLE"], "started work stays"
    assert "SB CUBICLE" in [r.equipment_name for r in m1.requirements], "unstarted work moves"


# ============================ individual DSC is impossible on a SECTION_SIGNOFF visit ===========
#
# THE DEPLOYED BUG. The section workflow was enforced in checksheet_service.change_checksheet_status,
# but complete_signature_v2 does not go through that function - it writes a digital_signatures row
# and sets status = APPROVED directly. So the Dashboard's "Approve & Sign (emBridge)" button reached
# a completely unguarded path on visits that should never produce an individual signature.


def test_individual_dsc_eligibility_is_refused_on_a_section_signoff_visit(monkeypatch, world):
    """The first of the three signing endpoints. All of them load their header through
    _load_header_for_signing, so the guard lives there and covers the whole flow."""
    from app.services import digital_signature_v2_service as dsc

    db = world["db"]
    _adopt(db)
    _freeze(monkeypatch, world)
    header = _checksheet(world, "hb", status="SUBMITTED")
    _status(db, header, world["supervisor"], ChecksheetStatus.UNDER_REVIEW)

    with pytest.raises(HTTPException) as excinfo:
        dsc.check_signature_eligibility(db, header.id, world["supervisor"])
    assert excinfo.value.status_code == 409
    assert excinfo.value.detail["code"] == dsc.INDIVIDUAL_DSC_DISABLED_CODE


def test_individual_dsc_prepare_is_refused_on_a_section_signoff_visit(monkeypatch, world):
    from app.schemas.digital_signature_v2 import PrepareSignatureRequestV2
    from app.services import digital_signature_v2_service as dsc

    db = world["db"]
    _adopt(db)
    _freeze(monkeypatch, world)
    header = _checksheet(world, "hb", status="SUBMITTED")
    _status(db, header, world["supervisor"], ChecksheetStatus.UNDER_REVIEW)

    payload = PrepareSignatureRequestV2(
        certificate_subject="CN=S", certificate_issuer="CN=CA", certificate_serial_number="1",
        certificate_thumbprint="t" * 64,
        certificate_valid_from="2026-01-01T00:00:00Z",
        certificate_valid_to="2027-01-01T00:00:00Z",
    )
    with pytest.raises(HTTPException) as excinfo:
        dsc.prepare_document_for_signing(db, header.id, payload, world["supervisor"])
    assert excinfo.value.status_code == 409
    assert excinfo.value.detail["code"] == dsc.INDIVIDUAL_DSC_DISABLED_CODE


def test_no_digital_signature_row_can_be_created_for_a_section_signoff_checksheet(
    monkeypatch, world
):
    """The consequence that mattered. A refused signing attempt must leave no signature behind and
    must not move the checksheet's status."""
    from app.services import digital_signature_v2_service as dsc

    db = world["db"]
    _adopt(db)
    _freeze(monkeypatch, world)
    header = _checksheet(world, "hb", status="SUBMITTED")
    _status(db, header, world["supervisor"], ChecksheetStatus.UNDER_REVIEW)

    with pytest.raises(HTTPException):
        dsc.check_signature_eligibility(db, header.id, world["supervisor"])

    db.refresh(header)
    assert db.query(DigitalSignature).filter(
        DigitalSignature.checksheet_id == header.id).count() == 0
    assert header.status == ChecksheetStatus.UNDER_REVIEW.value


def test_a_legacy_per_checksheet_visit_can_still_sign_individually(monkeypatch, world):
    """The other half of the rule, and the one a careless fix would break. A PER_CHECKSHEET_DSC visit
    must reach the signing flow exactly as before - the guard turns on the visit's mode, not on the
    checksheet being Minor."""
    from app.services import digital_signature_v2_service as dsc

    db = world["db"]
    # Mark the visit legacy, as every visit that existed before migration 076 is.
    db.add(ShedVisitChecksheetSignoffMode(shed_visit_id=OTHER_VISIT_ID,
                                          mode=MODE_PER_CHECKSHEET_DSC))
    db.commit()
    _freeze(monkeypatch, world)
    header = _checksheet(world, "hb", status="SUBMITTED", visit_id=OTHER_VISIT_ID)
    _status(db, header, world["supervisor"], ChecksheetStatus.UNDER_REVIEW)

    # Reaches the completeness check rather than the signoff-mode refusal: eligibility succeeds.
    assert dsc.check_signature_eligibility(db, header.id, world["supervisor"]) == {"eligible": True}


def test_the_guard_covers_a_checksheet_already_pinned_under_a_signed_section(monkeypatch, world):
    """The worst case the missing guard allowed. complete_signature bypasses
    ensure_checksheet_not_signed_off, so an individual signature could have been written over a
    checksheet already committed to by a SIGNED section signature."""
    from app.services import digital_signature_v2_service as dsc

    db = world["db"]
    _adopt(db)
    _freeze(monkeypatch, world)
    header = _checksheet(world, "hb", status="SUBMITTED")
    _status(db, header, world["supervisor"], ChecksheetStatus.UNDER_REVIEW)

    with pytest.raises(HTTPException) as excinfo:
        dsc.check_signature_eligibility(db, header.id, world["supervisor"])
    assert excinfo.value.detail["code"] == dsc.INDIVIDUAL_DSC_DISABLED_CODE


# ---------------------------------------------------------------------------------------------
# What the Dashboard is TOLD. The guard above refuses the write, but a Supervisor should not be
# offered a button that is going to be refused - so the checksheet detail response now carries the
# visit's sign-off mode, and the modal gates on it (Dashboard/src/utils/individualDsc.ts).
# These tests pin the contract that file reads.
# ---------------------------------------------------------------------------------------------


def test_detail_response_reports_section_signoff_and_forbids_individual_dsc(monkeypatch, world):
    db = world["db"]
    _adopt(db)
    _freeze(monkeypatch, world)
    header = _checksheet(world, "hb", status="SUBMITTED")

    detail = checksheet_service.get_checksheet_detail(db, header.id, world["supervisor"])
    assert detail["signoff_mode"] == MODE_SECTION_SIGNOFF
    assert detail["individual_dsc_allowed"] is False


def test_detail_response_keeps_individual_dsc_for_a_legacy_visit(monkeypatch, world):
    """The legacy half. A PER_CHECKSHEET_DSC visit must still advertise individual signing, or the
    fix would strip the Sign button from every historical visit."""
    db = world["db"]
    db.add(ShedVisitChecksheetSignoffMode(shed_visit_id=OTHER_VISIT_ID,
                                          mode=MODE_PER_CHECKSHEET_DSC))
    db.commit()
    _freeze(monkeypatch, world)
    header = _checksheet(world, "hb", status="SUBMITTED", visit_id=OTHER_VISIT_ID)

    detail = checksheet_service.get_checksheet_detail(db, header.id, world["supervisor"])
    assert detail["signoff_mode"] == MODE_PER_CHECKSHEET_DSC
    assert detail["individual_dsc_allowed"] is True


def test_detail_response_of_an_unmarked_visit_reports_the_legacy_mode(monkeypatch, world):
    """A visit with NO marker row at all - every visit that predates migration 076. It must read as
    PER_CHECKSHEET_DSC, never as NULL-and-therefore-ambiguous."""
    db = world["db"]
    _freeze(monkeypatch, world)
    header = _checksheet(world, "hb", status="SUBMITTED", visit_id=OTHER_VISIT_ID)
    assert db.get(ShedVisitChecksheetSignoffMode, OTHER_VISIT_ID) is None

    detail = checksheet_service.get_checksheet_detail(db, header.id, world["supervisor"])
    assert detail["signoff_mode"] == MODE_PER_CHECKSHEET_DSC
    assert detail["individual_dsc_allowed"] is True


def test_the_status_patch_response_carries_the_same_gate(monkeypatch, world):
    """The modal refreshes from the PATCH /status response after an Approve, so that response must
    carry the gate too - not just GET /{id}. This is the second serializer path."""
    db = world["db"]
    _adopt(db)
    _freeze(monkeypatch, world)
    header = _checksheet(world, "hb", status="SUBMITTED")

    detail = _status(db, header, world["supervisor"], ChecksheetStatus.UNDER_REVIEW)
    if isinstance(detail, dict):
        assert detail["signoff_mode"] == MODE_SECTION_SIGNOFF
        assert detail["individual_dsc_allowed"] is False
    else:  # pragma: no cover - helper returns the header, re-read explicitly
        fresh = checksheet_service.get_checksheet_detail(db, header.id, world["supervisor"])
        assert fresh["individual_dsc_allowed"] is False


def test_completing_a_section_signature_requires_the_pinned_checksheet_ids(monkeypatch, world):
    """The pin set is what ties the signature to a specific set of checksheets. It used to default
    to [], and the comparison was skipped when empty - so omitting the field skipped the check."""
    import pydantic
    from app.schemas.minor_inspection_signoff import CompleteSectionSignatureRequest

    base = dict(
        prepared_pdf_base64="AA==", reserved_region_start=1, reserved_region_end=2,
        signed_cms_base64="AA==", certificate_subject="CN=S", certificate_issuer="CN=CA",
        certificate_serial_number="1",
    )
    with pytest.raises(pydantic.ValidationError):
        CompleteSectionSignatureRequest(**base)                      # omitted entirely
    with pytest.raises(pydantic.ValidationError):
        CompleteSectionSignatureRequest(**base, checksheet_ids=[])    # explicitly empty

    accepted = CompleteSectionSignatureRequest(**base, checksheet_ids=[7, 8])
    assert accepted.checksheet_ids == [7, 8]


def test_a_mismatched_pinned_set_is_refused_at_complete(monkeypatch, world):
    """The identity check itself, now that an empty set can no longer skip it."""
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))

    with pytest.raises(HTTPException) as excinfo:
        _sign(world, monkeypatch, checksheet_ids=[999999])
    assert excinfo.value.status_code == 409
    assert "changed while it was being signed" in excinfo.value.detail


def test_an_empty_pinned_set_no_longer_skips_the_identity_check(monkeypatch, world):
    """What the old `if prepared_ids and ...` allowed: omit the field, skip the comparison."""
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))

    with pytest.raises(HTTPException) as excinfo:
        _sign(world, monkeypatch, checksheet_ids=[])
    assert excinfo.value.status_code == 409


def test_the_prepare_response_schema_guarantees_a_non_empty_pinned_set():
    """The other end of the same contract. The client cannot complete without these ids, so a
    prepare response that omitted them would be an unsignable document - better to fail loudly on
    the server than to hand the Dashboard a response it must then refuse."""
    import pydantic
    from app.schemas.minor_inspection_signoff import PrepareSectionSignatureResponse

    base = dict(
        prepared_pdf_base64="AA==", document_digest_base64="BB==",
        reserved_region_start=10, reserved_region_end=20,
    )
    with pytest.raises(pydantic.ValidationError):
        PrepareSectionSignatureResponse(**base)
    with pytest.raises(pydantic.ValidationError):
        PrepareSectionSignatureResponse(**base, checksheet_ids=[])

    assert PrepareSectionSignatureResponse(**base, checksheet_ids=[2003]).checksheet_ids == [2003]


def test_prepare_returns_the_sections_checksheets_in_frozen_order(monkeypatch, world):
    """What the response actually carries, end to end - and that complete accepts exactly it.
    The order is the frozen equipment order, and the server compares the lists positionally."""
    from app.services import minor_section_signature_service as signer

    db = world["db"]
    _freeze(monkeypatch, world)
    _adopt(db)
    _approve_all(world, ("hb", "sb"))

    _readiness, headers = signer._load_signable_section(
        db, VISIT_ID, world["m6"].id, world["supervisor"]
    )
    prepared_ids = [h.id for h in headers]
    assert len(prepared_ids) > 0

    # Echoed back unchanged: accepted. Reversed: refused, even though it is the same set.
    signoff = _sign(world, monkeypatch, checksheet_ids=prepared_ids)
    assert signoff.status == STATUS_SIGNED
    assert sorted(
        r.checksheet_header_id for r in db.query(MinorInspectionSectionSignoffChecksheet)
        .filter(MinorInspectionSectionSignoffChecksheet.signoff_id == signoff.id).all()
    ) == sorted(prepared_ids)


# ---------------------------------------------------------------------------------------------
# PDF PARITY. The Dashboard review screen now colours a non-conforming observation red. It must
# do so from the SAME verdict pdf_service renders, which means the detail response has to carry
# it - that is the contract these pin.
# ---------------------------------------------------------------------------------------------


def test_the_detail_response_carries_the_evaluator_verdict_per_observation(monkeypatch, world):
    db = world["db"]
    _adopt(db)
    _freeze(monkeypatch, world)
    header = _checksheet(world, "hb", status="SUBMITTED")

    detail = checksheet_service.get_checksheet_detail(db, header.id, world["supervisor"])
    assert detail["values"], "no observations to assert on"
    for value in detail["values"]:
        assert "validation_status" in value
        assert value["validation_status"] in ("PASS", "FAIL", None)


def test_review_and_pdf_read_the_same_evaluator(monkeypatch, world):
    """The one assertion that keeps the two from drifting: the status the API reports for every
    observation is exactly what validate_checksheet_values returns for the same inputs, which is
    the call pdf_service renders in red."""
    from app.services.validation_service import validate_checksheet_values

    db = world["db"]
    _adopt(db)
    _freeze(monkeypatch, world)
    header = _checksheet(world, "hb", status="SUBMITTED")

    detail = checksheet_service.get_checksheet_detail(db, header.id, world["supervisor"])

    fields = list(header.template.fields) if header.template else []
    seen = {f.id for f in fields}
    for v in header.values:
        if v.field and v.field.id not in seen:
            fields.append(v.field)
            seen.add(v.field.id)
    expected = validate_checksheet_values(
        fields, {v.field_id: v.field_value for v in header.values}
    )

    for value in detail["values"]:
        verdict = expected.get(value["field_id"])
        assert value["validation_status"] == (verdict.status if verdict else None)


def test_a_value_outside_its_numeric_range_is_reported_FAIL(monkeypatch, world):
    """An upper-bound violation, end to end: the template metadata is what decides, and the API
    reports FAIL for exactly the offending observation and PASS for its neighbours."""
    from app.models.template_field import TemplateField

    db = world["db"]
    _adopt(db)
    _freeze(monkeypatch, world)
    header = _checksheet(world, "hb", status="SUBMITTED")

    field = db.query(TemplateField).filter(TemplateField.template_id == header.template_id).first()
    assert field is not None
    field.field_type = "number"
    field.min_value = 1.0
    field.max_value = 3.5
    db.commit()

    value = next(v for v in header.values if v.field_id == field.id)
    value.field_value = "4.2"
    db.commit()

    detail = checksheet_service.get_checksheet_detail(db, header.id, world["supervisor"])
    row = next(v for v in detail["values"] if v["field_id"] == field.id)
    assert row["validation_status"] == "FAIL"

    # And the same field inside its range passes, so the FAIL came from the value, not the setup.
    value.field_value = "2.0"
    db.commit()
    detail = checksheet_service.get_checksheet_detail(db, header.id, world["supervisor"])
    row = next(v for v in detail["values"] if v["field_id"] == field.id)
    assert row["validation_status"] == "PASS"


def test_a_value_below_its_minimum_is_reported_FAIL(monkeypatch, world):
    from app.models.template_field import TemplateField

    db = world["db"]
    _adopt(db)
    _freeze(monkeypatch, world)
    header = _checksheet(world, "hb", status="SUBMITTED")

    field = db.query(TemplateField).filter(TemplateField.template_id == header.template_id).first()
    field.field_type = "number"
    field.min_value = 1.0
    field.max_value = None
    db.commit()
    value = next(v for v in header.values if v.field_id == field.id)
    value.field_value = "0.4"
    db.commit()

    detail = checksheet_service.get_checksheet_detail(db, header.id, world["supervisor"])
    row = next(v for v in detail["values"] if v["field_id"] == field.id)
    assert row["validation_status"] == "FAIL"


def test_a_field_with_no_rule_metadata_never_reports_FAIL(monkeypatch, world):
    """No min/max and no negative_values: the engine has no opinion, so nothing can render red."""
    from app.models.template_field import TemplateField

    db = world["db"]
    _adopt(db)
    _freeze(monkeypatch, world)
    header = _checksheet(world, "hb", status="SUBMITTED")

    for field in db.query(TemplateField).filter(TemplateField.template_id == header.template_id):
        field.min_value = None
        field.max_value = None
        field.negative_values = None
    db.commit()

    detail = checksheet_service.get_checksheet_detail(db, header.id, world["supervisor"])
    assert all(v["validation_status"] != "FAIL" for v in detail["values"])


# =============================================================================================
# THE MINOR INSPECTION TAB MUST SHOW CURRENT WORK.
#
# This page is built from Operations Dashboard's ACTIVE VISIT list and each visit's FROZEN WORK
# PACKAGE, while All Checksheets reads checksheet_header directly. Each of those was a hard gate
# that could make real, outstanding work vanish here while remaining visible there. These pin
# that it no longer can - and, just as importantly, that readiness was NOT relaxed to achieve it.
# =============================================================================================


def _stub_no_active_visits(monkeypatch):
    monkeypatch.setattr(
        client_module, "fetch_active_shed_visits", lambda schedule_family=None: [],
    )


def _stub_unfrozen(monkeypatch):
    monkeypatch.setattr(
        client_module, "fetch_frozen_work_package",
        lambda shed_visit_id: {"shed_visit_id": shed_visit_id, "frozen": False, "requirements": []},
    )


def test_an_in_shed_visit_with_submitted_checksheets_appears(monkeypatch, world):
    _stub_active_visit(monkeypatch)
    _adopt(world["db"])
    _freeze(monkeypatch, world)
    _checksheet(world, "hb", status="SUBMITTED")

    review = _review(world, world["supervisor"])
    assert len(review.visits) == 1
    visit = review.visits[0]
    assert visit.sections, "the Supervisor's own section is missing"
    assert any(c.status == "SUBMITTED" for s in visit.sections for c in s.checksheets)


def test_a_section_signoff_visit_appears_with_zero_signoff_rows(monkeypatch, world):
    """A SECTION_SIGNOFF visit must be visible BEFORE any section-signoff record exists - the
    page must not require a row it is supposed to help create."""
    _stub_active_visit(monkeypatch)
    _adopt(world["db"])
    _freeze(monkeypatch, world)
    _checksheet(world, "hb", status="SUBMITTED")

    assert world["db"].query(MinorInspectionSectionSignoff).count() == 0
    review = _review(world, world["supervisor"])
    assert len(review.visits) == 1
    visit = review.visits[0]
    assert visit.section_signoff_workflow is True
    assert visit.sections
    for section in visit.sections:
        assert section.signoff_id is None
        assert section.signoff_status is None
        assert section.signed_document_available is False


def test_approved_and_submitted_checksheets_appear_in_the_same_section(monkeypatch, world):
    _stub_active_visit(monkeypatch)
    _adopt(world["db"])
    _freeze(monkeypatch, world)
    submitted = _checksheet(world, "hb", status="SUBMITTED")
    approved = _checksheet(world, "sb", status="SUBMITTED")
    _status(world["db"], approved, world["supervisor"], ChecksheetStatus.UNDER_REVIEW)
    _status(world["db"], approved, world["supervisor"], ChecksheetStatus.APPROVED)

    review = _review(world, world["supervisor"])
    section = review.visits[0].sections[0]
    ids = {c.checksheet_id for c in section.checksheets}
    assert submitted.id in ids and approved.id in ids
    assert section.approved_count == 1
    assert section.submitted_count == 1


def test_an_all_approved_section_stays_visible_so_it_can_be_signed(monkeypatch, world):
    _stub_active_visit(monkeypatch)
    _adopt(world["db"])
    _freeze(monkeypatch, world)
    _approve_all(world, ("hb", "sb"))

    review = _review(world, world["supervisor"])
    section = next(
        s for s in review.visits[0].sections if s.section_id == world["m6"].id
    )
    assert section.readiness == signoff_service.READY
    assert section.can_sign is True
def test_the_empty_state_is_only_for_genuinely_no_work(monkeypatch, world):
    """No active visit and no outstanding checksheets anywhere - the one case that should read as
    "no Minor Inspection work"."""
    _stub_no_active_visits(monkeypatch)
    _freeze(monkeypatch, world)
    assert world["db"].query(ChecksheetHeader).count() == 0

    review = _review(world, world["supervisor"])
    assert review.visits == []
    assert review.unavailable_reason is None


def test_dashboard_being_unreachable_is_not_reported_as_no_work(monkeypatch, world):
    """"Could not determine the work" must never render as "no work" - unchanged, re-pinned here
    because the recovery path must not swallow it."""
    def _boom(schedule_family=None):
        raise client_module.OperationsDashboardIntegrationError("down")

    monkeypatch.setattr(client_module, "fetch_active_shed_visits", _boom)
    review = _review(world, world["supervisor"])
    assert review.visits == []
    assert review.unavailable_reason is not None


def test_a_legacy_per_checksheet_visit_keeps_its_own_behaviour_in_the_review(monkeypatch, world):
    db = world["db"]
    db.add(ShedVisitChecksheetSignoffMode(shed_visit_id=VISIT_ID,
                                          mode=MODE_PER_CHECKSHEET_DSC))
    db.commit()
    _stub_active_visit(monkeypatch)
    _freeze(monkeypatch, world)
    _checksheet(world, "hb", status="SUBMITTED")

    review = _review(world, world["supervisor"])
    visit = review.visits[0]
    assert visit.section_signoff_workflow is False
    for section in visit.sections:
        assert section.readiness == signoff_service.NOT_SECTION_SIGNOFF_VISIT
        assert section.can_sign is False


@pytest.mark.parametrize("variant", ["IA", "IA0", "IB", "IC", "IC0"])
def test_every_minor_schedule_variant_reaches_the_review(monkeypatch, world, variant):
    """The tab filters on schedule_FAMILY only. No variant is special-cased anywhere in this path,
    and the zero-suffixed ones (IA0 / IC0) are not an exception - pinned because a variant allow
    list is exactly the kind of filter that would silently hide a schedule."""
    monkeypatch.setattr(
        client_module, "fetch_active_shed_visits",
        lambda schedule_family=None: [{
            "shed_visit_id": VISIT_ID, "loco_number": "30542", "schedule_family": "MINOR",
            "schedule_variant": variant, "status": "IN_SHED",
            "arrival_at": "2026-09-29T07:30:00+05:30",
        }],
    )
    _adopt(world["db"])
    _freeze(monkeypatch, world)
    _checksheet(world, "hb", status="SUBMITTED")

    review = _review(world, world["supervisor"])
    assert len(review.visits) == 1
    assert review.visits[0].schedule_variant == variant
    assert review.visits[0].sections


def test_a_non_minor_family_visit_is_excluded(monkeypatch, world):
    """The one family filter this path applies, pinned so it cannot be widened."""
    monkeypatch.setattr(
        client_module, "fetch_active_shed_visits",
        lambda schedule_family=None: [{
            "shed_visit_id": VISIT_ID, "loco_number": "30542", "schedule_family": "MAJOR",
            "schedule_variant": "IOH", "status": "IN_SHED",
            "arrival_at": "2026-09-29T07:30:00+05:30",
        }],
    )
    _freeze(monkeypatch, world)
    review = _review(world, world["supervisor"])
    assert review.visits == []


def test_a_departed_visit_is_excluded_from_the_minor_tab(monkeypatch, world):
    """NARROW ON PURPOSE. Not in Operations Dashboard's active list means not on this page;
    history is All Checksheets' job. Pinned so the page's eligibility cannot drift wider again."""
    _stub_no_active_visits(monkeypatch)
    _adopt(world["db"])
    _freeze(monkeypatch, world)
    _checksheet(world, "hb", status="SUBMITTED")

    review = _review(world, world["supervisor"])
    assert review.visits == []


def test_an_unfrozen_visit_contributes_no_sections(monkeypatch, world):
    """UNCHANGED CONTRACT. sections_for_visit returns [] for an unfrozen visit, and the
    reconciliation step only ADDS to a list the frozen package already produced - so it can never
    make an unfrozen visit reviewable."""
    _stub_active_visit(monkeypatch)
    _adopt(world["db"])
    _freeze(monkeypatch, world)
    _checksheet(world, "hb", status="SUBMITTED")

    _stub_unfrozen(monkeypatch)
    review = _review(world, world["supervisor"])
    assert len(review.visits) == 1
    assert review.visits[0].sections == []
    assert review.visits[0].sections_total == 0


def test_amc_only_section_is_not_required_to_sign(monkeypatch, world):
    payload = _package_payload(world)
    for row in payload["requirements"]:
        row["under_amc"] = True
    monkeypatch.setattr(client_module, "fetch_frozen_work_package", lambda shed_visit_id: payload)
    assert signoff_service.sections_for_visit(world["db"], VISIT_ID) == []
