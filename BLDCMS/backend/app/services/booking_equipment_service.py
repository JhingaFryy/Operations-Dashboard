"""Which Loco Master equipment family a booking may draw from, for one locomotive.

THE RULE. A booking's target must belong to the equipment family of the locomotive's technology:

    BL-DCMS locomotives.technology     Loco Master equipment_families.code
    -------------------------------    -----------------------------------
    3_PHASE                            3PHASE          (id 1, "3-Phase Locomotives")
    CONVENTIONAL                       CONVENTIONAL    (id 2, "Conventional Locomotives")

Both family codes are production values read from Loco Master, not invented here, and nothing in this
codebase renames or copies them - Loco Master stays the authority for equipment identity.

THE TECHNOLOGY IS NEVER TAKEN FROM THE CLIENT. It is read here from BL-DCMS's own `locomotives` row
for the locomotive the checksheet/booking belongs to. A client may be TOLD the technology for display;
it can never assert it. The family therefore cannot be widened by an outdated or malicious app, and
the same derivation backs both the browse endpoints and (via Operations Dashboard) the creation gate.
"""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.locomotive import Locomotive

TECHNOLOGY_TO_FAMILY_CODE = {
    "3_PHASE": "3PHASE",
    "CONVENTIONAL": "CONVENTIONAL",
}

UNKNOWN_TECHNOLOGY = "EQUIPMENT_FAMILY_UNRESOLVED"


def _error(status_code: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message, **extra})


def family_code_for_technology(technology: str | None) -> str | None:
    if technology is None:
        return None
    return TECHNOLOGY_TO_FAMILY_CODE.get(technology.strip().upper())


def family_code_for_locomotive(db: Session, locomotive_id: int) -> str:
    """The one allowed family for this locomotive, derived server-side. Raises rather than guessing:
    a locomotive whose technology has no mapped family must never silently fall back to one family."""
    row = (
        db.query(Locomotive.loco_number, Locomotive.technology)
        .filter(Locomotive.id == locomotive_id)
        .first()
    )
    if row is None:
        raise _error(
            status.HTTP_404_NOT_FOUND,
            "LOCOMOTIVE_NOT_FOUND",
            "That locomotive could not be found, so its equipment list cannot be shown.",
        )
    family = family_code_for_technology(row.technology)
    if family is None:
        raise _error(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            UNKNOWN_TECHNOLOGY,
            "This locomotive's technology has no equipment family configured, so equipment cannot "
            "be listed. Please report this to your supervisor.",
            technology=row.technology,
        )
    return family
