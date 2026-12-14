"""Service-to-service authentication for the read-only Operations Dashboard integration API
(app/api/integration.py) - BL-DCMS Integration Phase 3.

Deliberately NOT the human-facing JWT flow in app/security/dependencies.py: Operations Dashboard
is another backend service, not a logged-in person, and forcing it through OTP/password login
just to poll a summary endpoint would be both meaningless (there is no "Operations Dashboard
technician") and a real security smell (a long-lived service credential masquerading as a human
session, subject to the same 401-on-expiry/logout semantics that make no sense for a service).

A shared secret, configured via the BLDCMS_INTERNAL_API_KEY environment variable, presented on
each request via the X-Internal-API-Key header, checked with a timing-safe comparison. No default
value - if the environment variable is unset or empty, every request is rejected (fail closed),
never silently open.
"""
import hmac
import os

from fastapi import Header, HTTPException, status

from app.core.logging import get_logger

security_logger = get_logger("app.security")

INTERNAL_API_KEY_HEADER = "X-Internal-API-Key"


def _configured_key() -> str | None:
    # Read fresh on every call (not module-level) so a test can monkeypatch the environment
    # variable per-test without import-order tricks - mirrors how DATABASE_URL/JWT_SECRET_KEY
    # are read once at import time elsewhere in this codebase being the *wrong* fit for this
    # particular value: those are process-lifetime infrastructure config, this is a credential a
    # test suite legitimately needs to vary.
    key = os.getenv("BLDCMS_INTERNAL_API_KEY")
    return key if key else None


def require_internal_api_key(
    x_internal_api_key: str | None = Header(default=None, alias=INTERNAL_API_KEY_HEADER),
) -> None:
    configured = _configured_key()

    if configured is None:
        # Never logged/returned - just "not configured" server-side. A caller sees exactly the
        # same 401 as a wrong/missing key would produce, so a probing client can't distinguish
        # "this deployment has no key configured" from "you guessed wrong".
        security_logger.warning(
            "Internal API key rejected: BLDCMS_INTERNAL_API_KEY is not configured",
            extra={"action": "INTERNAL_AUTH_NOT_CONFIGURED", "success": False},
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")

    if not x_internal_api_key or not hmac.compare_digest(x_internal_api_key, configured):
        security_logger.warning(
            "Internal API key rejected: missing or invalid key",
            extra={"action": "INTERNAL_AUTH_REJECTED", "success": False},
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
