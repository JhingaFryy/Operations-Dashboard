"""Handing a BL-DCMS-authenticated identity to the Operations Dashboard.

THE PROBLEM. A user logged into BL-DCMS clicking through to the Operations Dashboard should not
have to log in again. The two applications cannot simply share a token: they sign JWTs with
different secrets, carry different claims (BL's is bound to a device-backed session row, OD's is
stateless), and are served from different origins, so neither the token nor browser storage
crosses. Making one trust the other's signing key would merge two separately-scoped auth systems
and is not something to do for a convenience feature.

THE BRIDGE. What they genuinely share is this database and the `users` rows in it. BL mints an
opaque single-use code; the browser carries only that code to OD; OD redeems it by calling BL
back over the internal-API-key channel that already exists between them, and then issues its OWN
token under its OWN rules. OD's authorization stays authoritative - a user BL is happy with can
still be refused by OD, which is correct, because the two applications grant different things.

WHAT NEVER HAPPENS: no JWT in a URL, no password anywhere, no secret inside the code, and no
identity asserted by the browser. The code is 32 random bytes; everything it stands for is looked
up server-side.
"""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.operations_handoff import OperationsHandoffCode
from app.models.user import User
from app.core.logging import get_logger

logger = get_logger("app.operations_handoff")

#: Long enough for a browser redirect, short enough that a leaked code is worthless almost
#: immediately. The database independently refuses anything over five minutes.
HANDOFF_TTL_SECONDS = 60

#: 32 bytes of CSPRNG output, URL-safe. Opaque: it encodes nothing about the user.
_CODE_BYTES = 32


def _hash(code: str) -> str:
    """SHA-256 hex. The code is a high-entropy random value, not a password, so a plain digest
    is the right primitive - there is nothing to brute-force and no need to slow anything down."""
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def issue_handoff_code(
    db: Session,
    user: User,
    *,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> tuple[str, datetime]:
    """Mint a code for an ALREADY-AUTHENTICATED BL-DCMS user. Returns (code, expires_at).

    The caller must have established the identity - this function never authenticates anyone.
    """
    code = secrets.token_urlsafe(_CODE_BYTES)
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=HANDOFF_TTL_SECONDS)

    db.add(
        OperationsHandoffCode(
            code_hash=_hash(code),
            user_id=user.id,
            employee_id=user.employee_id,
            created_at=now,
            expires_at=expires_at,
            created_ip=client_ip,
            created_user_agent=(user_agent or None),
        )
    )
    db.commit()

    # Audit: who, when, from where. The code itself is never logged.
    logger.info(
        "Operations Dashboard handoff code issued for employee_id=%s ip=%s expires_at=%s",
        user.employee_id,
        client_ip,
        expires_at.isoformat(),
    )
    return code, expires_at


def redeem_handoff_code(db: Session, code: str) -> User | None:
    """Exchange a code for the user it was minted for. Returns None for anything not redeemable.

    SINGLE USE is enforced here, not by the caller: the row is claimed with a conditional UPDATE
    in one statement, so if two requests arrive together exactly one of them sees a row count of
    1 and the other gets nothing. Expiry is evaluated by the database in the same statement, so a
    slow application process cannot widen the window.

    Deliberately returns None - never a reason - for every failure: unknown, already used, and
    expired are indistinguishable to the caller, so a probe learns nothing from the difference.
    """
    now = datetime.now(timezone.utc)
    claimed = (
        db.query(OperationsHandoffCode)
        .filter(
            OperationsHandoffCode.code_hash == _hash(code),
            OperationsHandoffCode.redeemed_at.is_(None),
            OperationsHandoffCode.expires_at > now,
        )
        .with_for_update(skip_locked=True)
        .first()
    )
    if claimed is None:
        logger.warning("Operations Dashboard handoff redemption refused (unknown, used or expired)")
        return None

    claimed.redeemed_at = now
    user = db.query(User).filter(User.id == claimed.user_id).first()
    db.commit()

    if user is None or not user.is_active:
        # The account was deactivated between minting and redeeming. The code is spent either
        # way - it is not handed back for another attempt.
        logger.warning(
            "Operations Dashboard handoff refused: employee_id=%s is missing or inactive",
            claimed.employee_id,
        )
        return None

    logger.info(
        "Operations Dashboard handoff redeemed for employee_id=%s", claimed.employee_id
    )
    return user


def purge_expired(db: Session, older_than_days: int = 30) -> int:
    """Housekeeping for the audit trail. Redeemed and expired rows are evidence of an
    authentication event, so they are kept for a while rather than deleted on use."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=older_than_days)
    removed = (
        db.query(OperationsHandoffCode)
        .filter(OperationsHandoffCode.created_at < cutoff)
        .delete(synchronize_session=False)
    )
    db.commit()
    return removed
