"""What BL-DCMS tells Operations Dashboard about Minor Inspection section sign-off.

Consumed by OD's SCHEDULE_INSPECTION stage gate. Deliberately small and explicit: OD must be able
to tell "this visit does not use the section sign-off workflow" from "it does, and nothing is
signed yet" - those two look identical if the answer is just a list of signed sections, and
confusing them would either strand old visits or complete new ones vacuously.
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class IntegrationMinorSectionSignoff(BaseModel):
    section_id: int
    section_name: str
    # READY_TO_SIGN / SIGNED, or null when the section owes work but has no sign-off row yet.
    status: Optional[str] = None
    signed: bool = False
    signed_at: Optional[datetime] = None
    signed_by_employee_id: Optional[str] = None
    required_checksheets: int = 0
    approved_checksheets: int = 0


class IntegrationMinorSignoffStateResponse(BaseModel):
    shed_visit_id: int
    # False for a visit that predates the cutover. OD must then apply its previous
    # submission-based rule unchanged - see app/api/integration.py's own note on why.
    section_signoff_workflow: bool
    # False when BL-DCMS could not resolve the visit's frozen work package (Operations Dashboard
    # unreachable from BL's side, or the visit has no package). OD must treat this as "unknown",
    # never as "nothing required".
    resolved: bool = True
    sections_total: int = 0
    sections_signed: int = 0
    all_sections_signed: bool = False
    sections: list[IntegrationMinorSectionSignoff] = []
