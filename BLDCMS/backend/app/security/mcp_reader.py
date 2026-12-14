"""Restricted service-account access, enforced after database/session authentication.

New routes are denied by default. This is intentionally not a blanket GET permission:
some reads expose personnel/settings data and some existing GET handlers have side effects.
Login and own-session logout still write the normal authentication/audit records.
"""

from fastapi import HTTPException, Request

MCP_READER_ROLE = "MCP Reader"
MCP_READER_ROUTES = frozenset({
    ("GET", "/shed-visits/active"),
    ("GET", "/auth/me"),
    ("POST", "/auth/logout"),
})


def enforce_mcp_reader_access(user, request: Request | None) -> None:
    # Use the current database role, never a possibly stale role in the JWT.
    if user.role != MCP_READER_ROLE:
        return
    if not user.is_active:
        raise HTTPException(status_code=401, detail="User account is inactive")
    route = request.scope.get("route") if request is not None else None
    route_path = getattr(route, "path", None)
    if request is None or (request.method, route_path) not in MCP_READER_ROUTES:
        raise HTTPException(status_code=403, detail="MCP Reader cannot access this operation")
