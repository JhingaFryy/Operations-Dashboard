"""Locomotive identity for Operations Dashboard, read from BL-DCMS's `rdcms.locomotives` master.

2026-11-19 business decision: `rdcms.locomotives` is the AUTHORITATIVE locomotive source for OD's
search, Shed In validation and work-package identity. Loco Master/eLocos is no longer consulted for
locomotives (it lists only BLEE-owned locomotives registered in eLocos, so a foreign-shed or newly
registered locomotive that BL-DCMS knows about could never be shed in). Loco Master remains the
source of equipment definitions, hierarchy and section mappings - nothing here touches those.

Identity is the locomotive NUMBER (unique in rdcms), exactly as before: visits, bookings and work
packages store `loco_number`; no Loco Master or rdcms numeric id is stored or translated.
`loco_type` in every response is BL-DCMS's `loco_model` (e.g. 'WAG9HC', 'WAP-7') - BL-DCMS's own
resolver maps it (and Loco Master's spellings) to technology/equipment, so passing it on is safe.
"""

import logging as _logging
import uuid as _uuid

from fastapi import HTTPException, status
from sqlalchemy import case, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.clients.bldcms import (
    BLDCMSAuthError,
    BLDCMSClient,
    BLDCMSRejectedError,
    BLDCMSUnavailableError,
)
from app.db.models import Locomotive

_log = _logging.getLogger(__name__)

DEFAULT_SEARCH_LIMIT = 20
MAX_SEARCH_LIMIT = 50


class LocomotiveMasterUnavailableError(Exception):
    """The rdcms locomotive master could not be read (database error) - an outage, never 'no match'."""


def unavailable_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={
            "code": "LOCOMOTIVE_MASTER_UNAVAILABLE",
            "message": "The locomotive master (BL-DCMS) could not be read. Try again; if it persists, contact the administrator.",
        },
    )


def to_out(row: Locomotive) -> dict:
    return {"loco_number": row.loco_number, "loco_type": row.loco_model, "technology": row.technology}


def _escape_like(value: str) -> str:
    """Literal LIKE matching: '_' and '%' in the query are characters, not wildcards."""
    return value.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")


def find_active_locomotive(db: Session, loco_number: str) -> Locomotive | None:
    """The ACTIVE rdcms row whose number is exactly `loco_number`, else None. Exact match only - the
    number a visit stores must be the master's own spelling. Raises LocomotiveMasterUnavailableError
    on a database failure so callers can never mistake an outage for an unknown locomotive."""
    try:
        return db.execute(
            select(Locomotive).where(Locomotive.loco_number == loco_number, Locomotive.is_active.is_(True))
        ).scalar_one_or_none()
    except SQLAlchemyError as exc:
        db.rollback()
        raise LocomotiveMasterUnavailableError(str(exc.__class__.__name__)) from exc


def search_locomotives(db: Session, query: str, limit: int | None = None) -> list[dict]:
    """Active locomotives whose number contains `query` (case-insensitive, literal). An exact match
    sorts first, then numbers starting with the query, then the rest - each group by number - so a
    full number is never pushed out of the result window by longer partial matches."""
    q = query.strip()
    if not q:
        return []
    capped = max(1, min(limit or DEFAULT_SEARCH_LIMIT, MAX_SEARCH_LIMIT))
    rank = case(
        (Locomotive.loco_number == q, 0),
        (Locomotive.loco_number.ilike(f"{_escape_like(q)}%", escape="\\"), 1),
        else_=2,
    )
    stmt = (
        select(Locomotive)
        .where(Locomotive.is_active.is_(True))
        .where(Locomotive.loco_number.ilike(f"%{_escape_like(q)}%", escape="\\"))
        .order_by(rank, Locomotive.loco_number)
        .limit(capped)
    )
    try:
        rows = db.execute(stmt).scalars().all()
    except SQLAlchemyError:
        db.rollback()
        raise unavailable_error()
    return [to_out(row) for row in rows]


def get_locomotive(db: Session, loco_number: str) -> dict:
    try:
        row = find_active_locomotive(db, loco_number)
    except LocomotiveMasterUnavailableError:
        raise unavailable_error()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Locomotive not found")
    return to_out(row)


# ------------------------------------------------------------- Add Locomotive (2026-11-19) ----
# Admin and SHIFT/PPIO Supervisors may add a locomotive from Shed In. BL-DCMS OWNS the master, so
# the write, its validation (number, canonical model/technology, uniqueness) and its audit happen in
# BL-DCMS (POST /integration/locomotives), which also re-verifies the actor from its own users and
# sections. This app never inserts into `locomotives` itself; the new row is then found by the same
# rdcms search as every other locomotive.

def _bldcms_unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={"code": "LOCOMOTIVE_MASTER_UNAVAILABLE",
                "message": "BL-DCMS could not be reached to add the locomotive. Try again shortly."},
    )


def creatable_models(bldcms: BLDCMSClient | None) -> list[dict]:
    if bldcms is None:
        raise _bldcms_unavailable()
    try:
        return bldcms.get_creatable_locomotive_models()
    except (BLDCMSUnavailableError, BLDCMSAuthError):
        raise _bldcms_unavailable()


def add_locomotive(db: Session, bldcms: BLDCMSClient | None, actor, *, loco_number: str, loco_model: str,
                   technology: str | None) -> dict:
    if bldcms is None:
        raise _bldcms_unavailable()
    request_id = f"od-{_uuid.uuid4()}"
    try:
        created = bldcms.create_locomotive(loco_number=loco_number, loco_model=loco_model, technology=technology,
                                           actor_employee_id=actor.employee_id, source_request_id=request_id)
    except BLDCMSRejectedError as exc:
        code = {403: "LOCOMOTIVE_MANAGEMENT_FORBIDDEN", 409: "LOCOMOTIVE_CONFLICT"}.get(exc.status_code, "LOCOMOTIVE_INVALID")
        http_status = {403: 403, 409: 409}.get(exc.status_code, 422)
        if exc.detail == "Locomotive already exists":
            code, http_status = "LOCOMOTIVE_ALREADY_EXISTS", 409
        raise HTTPException(status_code=http_status, detail={"code": code, "message": exc.detail})
    except (BLDCMSUnavailableError, BLDCMSAuthError):
        raise _bldcms_unavailable()
    _log.info("Locomotive %s added via BL-DCMS by %s (request %s)", created.get("loco_number"), actor.employee_id, request_id)
    # Read it back through the same rdcms path Shed In uses, so the answer is exactly what Shed In sees.
    db.expire_all()
    return get_locomotive(db, created["loco_number"])
