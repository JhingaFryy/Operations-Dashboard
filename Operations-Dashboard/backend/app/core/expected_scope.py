"""PPIO Phase 2D - optimistic scope token for protected maintenance writes.

A web client that rendered a visit's maintenance scope sends the scope version it rendered
(X-Expected-Scope-Version = the visit's active work-package version). Every visit-level write already
takes the visit's shared scope lock first (visit_scope_lock.guard_visit_write); under that lock the
expected version - when sent - must still be the active one, otherwise the write is refused with 409
SCOPE_CHANGED and nothing is saved. Absent header (APK 1.10, older pages, internal calls): no extra check;
every scope guard of Phase 2B/2C still applies.
"""
from contextvars import ContextVar

HEADER = b"x-expected-scope-version"
_expected: ContextVar[int | None] = ContextVar("expected_scope_version", default=None)


def expected_scope_version() -> int | None:
    return _expected.get()


class ExpectedScopeMiddleware:
    """Pure ASGI (same context as the endpoint, threadpool included)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        value = None
        if scope.get("type") == "http":
            for k, v in scope.get("headers") or []:
                if k.lower() == HEADER:
                    try:
                        value = int(v.decode().strip())
                    except ValueError:
                        value = -1          # malformed: can never match - fails closed
                    break
        token = _expected.set(value)
        try:
            await self.app(scope, receive, send)
        finally:
            _expected.reset(token)
