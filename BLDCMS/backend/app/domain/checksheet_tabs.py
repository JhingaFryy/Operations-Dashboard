"""Read surfaces only; mutation authorization remains in the workflow services."""
from fastapi import HTTPException
from app.domain import section_capability as capability


def allowed_tabs(user):
    if user.role == 'Admin' or planning_reader(user):
        return ('minor', 'major', 'tbta', 'all')
    if user.role != 'Supervisor' or user.section_id is None:
        return ()
    section = user.section
    if any(capability.normalize_code(getattr(section, key, None)) == 'SHIFT' for key in ('code', 'name')):
        return ('tbta',)
    return ('minor', 'major')


def require_tab(user, tab):
    if tab not in allowed_tabs(user):
        raise HTTPException(status_code=403, detail='Your section cannot access this checksheet tab.')


def planning_reader(user):
    """A planning-section account reading organization-wide: a PPIO Supervisor (as before, code or
    name) or - 2026-11-26, D1 - any active PPIO member, Technicians included (authoritative code).
    READ ONLY: every caller uses this to widen what is SHOWN, never what may be changed."""
    if user is None:
        return False
    if user.role == 'Supervisor' and capability.is_planning_user(user):
        return True
    return capability.is_ppio_member(user)
