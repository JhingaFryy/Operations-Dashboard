from pydantic import BaseModel


class LoginRequest(BaseModel):
    employee_id: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class SectionBrief(BaseModel):
    id: int
    code: str
    name: str


class Capabilities(BaseModel):
    can_read_booking_pool: bool = False
    can_skip_test_before: bool = False
    """What this account may do, decided ENTIRELY server-side by app/core/authz.py.

    The frontend uses these for PRESENTATION only - hiding a control the user cannot use. Every
    one is independently re-enforced on the endpoint itself, so a tampered client gains nothing.
    """

    can_access_operations_dashboard: bool = False
    can_manage_loco_movement: bool = False
    #: Add Locomotive (Admin + SHIFT/PPIO Supervisors by section code) - 2026-11-19.
    can_manage_locomotives: bool = False
    #: The RESOLVED section kind. The frontend reads this rather than inferring "planner" from
    #: the absence of some other capability - see src/auth/permissions.isPlanningUser.
    is_planning_section: bool = False
    can_manage_own_section_bookings: bool = False
    #: Cross-section operational visibility - Admin only, never a Supervisor.
    can_access_all_sections: bool = False
    can_admin: bool = False
    #: PPIO centralized planning, Phase 1 (2026-11-26). An active PPIO Supervisor OR Technician -
    #: identical capabilities, decided by section code (core/authz.is_ppio_member).
    is_ppio_member: bool = False
    #: Organization-wide operational READ visibility (Admin, PPIO). Reads only.
    can_read_operations_org_wide: bool = False
    #: Shed In (Admin, SHIFT Supervisors, PPIO). Start/Complete/Ready/Shed Out stay can_manage_loco_movement.
    can_shed_in: bool = False
    #: Schedule Planning: assign a visit's initial schedule (Admin, PPIO).
    can_assign_schedule: bool = False
    # PPIO Phase 2: revise an assigned schedule (PPIO only, revision flag on).
    can_revise_schedule: bool = False


class Permissions(BaseModel):
    can_add_booking_sections: bool
    can_route_bookings: bool = False
    can_manage_equipment_mapping: bool


class CurrentUser(BaseModel):
    id: int
    employee_id: str
    name: str
    role: str
    section: SectionBrief | None
    dashboard_access: bool
    permissions: Permissions
    capabilities: Capabilities = Capabilities()
