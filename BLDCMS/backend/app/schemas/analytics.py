from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel


class DailyTrendPoint(BaseModel):
    date: str
    count: int


class SectionCount(BaseModel):
    section_id: Optional[int] = None
    section_name: Optional[str] = None
    count: int


class EquipmentCount(BaseModel):
    equipment_id: Optional[int] = None
    equipment_name: Optional[str] = None
    count: int


class StatusDistribution(BaseModel):
    DRAFT: int = 0
    SUBMITTED: int = 0
    UNDER_REVIEW: int = 0
    APPROVED: int = 0
    REJECTED: int = 0


class ScheduleCount(BaseModel):
    """Schedule always comes from the checksheet's own shed-visit-derived columns, never from
    parsing a template name."""
    schedule_family: Optional[str] = None
    schedule_variant: Optional[str] = None
    count: int


class LocomotiveCount(BaseModel):
    locomotive_id: Optional[int] = None
    loco_number: Optional[str] = None
    count: int


class TechnicianCount(BaseModel):
    technician_mobile: Optional[str] = None
    technician_name: Optional[str] = None
    count: int


class ActiveVisitWorkload(BaseModel):
    """One currently-in-shed locomotive and the checksheet work recorded against that visit.

    This is the unit that gives every other chart its operational meaning - "loco 39018 is under
    IA and has 4 submitted / 1 rejected checksheets" - as opposed to a bare equipment tally.
    """
    shed_visit_id: int
    loco_number: str
    locomotive_id: Optional[int] = None
    schedule_family: Optional[str] = None
    schedule_variant: Optional[str] = None
    arrival_at: Optional[datetime] = None
    total: int = 0
    draft: int = 0
    submitted: int = 0
    under_review: int = 0
    approved: int = 0
    rejected: int = 0


class RecentActivityItem(BaseModel):
    checksheet_id: int
    event: str
    at: datetime
    actor_name: Optional[str] = None
    actor_role: Optional[str] = None
    locomotive_number: Optional[str] = None
    equipment_name: Optional[str] = None
    section_name: Optional[str] = None


class ChecksheetAnalyticsSummary(BaseModel):
    total_locomotives: int
    total_equipment: int
    total_technicians: int
    total_supervisors: int
    today_submitted: int
    pending_review: int
    signed: int
    rejected: int
    needs_correction: int
    daily_trend: List[DailyTrendPoint]
    by_section: List[SectionCount]
    by_equipment: List[EquipmentCount]
    status_distribution: StatusDistribution
    recent_activity: List[RecentActivityItem]

    # Production-reset phase: operational dimensions. All derived from checksheet_header's own
    # authoritative columns (schedule_family/schedule_variant/shed_visit_id), populated from the
    # owning shed visit at creation time - never inferred from template names.
    by_schedule: List[ScheduleCount] = []
    by_locomotive: List[LocomotiveCount] = []
    by_technician: List[TechnicianCount] = []

    # Currently-in-shed locomotives and their work. Empty when no locomotive is in shed.
    active_visit_workload: List[ActiveVisitWorkload] = []
    # False when Operations Dashboard could not be reached, so the UI can say "shed-visit context
    # unavailable" instead of rendering an empty list as "no locomotives in shed".
    active_visits_available: bool = True
