"""What a section is FOR. The one place that question is answered in BL-DCMS.

Sections in this shed are not all the same kind of thing. Most are MAINTENANCE sections: they own
equipment, hold checksheet templates, receive routed bookings and perform work. PPIO is a
PLANNING section: planning staff belong to it so they can be authorised and scoped as a section,
and so bookings can be routed BY them - but it performs no work itself.

WHY A CODE ALLOW-LIST RATHER THAN A SCHEMA COLUMN. The precedent is already here:
app/domain/minor_inspection_sections.REQUIRED_MINOR_SECTIONS states, in code, exactly which
sections a technology's Minor Inspection must cover, and its docstring explains why that belongs
in a reviewed deploy rather than in a screen. The same reasoning applies with more force to this
module, because what it decides is an AUTHORIZATION boundary: if "is this a planning section?"
were a column, it could be flipped from an admin page, and flipping it would silently grant or
revoke the ability to approve checksheets and sign documents. A row in `sections` grants nothing;
capability is granted here, by a reviewed change.

WHY THE DEFAULT IS "MAINTENANCE", NOT "DENY". An unlisted section is treated as a maintenance
section. That is deliberate, and it is the safe direction for THIS rule: fifteen maintenance
sections exist in production today and none of them is named here, so defaulting to deny would
revoke every existing Supervisor's ability to work the moment this module shipped. The thing being
restricted is a small, explicit, named set; everything else keeps the behaviour it already has.

Note carefully that "not a Minor Inspection section" is NOT the same as "not a maintenance
section", and this module must never be derived from REQUIRED_MINOR_SECTIONS. SHIFT is absent from
that list - it owns the Test Before and Test After performas and is very much a working section.
PRE-MONSOON, MILL-WRIGHT, MACHINE SHOP and CMS Lab are likewise out of Minor Inspection scope
while still being maintenance sections. Only PPIO is planning.

IDENTITY IS THE CODE. `sections.code` is the canonical cross-system identity - Operations
Dashboard keys its own authorization on it, and so does equipment-section mapping and booking
routing. The section NAME is accepted as a fallback for the same reason Operations Dashboard's
authz module accepts it (app/core/authz.can_manage_loco_movement matches code OR name): the two
columns are equal for every live section, and matching both means a half-finished rename cannot
quietly move a section across the boundary.
"""

from __future__ import annotations

from typing import Any

# The planning sections. One entry today, and adding another is a reviewed, deployed change.
PLANNING_SECTION_CODES: frozenset[str] = frozenset({"PPIO"})

PPIO_CODE = "PPIO"


def normalize_code(value: str | None) -> str:
    """Trimmed and upper-cased, the same normalisation Operations Dashboard applies, so " ppio "
    and "PPIO" cannot land on different sides of the boundary."""
    return (value or "").strip().upper()


def is_planning_section(section: Any) -> bool:
    """Whether this section is a planning (non-maintenance) section.

    Accepts anything carrying `code` / `name` attributes, so a Section model, a snapshot row or a
    lightweight stand-in all work without this module importing the model layer.
    """
    if section is None:
        return False
    code = normalize_code(getattr(section, "code", None))
    name = normalize_code(getattr(section, "name", None))
    return code in PLANNING_SECTION_CODES or name in PLANNING_SECTION_CODES


def is_maintenance_section(section: Any) -> bool:
    """Whether this section performs maintenance work - the complement of the above.

    A None section is NOT a maintenance section: "no section" must never satisfy a check that
    gates maintenance work, or a user with section_id IS NULL would pass it.
    """
    if section is None:
        return False
    return not is_planning_section(section)


def is_planning_user(user: Any) -> bool:
    """Whether this account belongs to a planning section.

    Role is not consulted. PPIO users are Supervisors by design - no new global role was created -
    so the section is the only thing that distinguishes them, and an Admin (section_id IS NULL in
    production) is never a planning user.
    """
    if user is None:
        return False
    return is_planning_section(getattr(user, "section", None))


def can_perform_checksheet_work(user: Any) -> bool:
    """Whether this account may take part in the checksheet workflow at all.

    Governs the maintenance side of BL-DCMS as one decision: approving and rejecting checksheets,
    individual DSC signing, Minor Inspection review and section signing, and authoring equipment,
    templates, template fields, applicability and section-equipment mappings.

    It answers ONLY the section question. Role remains a separate, unchanged requirement - a
    Technician still cannot approve, and require_admin still governs what it always did. Callers
    combine the two; this never widens anything.
    """
    if user is None:
        return False
    if getattr(user, "role", None) == "MCP Reader":
        return False
    return not is_planning_user(user)


def planning_denied_message(action: str = "this action") -> str:
    """One wording for every refusal, so a planner is told why rather than just 'forbidden'."""
    return (
        f"PPIO is a planning section and does not perform checksheet work, so {action} is not "
        "available to this account. Booking section routing is performed from the Operations "
        "Dashboard Booking Pool."
    )


# ---------------------------------------------------------------- locomotive master (2026-11-19) --
#
# Who may CREATE and CORRECT locomotive master records (rdcms.locomotives). Business decision
# 2026-11-19: Admin, plus the Supervisors of the shed-movement (SHIFT) and planning (PPIO) sections,
# who meet a locomotive the master does not know yet at Shed In. Deactivating, reactivating and
# deleting stay Admin-only (can_administer_locomotives).
#
# AUTHORITATIVE CODE ONLY. Unlike is_planning_section above, the section NAME is deliberately not a
# fallback here: this grants a write capability, so only `sections.code` - the canonical identity -
# may confer it. Never derived from anything the client sends; callers pass the server-side User.
LOCOMOTIVE_MANAGER_SECTION_CODES: frozenset[str] = frozenset({"SHIFT", "PPIO"})


def can_manage_locomotives(user: Any) -> bool:
    """Create and edit locomotive master records: an ACTIVE Admin (any or no section), an ACTIVE
    Supervisor whose section code is SHIFT or PPIO, or (2026-11-26, D1) any active PPIO member -
    a PPIO Technician holds the same PPIO capabilities as a PPIO Supervisor. Every other account -
    other Supervisors, non-PPIO Technicians, MCP Reader, inactive users - is refused."""
    if user is None or not getattr(user, "is_active", False):
        return False
    role = getattr(user, "role", None)
    if role == "Admin":
        return True
    if is_ppio_member(user):
        return True
    if role != "Supervisor":
        return False
    section = getattr(user, "section", None)
    return normalize_code(getattr(section, "code", None)) in LOCOMOTIVE_MANAGER_SECTION_CODES


def can_administer_locomotives(user: Any) -> bool:
    """Deactivate, reactivate and delete locomotives: an ACTIVE Admin only."""
    return bool(user is not None and getattr(user, "is_active", False) and getattr(user, "role", None) == "Admin")


# ------------------------------------------------------- PPIO operational membership (2026-11-26) --
#
# PPIO centralized planning, Phase 1 (decision D1): every ACTIVE member of the PPIO section - its
# Supervisors AND its Technicians - holds the SAME PPIO operational capabilities, and both may use
# the web dashboards. The stored role is never changed and never consulted to tell the two apart:
# for a PPIO member the section IS the capability, exactly as Operations Dashboard decides it
# (app/core/authz.is_ppio_member there - the second copy, kept equal by a test on each side).
#
# AUTHORITATIVE CODE ONLY, like LOCOMOTIVE_MANAGER_SECTION_CODES: this grants org-wide reads and
# planning writes, so only `sections.code` may confer it - never the display name.
#
# What membership grants here, in BL-DCMS: organization-wide READ access to operational records
# (every section's checksheets, answers, sign-offs, signed documents, visit history, pending work),
# web Dashboard sign-in, the Operations Dashboard handoff, and locomotive add/edit. What it never
# grants: checksheet entry, approval, rejection, signing, Test Before skip, Test After recheck or
# revalidation, legacy closure, configuration or settings writes - is_planning_user() above still
# refuses every one of those for a PPIO account of any role, and that check is unchanged.
PPIO_MEMBER_ROLES: frozenset[str] = frozenset({"Supervisor", "Technician"})


def is_ppio_member(user: Any) -> bool:
    """An ACTIVE Supervisor or Technician whose section CODE is PPIO. Admin is not a member (it has
    its own, wider rules); MCP Reader, inactive accounts and every other section are not either."""
    if user is None or not getattr(user, "is_active", False):
        return False
    if getattr(user, "role", None) not in PPIO_MEMBER_ROLES:
        return False
    section = getattr(user, "section", None)
    return normalize_code(getattr(section, "code", None)) == PPIO_CODE


def can_read_operations_org_wide(user: Any) -> bool:
    """Organization-wide operational READ access: an active Admin, or a PPIO member. Reads only -
    every write path keeps its own, unchanged authorization."""
    if user is None or not getattr(user, "is_active", False):
        return False
    return getattr(user, "role", None) == "Admin" or is_ppio_member(user)


def can_use_web_dashboard(user: Any) -> bool:
    """May hold a BL-DCMS web Dashboard session. Unchanged for everyone except a PPIO Technician,
    who is now admitted (D1). Every other Technician is still refused - they use the Android app."""
    if user is None or not getattr(user, "is_active", False):
        return False
    if getattr(user, "role", None) == "Technician":
        return is_ppio_member(user)
    return True


def can_open_operations_dashboard(user: Any) -> bool:
    """Whether BL-DCMS mints an Operations Dashboard handoff code for this account. Operations
    Dashboard still applies its own rules when the code is redeemed; this only stops minting a code
    that can only be refused. Unchanged except that a PPIO Technician is now admitted."""
    if user is None:
        return False
    if getattr(user, "role", None) == "Technician":
        return is_ppio_member(user)
    return True
