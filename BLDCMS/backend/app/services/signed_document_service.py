"""Digitally signed checksheet documents: resolved server-side, released only after authorization.

WHERE THEY LIVE (audited)
A signed checksheet PDF is written by digital_signature_v2_service via PdfService.save_pdf_bytes
into the backend's private storage directory (backend/storage/pdfs/checksheet_<id>_signed_<ts>.pdf)
and its path recorded in checksheet_header.pdf_path, with the signature itself recorded as a
digital_signatures row. That directory is NOT web-served: nginx's BL-DCMS root is the Dashboard's
dist/ directory, and no location aliases backend/storage.

WHAT THIS MODULE GUARANTEES
  * A document is "signed" only when BOTH a digital_signatures row exists AND its PDF is present.
    An unsigned checksheet never gets a signed document - it is never regenerated or synthesized
    here (regenerating would also destroy the signature bytes; see api/checksheet._regenerate_pdf).
  * The stored path is resolved server-side and confined to the storage directory. A pdf_path that
    points anywhere else - corrupted data, or a crafted value - is refused, never opened.
  * The filesystem path never leaves the server: callers get bytes, a PDF media type and a safe
    filename built from the checksheet id alone.
Authorization is the CALLER's job and must happen before resolve_signed_document() is called:
  * the user route (GET /checksheet/{id}/signed-document) uses authorize_checksheet_access - Admin
    all, Supervisor own section, Technician own checksheets;
  * the internal route used by Operations Dashboard trusts the internal API key and additionally
    requires the checksheet to belong to the named shed visit; Operations Dashboard authorizes its
    own user before calling it.
"""

from pathlib import Path

from fastapi import HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.models.checksheet_header import ChecksheetHeader
from app.services.pdf_service import PdfService

SIGNED_DOCUMENT_NOT_AVAILABLE = "SIGNED_DOCUMENT_NOT_AVAILABLE"
SIGNED_DOCUMENT_API_PATH = "/checksheet/{checksheet_id}/signed-document"


def _storage_root() -> Path:
    return PdfService().output_dir.resolve()


def get_checksheet_or_404(db: Session, checksheet_id: int) -> ChecksheetHeader:
    header = db.query(ChecksheetHeader).filter(ChecksheetHeader.id == checksheet_id).first()
    if header is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Checksheet not found")
    return header


def _confined(path_value: str | None) -> Path | None:
    """The stored path, only if it is an existing regular file INSIDE the storage directory."""
    if not path_value:
        return None
    try:
        candidate = Path(path_value).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    root = _storage_root()
    if root not in candidate.parents or not candidate.is_file():
        return None
    return candidate


def has_signed_document(header: ChecksheetHeader) -> bool:
    return getattr(header, "digital_signature", None) is not None and _confined(header.pdf_path) is not None


def resolve_signed_document(header: ChecksheetHeader) -> Path:
    """The signed PDF on disk, or 404 SIGNED_DOCUMENT_NOT_AVAILABLE. Never regenerates."""
    if getattr(header, "digital_signature", None) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": SIGNED_DOCUMENT_NOT_AVAILABLE,
                "message": "This checksheet has not been digitally signed, so there is no signed document.",
            },
        )
    path = _confined(header.pdf_path)
    if path is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": SIGNED_DOCUMENT_NOT_AVAILABLE,
                "message": "The signed document for this checksheet could not be found.",
            },
        )
    return path


def signed_document_response(header: ChecksheetHeader) -> FileResponse:
    """Streams the signed PDF inline. The filename is derived from the id only - never from the
    stored path - and the response is marked private and not cacheable by shared caches."""
    path = resolve_signed_document(header)
    return FileResponse(
        path=str(path),
        media_type="application/pdf",
        filename=f"checksheet_{header.id}_signed.pdf",
        content_disposition_type="inline",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


def public_pdf_reference(header: ChecksheetHeader) -> str | None:
    """What API responses say instead of the stored filesystem path.

    `pdf_path` has always been returned to clients; the Android app uses it only as a presence
    flag (non-null -> offer "View PDF") and never as a location. It now carries the authenticated
    API route that serves the document, so that flag keeps working while the server's filesystem
    layout stops being disclosed."""
    # Presence is exactly what it always was - non-null whenever a path was recorded - so no
    # client's show/hide decision changes. Only the value stops being a filesystem path.
    if not header.pdf_path:
        return None
    if getattr(header, "digital_signature", None) is not None:
        return SIGNED_DOCUMENT_API_PATH.format(checksheet_id=header.id)
    return f"/checksheet/{header.id}/pdf/download"
