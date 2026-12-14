"""Module 42: lightweight in-memory rate limiting.

Hand-rolled rather than a third-party library - there is no requirements.txt/pyproject.toml
anywhere in this backend to track a new dependency against.

STATE IS PER WORKER PROCESS. Production runs gunicorn with several Uvicorn workers
(gunicorn.conf.py: one per CPU), and each keeps its own counters - so a limit of N per window is N
per worker, and an account can be served up to N x workers before every worker refuses. Limits
below are sized for that: they are abuse brakes, not exact quotas. Exact cross-worker limits would
need a shared store (Redis, the database), which this module deliberately does not add.

Every violation is logged via the same `app.security` logger the rest of the security-event
system already uses (see app/security/dependencies.py, app/security/jwt.py) - "repeated
violations generate security log entries" falls out naturally since each one is its own log line,
gr../tail-able in security.log exactly like PERMISSION_DENIED/UNAUTHORIZED_ACCESS.
"""
from __future__ import annotations

import math
import time
from collections import deque
from threading import Lock
from typing import Callable

from fastapi import HTTPException, Request, status

from app.core.logging import get_logger

security_logger = get_logger("app.security")

_PRUNE_EVERY_N_CHECKS = 200

# Every 429 this backend produces itself carries this header. It proves the request was refused
# BEFORE being acted on or forwarded anywhere - the only condition under which the Dashboard may
# repeat a request automatically (see Dashboard utils/rateLimitRetry.ts).
LOCAL_SCOPE_HEADER = "X-RateLimit-Scope"


class RateLimiter:
    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = {}
        self._lock = Lock()
        self._check_count = 0

    def check(self, key: str, max_requests: int, window_seconds: int, action: str) -> None:
        now = time.monotonic()
        # Namespaced by action, not just key - otherwise e.g. /auth/login and /auth/verify-otp
        # (both keyed by the same client IP) would share one bucket, so a few failed logins could
        # exhaust the budget for an unrelated OTP verification from the same IP/office network.
        bucket_key = f"{action}:{key}"

        with self._lock:
            bucket = self._buckets.setdefault(bucket_key, deque())
            cutoff = now - window_seconds
            while bucket and bucket[0] < cutoff:
                bucket.popleft()

            if len(bucket) >= max_requests:
                # Seconds until the oldest counted request has left the window (the prune above
                # keeps entries AT the cutoff, hence the +1) - waiting this long always succeeds.
                retry_after = max(1, math.floor(bucket[0] + window_seconds - now) + 1)
                security_logger.warning(
                    "Rate limit exceeded",
                    extra={
                        "action": action,
                        "success": False,
                        "rate_limit_key": key,
                        "max_requests": max_requests,
                        "window_seconds": window_seconds,
                        "retry_after_seconds": retry_after,
                    },
                )
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many requests. Please try again later.",
                    headers={"Retry-After": str(retry_after), LOCAL_SCOPE_HEADER: "local"},
                )

            bucket.append(now)

            self._check_count += 1
            if self._check_count % _PRUNE_EVERY_N_CHECKS == 0:
                self._prune_empty_buckets()

    def _prune_empty_buckets(self) -> None:
        empty_keys = [key for key, bucket in self._buckets.items() if not bucket]
        for key in empty_keys:
            del self._buckets[key]


class ConcurrencyLimiter:
    """In-flight cap per key (per worker process, like RateLimiter): bounds how many slow upstream
    calls one account can hold open at once, independently of the per-window count."""

    def __init__(self) -> None:
        self._in_flight: dict[str, int] = {}
        self._lock = Lock()

    def acquire(self, key: str, limit: int, action: str) -> None:
        with self._lock:
            current = self._in_flight.get(key, 0)
            if current >= limit:
                security_logger.warning(
                    "Concurrency limit exceeded",
                    extra={"action": action, "success": False, "rate_limit_key": key, "max_in_flight": limit},
                )
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many requests in progress. Please try again in a moment.",
                    headers={"Retry-After": "2", LOCAL_SCOPE_HEADER: "local"},
                )
            self._in_flight[key] = current + 1

    def release(self, key: str) -> None:
        with self._lock:
            remaining = self._in_flight.get(key, 1) - 1
            if remaining > 0:
                self._in_flight[key] = remaining
            else:
                self._in_flight.pop(key, None)


_limiter = RateLimiter()
_concurrency = ConcurrencyLimiter()


def check_rate_limit(key: str, max_requests: int, window_seconds: int, action: str) -> None:
    """Direct (non-Depends) entry point, for call sites that already have the key on hand - e.g.
    require_admin(), which wraps every admin-only endpoint in one place rather than needing
    Depends(rate_limit_by_employee(...)) added to each admin route individually."""
    _limiter.check(key, max_requests, window_seconds, action)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def rate_limit_by_ip(max_requests: int, window_seconds: int, action: str) -> Callable:
    """Dependency factory keyed by client IP - for pre-auth endpoints (login, OTP) where no
    authenticated identity exists yet."""
    def _dependency(request: Request) -> None:
        _limiter.check(_client_ip(request), max_requests, window_seconds, action)
    return _dependency


def rate_limit_by_employee(max_requests: int, window_seconds: int, action: str) -> Callable:
    """Dependency factory keyed by the authenticated caller's employee_id - for already-
    authenticated endpoints (digital signature APIs). Depends on get_current_user() itself so the
    caller's identity is resolved via the one existing auth code path, not re-derived here."""
    from fastapi import Depends

    from app.security.dependencies import get_current_user

    def _check(current_user=Depends(get_current_user)) -> None:
        _limiter.check(current_user.employee_id, max_requests, window_seconds, action)

    return _check


def shared_limit_by_employee(max_requests: int, window_seconds: int, max_in_flight: int, action: str,
                             lease_seconds: float = 30.0, renew_every: float = 10.0) -> Callable:
    """Dependency factory: per-employee request rate AND in-flight cap, enforced across ALL workers
    (app.core.shared_limits). Runs BEFORE the endpoint body, so a refusal here means the request
    was never acted on or forwarded - hence the `X-RateLimit-Scope: local` marker on its 429.

    While the request runs, its slot's lease is renewed every `renew_every` seconds. Afterwards the
    slot is released - unless the endpoint left `request.state.upstream_outcome == "unknown"` (it
    may have reached the provider and we never got an answer: timeout after sending, unexpected
    error). Then the slot stays counted in quarantine for one more lease, because the provider may
    still be working on it. A worker that dies mid-call stops renewing; its slot is quarantined
    until the lease it last renewed lapses.

    FAIL CLOSED: if the shared store cannot be used, the request is refused with 503 (temporarily
    unavailable). There is deliberately no per-worker fallback - that would multiply the limits by
    the number of workers without anyone noticing."""
    from fastapi import Depends
    from app.core import shared_limits
    from app.security.dependencies import get_current_user

    def _guard(request: Request, current_user=Depends(get_current_user)):
        key = current_user.employee_id
        try:
            token = shared_limits.admit(action, key, max_requests=max_requests, window_seconds=window_seconds,
                                        max_in_flight=max_in_flight, lease_seconds=lease_seconds)
        except shared_limits.Refused as refused:
            security_logger.warning(
                "Rate limit exceeded" if refused.reason == "rate" else "Concurrency limit exceeded",
                extra={"action": action, "success": False, "rate_limit_key": key, "scope": "shared",
                       "max_requests": max_requests, "window_seconds": window_seconds,
                       "max_in_flight": max_in_flight, "retry_after_seconds": refused.retry_after},
            )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=("Too many requests. Please try again later." if refused.reason == "rate"
                        else "Too many requests in progress. Please try again in a moment."),
                headers={"Retry-After": str(refused.retry_after), LOCAL_SCOPE_HEADER: "local"},
            )
        except shared_limits.SharedLimiterUnavailable as exc:
            security_logger.error(
                "Shared rate limiter unavailable - refusing request (fail closed)",
                extra={"action": action, "success": False, "rate_limit_key": key, "category": exc.category},
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Signing is temporarily unavailable. Please try again in a minute.",
                headers={"Retry-After": "60"},
            )
        request.state.upstream_outcome = "unknown"     # until the endpoint says otherwise
        try:
            with shared_limits.LeaseKeeper(token, lease_seconds, renew_every):
                yield
        finally:
            hold = lease_seconds if getattr(request.state, "upstream_outcome", "unknown") == "unknown" else 0.0
            if hold:
                security_logger.warning(
                    "Provider outcome unknown - slot held in quarantine",
                    extra={"action": action, "success": False, "rate_limit_key": key, "hold_seconds": hold},
                )
            if not shared_limits.release(token, hold):
                security_logger.error(
                    "Shared rate limiter release failed - queued for retry (slot stays held)",
                    extra={"action": action, "success": False, "rate_limit_key": key},
                )
    return _guard
