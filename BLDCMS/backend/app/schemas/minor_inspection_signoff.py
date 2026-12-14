"""Request/response shapes for the Minor Inspection section review and sign-off workflow.

The review read model is deliberately ONE response covering a whole visit rather than a dozen
small endpoints the Dashboard would have to stitch together: the page's unit of work is
"locomotive visit -> section -> equipment checksheet", and assembling that client-side from
unrelated endpoints is exactly how section scoping gets enforced in the wrong place.

What a Supervisor receives is SERVER-FILTERED to their own section. The response never carries
another section's checksheets for the client to hide.
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class MinorChecksheetItem(BaseModel):
    """One equipment checksheet inside a section."""

    requirement_id: Optional[int] = None
    checksheet_id: Optional[int] = None
    minor_inspection_equipment_id: Optional[int] = None
    template_id: int
    equipment_name: str
    display_order: int
    # None when the requirement has no instance yet - the technician has not started it.
    status: Optional[str] = None
    technician_name: Optional[str] = None
    submitted_at: Optional[datetime] = None
    approved_at: Optional[datetime] = None
    rejection_reason: Optional[str] = None
    # False for a requirement an Admin made optional for this visit: listed, never counted or blocking.
    is_required: bool = True
    # Shed-out history view: listed for reference only - never approved, rejected or signed from there.
    read_only: bool = False
    # SHIFT workflow correction (2026-12-10): a checksheet of a Shed-Out (CLOSED) visit that was submitted before
    # Shed Out may still be APPROVED by its section's Supervisor (and the section then signed) - never rejected,
    # since rejection would reopen the historical record for editing. The backend enforces the same rule.
    approve_only: bool = False
    # True once a signed section sign-off pins this checksheet: the Dashboard must not offer
    # Approve/Reject for it any more. Backend refuses either way (see change_checksheet_status).
    locked_by_signoff: bool = False
    # PPIO Phase 2D: a form recorded under an EARLIER schedule of this visit and carried into the current
    # scope through explicit requirement lineage (shown once, labelled with the schedule it was recorded under).
    carried_forward: bool = False
    recorded_schedule_variant: Optional[str] = None


class MinorSectionReview(BaseModel):
    section_id: int
    section_name: str
    total_required: int
    approved_count: int
    submitted_count: int
    rejected_count: int
    not_started_count: int
    # READY, NOT_ALL_APPROVED, MISSING_CHECKSHEETS, ALREADY_SIGNED, ... - see
    # minor_inspection_signoff_service. The Dashboard shows reason_text verbatim rather than
    # inventing its own wording for a rule the backend owns.
    readiness: str
    reason_text: Optional[str] = None
    signoff_status: Optional[str] = None
    signed_at: Optional[datetime] = None
    signed_by_name: Optional[str] = None
    signoff_id: Optional[int] = None
    signed_document_available: bool = False
    # Whether THIS user may sign THIS section. Computed on the server from the authenticated user
    # row; the Dashboard renders the button from this flag and never from a role string it holds.
    can_sign: bool = False
    checksheets: list[MinorChecksheetItem] = []
    # PPIO Phase 2D - revised maintenance scope. The current sign-off attests `signoff_scope_version`; when
    # that is an earlier scope it was CARRIED FORWARD because the section is unchanged. `resign_required`:
    # the section's earlier sign-off was superseded by a schedule revision and no current one exists yet.
    signoff_scope_version: Optional[int] = None
    signoff_carried_forward: bool = False
    signoff_scope_mismatch: bool = False
    resign_required: bool = False
    historical_signoffs: list["HistoricalSignoff"] = []


class HistoricalSignoff(BaseModel):
    """A superseded section sign-off: an accurate record of what was signed, by whom and when, for the scope it
    attested. It never covers maintenance recorded after `signed_at` or under a later scope."""

    signoff_id: int
    scope_version: int
    schedule_variant: Optional[str] = None
    signed_at: Optional[datetime] = None
    signed_by_name: Optional[str] = None
    signed_by_employee_id: Optional[str] = None
    superseded_at: Optional[datetime] = None
    checksheet_count: int = 0
    signed_document_available: bool = False


class MinorVisitReview(BaseModel):
    shed_visit_id: int
    loco_number: str
    locomotive_type: Optional[str] = None
    schedule_variant: Optional[str] = None
    technology: Optional[str] = None
    arrival_at: Optional[datetime] = None
    # False for a visit that predates the cutover: its Minor checksheets are approved and signed
    # individually, exactly as before, and no section sign-off is offered.
    section_signoff_workflow: bool = True
    total_required: int = 0
    approved_count: int = 0
    sections_total: int = 0
    sections_signed: int = 0
    sections: list[MinorSectionReview] = []
    # PPIO Phase 2D: the visit's maintenance scope (active package version). The Dashboard echoes it on
    # protected writes (X-Expected-Scope-Version) so a stale page can never act on a revised scope.
    scope_version: Optional[int] = None
    scope_revised: bool = False
    sections_resign_required: int = 0
    # Shed-out history (read-only view): the visit has left the shed; nothing here may be signed or reviewed.
    read_only: bool = False
    status: Optional[str] = None
    departed_at: Optional[datetime] = None


class MinorReviewResponse(BaseModel):
    visits: list[MinorVisitReview] = []
    # History mode only (bounded, server-side): the page of shed-out visits returned and the total matching.
    history: bool = False
    total: Optional[int] = None
    page: Optional[int] = None
    page_size: Optional[int] = None
    # Set when Operations Dashboard could not be reached, so the caller can tell "no work" from
    # "could not determine the work". Never silently rendered as an empty page.
    unavailable_reason: Optional[str] = None


class PrepareSectionSignatureRequest(BaseModel):
    """Same certificate declaration as the per-checksheet path (PrepareSignatureRequestV2) - see
    that schema for why these are declared before signing and re-derived afterwards."""

    certificate_subject: str
    certificate_issuer: str
    certificate_serial_number: str
    certificate_valid_from: Optional[str] = None
    certificate_valid_to: Optional[str] = None


class PrepareSectionSignatureResponse(BaseModel):
    prepared_pdf_base64: str
    document_digest_base64: str
    reserved_region_start: int
    reserved_region_end: int
    # The exact checksheets this document was rendered from, echoed back on complete so a document
    # prepared against one set can never be completed against another.
    #
    # Non-empty is DECLARED, not merely true in practice. prepare only reaches this point through
    # _load_signable_section, which refuses unless the section is READY - and a section with no
    # requirements is NOT_READY (NO_REQUIREMENTS), so the list cannot legitimately be empty. Saying
    # so here means a future regression fails loudly on the server instead of quietly handing the
    # client an empty set it would then be unable to complete with.
    checksheet_ids: list[int] = Field(..., min_length=1)


class CompleteSectionSignatureRequest(BaseModel):
    prepared_pdf_base64: str
    reserved_region_start: int
    reserved_region_end: int
    signed_cms_base64: str
    certificate_subject: str
    certificate_issuer: str
    certificate_serial_number: str
    certificate_der_base64: Optional[str] = None
    token_label: Optional[str] = None
    # REQUIRED, and required to be non-empty. These are the exact checksheets the prepared document
    # was rendered from; complete_section_signature refuses the signature unless they are still
    # precisely the checksheets that satisfy the section. Defaulting this to [] used to let a
    # client skip that identity check simply by omitting the field.
    checksheet_ids: list[int] = Field(..., min_length=1)


class MinorSectionSignoffResponse(BaseModel):
    id: int
    shed_visit_id: int
    section_id: int
    section_name: str
    locomotive_number: str
    schedule_variant: str
    status: str
    signed_by_name: Optional[str] = None
    signed_by_employee_id: Optional[str] = None
    signed_at: Optional[datetime] = None
    certificate_subject: Optional[str] = None
    certificate_serial_number: Optional[str] = None
    signature_hash: Optional[str] = None
    checksheet_count: int = 0


MinorSectionReview.model_rebuild()
