"""The ONE DSC operation per Minor Inspection section: prepare, sign, persist.

This is the section-level counterpart of digital_signature_v2_service, and it deliberately reuses
that module's cryptography rather than repeating it: the same emBridge prepare/finalize helpers,
the same embed_and_verify() certificate-identity and PAdES verification, the same private signed
PDF storage. Nothing here is a second signing implementation - what is new is only WHAT gets
signed (one combined document for a whole section) and WHAT gets pinned to the signature
afterwards.

WHY THE TRANSACTION LOOKS THE WAY IT DOES. Between the Dashboard rendering a Sign button and the
complete request arriving, the section can stop being signable: a technician can resubmit after a
rejection, another Supervisor can reject a checksheet, a checksheet can be edited. So readiness is
recomputed from the frozen work package at BOTH prepare and complete, and at complete the exact
checksheet ids that satisfied it are written into the pinning table inside the same transaction as
the signature. The unique index on (shed_visit_id, section_id) is what makes a duplicate
concurrent sign impossible rather than merely unlikely - two racing requests can both pass their
checks, but only one can commit.

The set of checksheets is also re-verified between prepare and complete. A document prepared while
the section was complete, then completed after something changed, is refused - the signature would
otherwise commit to a document that no longer describes the section's real state.
"""

import logging
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.checksheet_header import ChecksheetHeader
from app.models.locomotive import Locomotive
from app.models.minor_inspection_signoff import (
    STATUS_SIGNED,
    MinorInspectionSectionSignoff,
    MinorInspectionSectionSignoffChecksheet,
)
from app.models.section import Section
from app.models.user import User
from app.schemas.checksheet_header import ChecksheetStatus
from app.services import digital_signature_v2_service as dsc
from app.services import minor_inspection_signoff_service as signoff_service
from app.services.activity_log_service import Action, log_activity
from app.services.digital_signature.base import VerificationStatus
from app.services.digital_signature.errors import DigitalSignatureError, SignatureStorageError
from app.services.digital_signature.verification import compute_signature_hash
from app.services.digital_signature_v2.embridge_pdf import prepare_for_external_signing
from app.services.operations_dashboard_client import reconcile_shed_visit
from app.services.pdf_service import PdfService

logger = logging.getLogger(__name__)
pdf_service = PdfService()

PROVIDER_NAME = dsc.PROVIDER_NAME


# ============================================================================= loading ==


def _load_signable_section(
    db: Session, shed_visit_id: int, section_id: int, current_user: User
) -> tuple[signoff_service.SectionReadiness, list[ChecksheetHeader]]:
    readiness, headers, _package = _load_signable_section_with_package(db, shed_visit_id, section_id, current_user)
    return readiness, headers


def _load_signable_section_with_package(
    db: Session, shed_visit_id: int, section_id: int, current_user: User
) -> tuple[signoff_service.SectionReadiness, list[ChecksheetHeader], object]:
    """Authorize, re-evaluate readiness from the frozen package, and resolve the exact checksheets.

    Every refusal is a 4xx with the real reason, so a Supervisor looking at a stale Sign button is
    told what changed rather than being shown a generic failure.
    """
    signoff_service.authorize_section(current_user, section_id)

    # Admin is allowed to VIEW every section (see the review read model), but signing is an
    # attestation by the person responsible for the work. Nothing in the existing business rules
    # makes an Admin a signatory for a section they do not own, so this path does not invent that
    # power - an Admin who is not the section's Supervisor is refused here.
    if current_user.role == "Admin" and current_user.section_id != section_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Signing a Minor Inspection section is done by that section's Supervisor. "
                "Admins can review and download, but do not sign on a section's behalf."
            ),
        )

    # PPIO Phase 2C: the package is fetched ONCE so readiness, the document's schedule and the sign-off's
    # scope_version all come from the same active package (the shared scope lock, already held by the
    # caller, keeps a revision from committing in between).
    from app.services import frozen_work_package
    from app.services.operations_dashboard_client import OperationsDashboardIntegrationError
    try:
        package = frozen_work_package.fetch(shed_visit_id)
    except OperationsDashboardIntegrationError:
        package = None  # evaluate_section re-fetches and fails closed (WORK_PACKAGE_UNAVAILABLE)
    readiness = signoff_service.evaluate_section(db, shed_visit_id, section_id, package=package)
    if readiness.signed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This section has already been signed.",
        )
    if not readiness.ready:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=readiness.reason_text or "This section is not ready to be signed.",
        )

    ordered_ids = [r.checksheet_id for r in readiness.requirements]
    return readiness, _load_headers_in_order(db, ordered_ids), package


def _load_headers_in_order(db: Session, checksheet_ids: list[int]) -> list[ChecksheetHeader]:
    """The named checksheets, in the order given - which is the frozen equipment order, never
    alphabetical and never database order."""
    from sqlalchemy.orm import joinedload

    from app.models.checksheet_value import ChecksheetValue

    by_id = {
        h.id: h
        for h in db.query(ChecksheetHeader)
        .options(
            joinedload(ChecksheetHeader.template),
            joinedload(ChecksheetHeader.minor_inspection_equipment),
            joinedload(ChecksheetHeader.technician),
            joinedload(ChecksheetHeader.locomotive),
            joinedload(ChecksheetHeader.values).joinedload(ChecksheetValue.field),
        )
        .filter(ChecksheetHeader.id.in_(checksheet_ids))
        .all()
    }
    return [by_id[cid] for cid in checksheet_ids if cid in by_id]


def _scope_version(db: Session, shed_visit_id: int, package) -> int:
    """The maintenance scope (active package version) a new sign-off attests. Database first (same
    database, read under the caller's shared scope lock), then the fetched package, else 1."""
    from app.services import visit_scope_lock
    version = visit_scope_lock.active_package_version(db, shed_visit_id)
    if version is None:
        version = getattr(package, "package_version", None)
    return int(version or 1)


def _draft_signoff(
    db: Session, shed_visit_id: int, section_id: int, headers: list[ChecksheetHeader], package=None,
) -> MinorInspectionSectionSignoff:
    """An in-memory sign-off carrying the audit snapshots, used to render the document.

    Not added to the session: nothing is persisted until a verified signature exists.

    PPIO Phase 2C: the schedule printed and recorded is the visit's CURRENT one (from the active package),
    never the variant a carried-forward checksheet was originally recorded under.
    """
    first = headers[0]
    section = db.get(Section, section_id)
    locomotive = db.get(Locomotive, first.locomotive_id)
    return MinorInspectionSectionSignoff(
        shed_visit_id=shed_visit_id,
        section_id=section_id,
        schedule_variant=getattr(package, "schedule_variant", None) or first.schedule_variant,
        technology=getattr(locomotive, "technology", None) or "3_PHASE",
        locomotive_id=first.locomotive_id,
        locomotive_number_snapshot=getattr(locomotive, "loco_number", None) or str(first.locomotive_id),
        section_name_snapshot=section.name if section else str(section_id),
        # Set explicitly: this draft is never added to the session, so the relationship would otherwise stay
        # unloaded and the signed document would print "—" for Locomotive Type.
        locomotive=locomotive,
    )


# ============================================================================= prepare ==


def prepare_section_document(
    db: Session, shed_visit_id: int, section_id: int, payload, current_user: User,
):
    """Returns (prepared_pdf_bytes, document_digest, region, checksheet_ids).

    The checksheet ids are echoed back to the client and must be returned unchanged on complete,
    so a document prepared against one set of checksheets can never be completed against another.

    The document is rendered with its final visible "Digitally Signed By" block already in place,
    because the CMS signature emBridge returns is a cryptographic commitment to these exact bytes -
    re-rendering afterwards with different visible content and reusing the signature would make it
    invalid. Same constraint, and same _PreviewSignature mechanism, as the per-checksheet path.
    """
    # PPIO Phase 2B: shared visit scope lock FIRST, held to commit. Phase 2C: a revised scope is signed
    # against its CURRENT requirements (carried evidence resolved through explicit lineage, superseded
    # forms excluded) and the sign-off records the scope version it attests.
    from app.services import visit_scope_lock
    visit_scope_lock.guard_visit_write(db, shed_visit_id)
    readiness, headers, package = _load_signable_section_with_package(db, shed_visit_id, section_id, current_user)

    now = datetime.now(timezone.utc)
    valid_from = dsc._parse_certificate_datetime(payload.certificate_valid_from)
    valid_to = dsc._parse_certificate_datetime(payload.certificate_valid_to)
    if valid_to is not None and valid_to < now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The selected certificate has expired.",
        )

    log_activity(
        db, Action.SIGNATURE_INITIATED, user=current_user,
        entity_type="minor_section_signoff", entity_id=None, section_id=section_id,
        description=(
            f"{current_user.employee_id} initiated the Minor Inspection section signature for "
            f"visit {shed_visit_id}, section {section_id}"
        ),
        new_value={"provider": PROVIDER_NAME, "shed_visit_id": shed_visit_id,
                   "checksheet_count": len(headers)},
    )

    preview = dsc._PreviewSignature(
        supervisor_name=current_user.name,
        supervisor_employee_id=current_user.employee_id,
        signing_timestamp=now,
        certificate_subject=payload.certificate_subject,
        certificate_serial_number=payload.certificate_serial_number,
        certificate_issuer=payload.certificate_issuer,
        certificate_valid_from=valid_from or now,
        certificate_valid_to=valid_to or now,
        verification_status=VerificationStatus.VALID,
    )
    draft = _draft_signoff(db, shed_visit_id, section_id, headers, package)
    unsigned_pdf_bytes = pdf_service.generate_minor_section_signoff_pdf_bytes(
        draft, headers, supervisor_name=current_user.name, digital_signature=preview,
    )
    prepared_pdf_bytes, document_digest, region = prepare_for_external_signing(unsigned_pdf_bytes)
    return prepared_pdf_bytes, document_digest, region, [h.id for h in headers]


# ============================================================================ complete ==


def complete_section_signature(
    db: Session, shed_visit_id: int, section_id: int, payload, current_user: User,
    ip_address: str | None,
) -> MinorInspectionSectionSignoff:
    """Verify the returned signature, pin the exact checksheets, and persist the signed artifact."""
    import base64

    # PPIO Phase 2B: shared visit scope lock FIRST, held to commit. Phase 2C: a revised scope is signed
    # against its CURRENT requirements (carried evidence resolved through explicit lineage, superseded
    # forms excluded) and the sign-off records the scope version it attests.
    from app.services import visit_scope_lock
    visit_scope_lock.guard_visit_write(db, shed_visit_id)
    readiness, headers, package = _load_signable_section_with_package(db, shed_visit_id, section_id, current_user)

    # The set the client prepared against must still be the set that satisfies the rule. If a
    # checksheet was rejected and resubmitted between prepare and complete, the prepared document
    # no longer describes this section and the signature must not be accepted for it.
    # Unconditional: the request schema now requires a non-empty list, so an empty one can no
    # longer skip this comparison by omission.
    prepared_ids = list(payload.checksheet_ids or [])
    current_ids = [h.id for h in headers]
    if prepared_ids != current_ids:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "This section changed while it was being signed. Reload the page and sign again - "
                "the prepared document no longer matches the section's checksheets."
            ),
        )

    try:
        prepared_pdf_bytes = base64.b64decode(payload.prepared_pdf_base64)
        signed_cms_bytes = base64.b64decode(payload.signed_cms_base64)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed prepared PDF or signature payload.",
        ) from exc

    try:
        signed_pdf_bytes, certificate, verification_status = dsc.embed_and_verify(
            db,
            prepared_pdf_bytes=prepared_pdf_bytes,
            signed_cms_bytes=signed_cms_bytes,
            reserved_region_start=payload.reserved_region_start,
            reserved_region_end=payload.reserved_region_end,
            declared_subject=payload.certificate_subject,
            declared_issuer=payload.certificate_issuer,
            declared_serial=payload.certificate_serial_number,
            declared_der_base64=payload.certificate_der_base64,
        )
    except DigitalSignatureError as error:
        log_activity(
            db, error.audit_action, user=current_user,
            entity_type="minor_section_signoff", entity_id=None, section_id=section_id,
            description=(
                f"{current_user.employee_id} - Minor Inspection section signature "
                f"{getattr(error, 'stage', 'verification')} failed for visit {shed_visit_id}, "
                f"section {section_id}: {error}"
            ),
            new_value={"provider": PROVIDER_NAME, "ip_address": ip_address},
        )
        raise HTTPException(status_code=error.http_status, detail=error.user_message) from None

    now = datetime.now(timezone.utc)
    signed_pdf_path = pdf_service.save_pdf_bytes(
        signed_pdf_bytes,
        file_name_hint=f"minor_inspection_visit_{shed_visit_id}_section_{section_id}_signed",
    )
    signature_hash = compute_signature_hash(signed_pdf_bytes)

    draft = _draft_signoff(db, shed_visit_id, section_id, headers, package)
    signoff = MinorInspectionSectionSignoff(
        shed_visit_id=shed_visit_id,
        section_id=section_id,
        scope_version=_scope_version(db, shed_visit_id, package),
        schedule_variant=draft.schedule_variant,
        technology=draft.technology,
        locomotive_id=draft.locomotive_id,
        locomotive_number_snapshot=draft.locomotive_number_snapshot,
        section_name_snapshot=draft.section_name_snapshot,
        status=STATUS_SIGNED,
        signed_by_user_id=current_user.id,
        signed_by_name=current_user.name,
        signed_by_employee_id=current_user.employee_id,
        signed_at=now,
        signed_pdf_path=signed_pdf_path,
        document_hash=signature_hash,
        certificate_subject=certificate.subject,
        certificate_issuer=certificate.issuer,
        certificate_serial_number=certificate.serial_number,
        certificate_thumbprint=certificate.thumbprint,
        certificate_valid_from=certificate.valid_from,
        certificate_valid_to=certificate.valid_to,
        signature_hash=signature_hash,
        verification_status=verification_status,
        provider=PROVIDER_NAME,
    )

    try:
        db.add(signoff)
        db.flush()  # assigns signoff.id and, crucially, trips the unique index on a duplicate

        # Re-read every constituent checksheet INSIDE this transaction and confirm it is still
        # APPROVED. A concurrent rejection that committed after readiness was computed is caught
        # here, before the signature is persisted.
        still_approved = (
            db.query(ChecksheetHeader)
            .filter(
                ChecksheetHeader.id.in_(current_ids),
                ChecksheetHeader.status == ChecksheetStatus.APPROVED.value,
            )
            .count()
        )
        if still_approved != len(current_ids):
            raise _SectionChangedDuringSigning()

        for order, header in enumerate(headers, start=1):
            db.add(MinorInspectionSectionSignoffChecksheet(
                signoff_id=signoff.id,
                checksheet_header_id=header.id,
                display_order=order,
                # Migration 094: a pin belongs to the scope its sign-off attests (the database trigger
                # copies the same value); a carried checksheet may thus be pinned once per scope.
                scope_version=signoff.scope_version,
            ))
        db.commit()
        db.refresh(signoff)
    except _SectionChangedDuringSigning:
        db.rollback()
        _discard_pdf(signed_pdf_path)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "One of this section's checksheets stopped being approved while it was being "
                "signed. Nothing was signed - reload the page and try again."
            ),
        ) from None
    except IntegrityError:
        # The unique index on (shed_visit_id, section_id), or on checksheet_header_id in the
        # pinning table, refused this write: another request signed this section first. The
        # losing signature is discarded entirely - no partial artifact is left behind.
        db.rollback()
        _discard_pdf(signed_pdf_path)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This section has already been signed.",
        ) from None
    except Exception:
        db.rollback()
        _discard_pdf(signed_pdf_path)
        logger.exception(
            "Failed to persist a verified Minor Inspection section signature for visit %s, "
            "section %s - certificate_subject=%r",
            shed_visit_id, section_id, certificate.subject,
        )
        error = SignatureStorageError()
        raise HTTPException(status_code=error.http_status, detail=error.user_message) from None

    log_activity(
        db, Action.MINOR_SECTION_SIGNED, user=current_user,
        entity_type="minor_section_signoff", entity_id=signoff.id, section_id=section_id,
        description=(
            f"Minor Inspection for section {signoff.section_name_snapshot} on locomotive "
            f"{signoff.locomotive_number_snapshot} ({signoff.schedule_variant}) was digitally "
            f"signed by {current_user.employee_id}, covering {len(current_ids)} equipment "
            f"checksheets"
        ),
        new_value={
            "shed_visit_id": shed_visit_id,
            "section_id": section_id,
            "checksheet_ids": current_ids,
            "checksheet_count": len(current_ids),
            "signature_hash": signature_hash,
            "document_hash": signature_hash,
            "certificate_serial_number": certificate.serial_number,
            "certificate_subject": certificate.subject,
            "provider": PROVIDER_NAME,
            "ip_address": ip_address,
        },
    )

    # Operations Dashboard re-evaluates this visit's stages now that a section is signed - the
    # SCHEDULE_INSPECTION gate depends on it. Fire-and-forget, exactly like the per-checksheet
    # path: a failure here is logged inside reconcile_shed_visit and has no effect on this
    # already-committed signature.
    reconcile_shed_visit(shed_visit_id)
    return signoff


class _SectionChangedDuringSigning(Exception):
    """Internal control flow only - never surfaces to a caller."""


def _discard_pdf(path_value: str | None) -> None:
    """Remove a signed PDF whose transaction did not commit, so no orphan signed artifact is left
    on disk claiming to be something it is not."""
    if not path_value:
        return
    from pathlib import Path

    try:
        candidate = Path(path_value)
        if candidate.exists():
            candidate.unlink()
    except OSError:
        logger.warning("Could not remove orphaned signed PDF at %s", path_value)
