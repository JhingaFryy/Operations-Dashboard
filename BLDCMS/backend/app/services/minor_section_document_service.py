"""Releasing a signed Minor Inspection section document.

Same guarantees, and the same private storage directory, as a signed checksheet PDF - see
signed_document_service, whose confinement logic this deliberately reuses rather than
reimplementing:

  * the combined PDF is written by minor_section_signature_service into the backend's PRIVATE
    storage directory (backend/storage/pdfs), which nginx does not serve and no location aliases;
  * a stored path that points anywhere else - corrupted data, or a crafted value - is refused,
    never opened;
  * the filesystem path never leaves the server. Callers get bytes, a PDF media type and a safe
    filename built from the visit and section ids alone, so two sections of two visits can never
    collide on a human-readable locomotive number.

Authorization is the CALLER's job and happens before this module is reached (see
app/api/minor_inspection_signoff.py, which applies authorize_section first).
"""

from fastapi import HTTPException, status
from fastapi.responses import FileResponse

from app.models.minor_inspection_signoff import STATUS_SIGNED, MinorInspectionSectionSignoff
from app.services.signed_document_service import _confined

SIGNED_DOCUMENT_NOT_AVAILABLE = "SIGNED_DOCUMENT_NOT_AVAILABLE"


def has_signed_section_document(signoff: MinorInspectionSectionSignoff) -> bool:
    return signoff.status == STATUS_SIGNED and _confined(signoff.signed_pdf_path) is not None


def resolve_signed_section_document(signoff: MinorInspectionSectionSignoff) -> FileResponse:
    """Streams the signed combined PDF inline. Never regenerates it: re-rendering would produce
    different bytes and destroy the signature this document carries."""
    if signoff.status != STATUS_SIGNED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": SIGNED_DOCUMENT_NOT_AVAILABLE,
                "message": "This section has not been signed yet, so there is no signed document.",
            },
        )
    path = _confined(signoff.signed_pdf_path)
    if path is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": SIGNED_DOCUMENT_NOT_AVAILABLE,
                "message": "The signed Minor Inspection document for this section could not be found.",
            },
        )
    return FileResponse(
        path=str(path),
        media_type="application/pdf",
        filename=(
            f"minor_inspection_visit_{signoff.shed_visit_id}"
            f"_section_{signoff.section_id}_signed.pdf"
        ),
        content_disposition_type="inline",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )
