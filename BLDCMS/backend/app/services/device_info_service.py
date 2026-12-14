"""
Module 44: device registry backing the System Administration CLI's "devices" commands.

Written to by the Android login/OTP-verify flow (upsert_from_login, called after every
successful authentication that carries device metadata) and the disclosure-acknowledgment
endpoint. Read by the CLI only - no Dashboard or Android code path reads this module.
"""
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.orm import Session

from app.core.ist_time import to_utc
from app.models.device_info import DeviceInfo

# Module 44: the only commands a CLI operator may queue for a device to pick up on its next
# contact with the backend - kept as a closed set here (not a free-text field) so a typo can
# never silently become a no-op "pending command" nobody notices.
VALID_PENDING_COMMANDS = {"CLEAR_APP_DATA"}


def upsert_from_login(
    db: Session,
    *,
    user_id: Optional[int],
    device_id: Optional[str],
    manufacturer: Optional[str] = None,
    device_model: Optional[str] = None,
    os_version: Optional[str] = None,
    app_version: Optional[str] = None,
    battery_level: Optional[int] = None,
    network_type: Optional[str] = None,
    storage_free_mb: Optional[int] = None,
    storage_total_mb: Optional[int] = None,
    disclosure_acknowledged: Optional[bool] = None,
) -> Optional[DeviceInfo]:
    """Best-effort, never raises - a device-metadata write must never block a login. Returns
    None (and logs nothing) if device_id wasn't supplied, since without it there's nothing to key
    the row on (this is normal for Dashboard/web logins, which don't carry device metadata at
    all, and for Android builds older than Module 44)."""
    if not device_id:
        return None

    try:
        device = db.query(DeviceInfo).filter(DeviceInfo.device_id == device_id).first()
        if device is None:
            device = DeviceInfo(device_id=device_id)
            db.add(device)

        device.user_id = user_id
        now = datetime.now(timezone.utc)

        # Read the device's *previous* contact time before this login overwrites it - it is the
        # only thing that tells us whether the device has already had a post-issue contact (and
        # therefore an /auth/me delivery opportunity) for any queued command. Captured here, but
        # deliberately acted on separately, at the end of this function: refreshing device metadata
        # and deciding whether a queued command has been delivered are two independent concerns.
        previous_seen_at = device.last_seen_at
        device.last_seen_at = now

        # Only overwrite a field if this call actually supplied it - an older Android build (or a
        # login carrying only device_id) must never blank out richer data a newer build already
        # reported for the same device.
        for field, value in (
            ("manufacturer", manufacturer), ("device_model", device_model),
            ("os_version", os_version), ("app_version", app_version),
            ("battery_level", battery_level), ("network_type", network_type),
            ("storage_free_mb", storage_free_mb), ("storage_total_mb", storage_total_mb),
        ):
            if value is not None:
                setattr(device, field, value)

        if disclosure_acknowledged:
            device.disclosure_acknowledged_at = now

        _clear_pending_command_if_already_delivered(device, previous_seen_at)

        db.commit()
        db.refresh(device)
        return device
    except Exception:
        db.rollback()
        return None


def _clear_pending_command_if_already_delivered(
    device: DeviceInfo, previous_seen_at: Optional[datetime]
) -> None:
    """Clear a queued command only once the device has demonstrably already had a chance to
    receive it.

    The intended contract (see the DeviceInfo.pending_command docstring and GET /auth/me) has
    always been: a command is delivered by /auth/me on the session the device opens *after* the
    command was issued, and is cleared at the device's *next* login, without a separate ack
    round-trip. The previous implementation (`_clear_pending_command_if_stale`) compared the
    command's issue time against the time of the login *currently in progress*, which is trivially
    later for every login after the command was queued - including the very first one. That meant
    the login that was supposed to deliver the command wiped it during authentication, before
    /auth/me was ever called: a command queued while the device was offline could never be
    delivered at all.

    The correct comparison is against the device's *previous* contact time. If the device had
    already made an authenticated contact after the command was issued, that earlier session's
    /auth/me had the command available and the command is now spent. If it had not (a command
    queued since the last contact, i.e. genuinely pending), this login must leave it completely
    alone so the /auth/me that follows it can deliver it.

    Only the pending-command fields are touched; device metadata refresh is unaffected either way.
    """
    if not device.pending_command or not device.pending_command_issued_at:
        return
    if previous_seen_at is None:
        # No recorded prior contact - the command cannot possibly have been delivered yet.
        return

    issued_at = to_utc(device.pending_command_issued_at)
    previous_seen_at = to_utc(previous_seen_at)

    if previous_seen_at > issued_at:
        device.pending_command = None
        device.pending_command_issued_at = None


def acknowledge_disclosure(db: Session, device_id: str) -> Optional[DeviceInfo]:
    device = db.query(DeviceInfo).filter(DeviceInfo.device_id == device_id).first()
    if device is None:
        return None
    device.disclosure_acknowledged_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(device)
    return device


def get_pending_command(db: Session, device_id: Optional[str]) -> Optional[str]:
    if not device_id:
        return None
    device = db.query(DeviceInfo).filter(DeviceInfo.device_id == device_id).first()
    return device.pending_command if device else None


def list_devices(db: Session) -> list[DeviceInfo]:
    return db.query(DeviceInfo).order_by(DeviceInfo.last_seen_at.desc()).all()


def get_device(db: Session, device_id: str) -> Optional[DeviceInfo]:
    return db.query(DeviceInfo).filter(DeviceInfo.device_id == device_id).first()


def set_pending_command(db: Session, device_id: str, command: str) -> DeviceInfo:
    if command not in VALID_PENDING_COMMANDS:
        raise ValueError(f"Unknown command '{command}'. Valid commands: {sorted(VALID_PENDING_COMMANDS)}")
    device = get_device(db, device_id)
    if device is None:
        raise LookupError(f"No device registered with device_id '{device_id}'")
    device.pending_command = command
    device.pending_command_issued_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(device)
    return device
