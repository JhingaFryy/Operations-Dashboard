from typing import Optional

from pydantic import BaseModel, Field


class DeviceMetadata(BaseModel):
    """Module 44: optional device attributes for the System Administration CLI's device
    registry (app/models/device_info.py). Every field is optional and additive - older Android
    builds that don't send them keep working exactly as before; the device_info row simply has
    fewer populated columns until the app is updated."""
    device_id: Optional[str] = None
    manufacturer: Optional[str] = None
    device_model: Optional[str] = None
    os_version: Optional[str] = None
    app_version: Optional[str] = None
    battery_level: Optional[int] = None
    network_type: Optional[str] = None
    storage_free_mb: Optional[int] = None
    storage_total_mb: Optional[int] = None
    disclosure_acknowledged: Optional[bool] = None


class LoginRequest(DeviceMetadata):
    employee_id: str
    password: str
    device_type: Optional[str] = "ANDROID"
    device_name: Optional[str] = None
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None


class ChangePasswordRequest(BaseModel):
    # No employee_id/user_id here by design - the account whose password changes is always the
    # caller identified by their own access token (see app.security.dependencies.
    # get_current_user_and_session), never a client-supplied identifier.
    current_password: str
    # Matches the Dashboard login form's own existing policy (Dashboard/src/pages/LoginPage.tsx:
    # z.string().min(6, ...)) - reused here rather than inventing a new/different policy.
    new_password: str = Field(min_length=6)
    confirm_new_password: str
