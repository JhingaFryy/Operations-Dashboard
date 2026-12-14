"""Centralized logging configuration.

Every module in this backend that wants to log should call `get_logger(name)` from here
instead of calling `logging.getLogger(...)` directly and wiring up its own handlers. This
module owns all handler/formatter/rotation setup in one place, and writes to `logs/` at the
project root (created automatically if missing).

`configure_logging()` is idempotent and safe to call more than once - it always clears and
re-adds its own handlers rather than accumulating duplicates. It must be called before any
other application module that logs is imported, and is called again from a FastAPI startup
event as a defensive second pass, because uvicorn's own `Config.__init__` (which runs before
`main:app` is even imported) installs its own console-only handlers on the `uvicorn`,
`uvicorn.access` and `uvicorn.error` loggers with `propagate=False` - this module intentionally
overrides that so those loggers also write to `uvicorn.log` and keep propagating to the root
logger's console handler.
"""

import logging
import logging.handlers
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp

from app.core import metrics
from app.core.request_context import start_request_context

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
# BLDCMS_LOG_DIR overrides where logs are written. Production leaves it unset and gets
# backend/logs as before; the test suite sets it (tests/conftest.py) so that running pytest in a
# checkout does not append test traffic into the live log files - importing the app is enough to
# configure logging, so without this a local test run silently wrote into production's
# application.log/api.log.
LOG_DIR = Path(os.getenv("BLDCMS_LOG_DIR") or (BACKEND_DIR / "logs"))

LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
# The pipe-format files' own timestamp: ISO-8601 in UTC, WITH the offset spelled out. Until now
# they used DATE_FORMAT rendered in the server process's local time (Asia/Kolkata here) and carried
# no offset at all, so a downloaded log could not be read without knowing which machine wrote it -
# and the System Health viewer had to guess. The structured JSON logs (auth/security/api/activity)
# have always been aware UTC ISO-8601; this brings the rest into line. Lines written before this
# change keep their old shape: the viewer still parses them and reads an offset-less log timestamp
# as server-local IST (Dashboard/src/utils/formatDate.ts). Historical files are never rewritten.
UTC_ISO_DATE_FORMAT = "%Y-%m-%dT%H:%M:%S"

IST = ZoneInfo("Asia/Kolkata")

# Production default is INFO. DEBUG=true (development) additionally emits DEBUG records - including
# SQLAlchemy's own DEBUG chatter - so it must never be the default for a deployment that has no .env.
DEBUG = os.getenv("DEBUG", "false").lower() in ("1", "true", "yes")

# SQLAlchemy emits every statement it runs at INFO on the "sqlalchemy.engine" logger whenever that
# logger is INFO-enabled - echo=True is only one way to get there, and setting the logger's level is
# another. Keeping it at INFO wrote every SELECT/INSERT/UPDATE into database.log AND (by
# propagation) application.log and the console: that is what grew the logs by ~6 GB in two days.
# WARNING keeps genuine engine problems (pool exhaustion, invalidated connections) and drops the
# routine SQL. SQL_ECHO_LEVEL=INFO (or DEBUG) re-enables statement logging for a development box.
SQLALCHEMY_LOG_LEVEL = getattr(logging, os.getenv("SQL_ECHO_LEVEL", "WARNING").upper(), logging.WARNING)

_configured = False


class _UtcIsoFormatter(logging.Formatter):
    """Renders the record's creation time as aware UTC ISO-8601 with milliseconds, regardless of
    the server's own timezone: "2026-09-23T03:51:41.934+00:00". record.created is a real UTC epoch
    value, so this needs no knowledge of where the process runs."""

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        # Since the IST standardisation: aware IST with "+05:30" (an explicit offset, so readers that
        # parse the offset - the Dashboard log viewer - are unaffected). Historical lines are never rewritten.
        created = datetime.fromtimestamp(record.created, tz=IST)
        if datefmt and datefmt != UTC_ISO_DATE_FORMAT:
            return created.strftime(datefmt)
        return created.isoformat(timespec="milliseconds")


def _formatter() -> logging.Formatter:
    return _UtcIsoFormatter(LOG_FORMAT, UTC_ISO_DATE_FORMAT)


class _ISTFormatter(logging.Formatter):
    """Module 33.1: every other log file's timestamp is aware UTC ISO-8601 (_UtcIsoFormatter, or
    the JSON logs' own formatter). Vite Connection Logs are read by a human comparing them against what they
    just saw happen in their own browser, so the timestamp needs to be IST directly in the line
    rather than requiring a mental UTC offset - this formatter overrides formatTime() to convert
    the record's creation time (always a real UTC epoch timestamp) into Asia/Kolkata."""

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        ist_dt = datetime.fromtimestamp(record.created, tz=IST)
        return ist_dt.strftime(datefmt or DATE_FORMAT)


def _vite_formatter() -> logging.Formatter:
    # "[2026-07-16 10:35:18 IST] INFO [Dashboard] Dashboard connected to Backend API" - one line
    # per event, Timestamp/Severity/Source/Message all in the single line the module asked for, in
    # a format simple enough for the Dashboard's log viewer to parse client-side for severity
    # badges/filtering without needing a structured (JSON) log line.
    return _ISTFormatter("[%(asctime)s IST] %(levelname)s %(message)s", DATE_FORMAT)


def _json_file_handler(filename: str, level: int = logging.INFO) -> logging.Handler:
    """Like _file_handler(), but JSON-formatted (app.core.json_logging.JsonLogFormatter) and with
    RequestContextFilter attached, so every entry automatically carries Request ID/user identity/
    IP/user-agent alongside whatever the call site's own message and `extra={}` fields say - used
    for the security-relevant logs (api.log, security.log, auth.log, otp.log, activity.log), not
    for infrastructure logs (database.log, uvicorn.log, vite_connection.log) that have their own
    established formats and consumers."""
    from app.core.json_logging import JsonLogFormatter, RequestContextFilter

    handler = logging.handlers.WatchedFileHandler(LOG_DIR / filename, mode="a", encoding="utf-8")
    handler.setLevel(level)
    handler.setFormatter(JsonLogFormatter())
    handler.addFilter(RequestContextFilter())
    return handler


def _file_handler(filename: str, level: int = logging.INFO, formatter: logging.Formatter | None = None) -> logging.Handler:
    # WatchedFileHandler, not FileHandler and not RotatingFileHandler.
    #
    # This backend runs under Gunicorn with several Uvicorn workers, so the same file is open in
    # several processes at once. RotatingFileHandler/TimedRotatingFileHandler rotate from inside
    # the process: with N workers each would rotate the same file independently, renaming a file
    # another worker still holds open, which loses lines and can leave several ".1" generations
    # fighting. Rotation is therefore owned by system logrotate (deploy/logrotate/bldcms-logs),
    # and WatchedFileHandler is the multi-process-safe counterpart: every worker notices that the
    # path now points at a new inode (logrotate's create) and reopens it on the next record, so no
    # worker keeps writing into the rotated-away file and `copytruncate` is not needed.
    handler = logging.handlers.WatchedFileHandler(
        LOG_DIR / filename,
        mode="a",
        encoding="utf-8",
    )
    handler.setLevel(level)
    handler.setFormatter(formatter or _formatter())
    return handler


def _reset_logger(name: str, level: int = logging.INFO, propagate: bool = True) -> logging.Logger:
    """Fetches a named logger, clears any handlers it already has (its own or ones another
    library - e.g. SQLAlchemy's echo=True or uvicorn's own Config - may have attached), and sets
    level/propagate. Handlers are added by the caller afterwards."""
    target_logger = logging.getLogger(name)
    for handler in list(target_logger.handlers):
        target_logger.removeHandler(handler)
    target_logger.setLevel(level)
    target_logger.propagate = propagate
    return target_logger


def configure_logging(enable_console: bool = True) -> None:
    """`enable_console=False` is for app.admin_cli.main specifically: that CLI shares this same
    logging setup (via the same SessionLocal/service-layer imports the API server uses), but it is
    a standalone, script-friendly command whose stdout must be exactly the queried result (see
    admin_cli.main._print) - not interleaved with every SQLAlchemy query (Engine(echo=True) logs
    through here) and every app.* log line the API server is meant to stream live to its own
    console. File logging (application.log, database.log, etc.) is unaffected either way - only
    whether the root logger ALSO gets a console StreamHandler."""
    global _configured

    LOG_DIR.mkdir(parents=True, exist_ok=True)

    root_level = logging.DEBUG if DEBUG else logging.INFO

    root_logger = _reset_logger("", level=root_level)
    if enable_console:
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(root_level)
        console_handler.setFormatter(_formatter())
        root_logger.addHandler(console_handler)
    root_logger.addHandler(_file_handler("application.log"))
    root_logger.addHandler(_file_handler("error.log", level=logging.ERROR))

    # Everything below propagates up to the root logger above, which is what keeps requirement 4
    # ("every logger must also continue printing to console") satisfied without attaching a
    # console handler to each one individually (that would print every line twice).
    #
    # auth/api/security/activity are all JSON-formatted with RequestContextFilter attached
    # (see _json_file_handler) - these are the security-relevant, audit-facing logs. Everything
    # else below keeps its pre-existing plain-text format, since it has its own established
    # consumers (database.log/uvicorn.log by convention, vite_connection.log by the Dashboard's
    # own log viewer) that this change does not need to and should not disturb.
    _reset_logger("app.auth").addHandler(_json_file_handler("auth.log"))
    _reset_logger("app.api").addHandler(_json_file_handler("api.log"))
    # New: security-relevant events that aren't naturally "auth" or "api" telemetry - invalid/
    # expired JWTs, permission-denied, invalid request payloads, certificate mismatches, signature
    # verification failures, repeated failed authentication. See app/security/dependencies.py,
    # app/security/jwt.py, main.py's RequestValidationError handler, and
    # app/services/digital_signature*/*.
    _reset_logger("app.security").addHandler(_json_file_handler("security.log"))
    # New: every log_activity() call (checksheet create/update/submit/approve/reject, digital
    # signature lifecycle, user/section/template management, ...) already writes a row to the
    # activity_logs DB table for the Dashboard's Activity Timeline - this additionally writes the
    # same event to a grep/tail-able JSON file, without any individual call site needing to change
    # (see activity_log_service.log_activity).
    _reset_logger("app.activity").addHandler(_json_file_handler("activity.log"))
    # New: the detailed certificate-comparison logging in digital_signature_v2_service.py
    # (declared-vs-embedded subject/issuer/serial/SHA-1/SHA-256/DER-length, for every sign
    # attempt, not just failures) - previously fell through to the plain-text root logger with no
    # request context attached; now JSON-formatted and context-aware like everything else here.
    _reset_logger("app.digital_signature_v2").addHandler(_json_file_handler("digital_signature.log"))

    # Module 33.1: Dashboard <-> Backend connectivity events (Vite dev-server lifecycle, HMR,
    # axios connect/disconnect/timeout/CORS) - written to their own file/formatter (see
    # _vite_formatter) rather than propagating through the shared LOG_FORMAT used above.
    _reset_logger("app.vite").addHandler(_file_handler("vite_connection.log", formatter=_vite_formatter()))

    # database.log is the SQLAlchemy engine's own log - NOT PostgreSQL's server log. At INFO the
    # engine writes every statement here; at WARNING (the production default, see
    # SQLALCHEMY_LOG_LEVEL) it writes only engine-level problems, which is what this file is for.
    # The handler's level matches, so a development box that opts back into SQL_ECHO_LEVEL=INFO
    # gets its statements in this file and nowhere else noisy.
    _reset_logger("sqlalchemy.engine", level=SQLALCHEMY_LOG_LEVEL).addHandler(
        _file_handler("database.log", level=SQLALCHEMY_LOG_LEVEL)
    )
    # The pool/dialect loggers are separate and just as chatty at INFO/DEBUG.
    for noisy in ("sqlalchemy.pool", "sqlalchemy.dialects", "sqlalchemy.orm"):
        _reset_logger(noisy, level=max(SQLALCHEMY_LOG_LEVEL, logging.WARNING))

    # uvicorn's own Config.__init__ already configured these three with propagate=False and a
    # console-only handler before main.py was even imported - reset+rebind so they also land in
    # uvicorn.log and keep bubbling up to the root console handler.
    for uvicorn_logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        _reset_logger(uvicorn_logger_name).addHandler(_file_handler("uvicorn.log"))

    _configured = True


def get_logger(name: str) -> logging.Logger:
    if not _configured:
        configure_logging()
    return logging.getLogger(name)


class ApiLoggingMiddleware(BaseHTTPMiddleware):
    """Logs every FastAPI request to api.log, one structured JSON entry each, with the full field
    set (Request ID, identity, IP, User-Agent, method, endpoint, status, duration, success/
    failure) - this is what satisfies "every API automatically includes this metadata without
    requiring individual endpoints to duplicate logging code": every other logger in the app also
    picks up Request ID/identity automatically via RequestContextFilter, but this middleware is
    the one place that owns the per-request summary line and the Request ID's lifecycle.

    Ordering: this middleware starts the request context (app.core.request_context) *before*
    routing/dependency-injection runs, so a Request ID exists for the whole request including
    dependencies like get_current_user(). Identity fields are unknown at that point (auth hasn't
    run yet) - get_current_user() fills them in via set_authenticated_user() once resolved, and
    since dicts/dataclasses are mutated in place in the same context, this middleware's own
    end-of-request log line (logged *after* call_next() returns, i.e. after auth has already run)
    picks up the by-then-resolved identity automatically.

    On an uncaught exception, logs the full stack trace (Username, Employee ID, Role, Client IP,
    Endpoint, Stack Trace, Request ID) before re-raising unchanged - this middleware never alters
    the response, only observes it."""

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)
        self._logger = get_logger("app.api")

    async def dispatch(self, request: Request, call_next):
        request_id = str(uuid.uuid4())
        client_ip = request.client.host if request.client else "unknown"
        user_agent = request.headers.get("user-agent", "-")
        start_request_context(request_id, client_ip, user_agent)
        request.state.request_id = request_id

        start = time.monotonic()

        try:
            response = await call_next(request)
        except Exception:
            duration_ms = (time.monotonic() - start) * 1000
            self._logger.exception(
                "%s %s failed after %.1fms",
                request.method,
                request.url.path,
                duration_ms,
                extra={
                    "action": "UNHANDLED_EXCEPTION",
                    "method": request.method,
                    "endpoint": request.url.path,
                    "status_code": 500,
                    "duration_ms": round(duration_ms, 1),
                    "success": False,
                },
            )
            metrics.record_request(request.method, request.url.path, 500, round(duration_ms, 1))
            # Module 42: never let a stack trace/exception detail reach the client - the log line
            # above already captured everything (request_id, identity, IP, endpoint, stack trace,
            # exception type/message via RequestContextFilter + logger.exception). The HTTP
            # response gets only a request_id (for support correlation) and a friendly message.
            return JSONResponse(
                status_code=500,
                content={
                    "request_id": request_id,
                    "message": "An unexpected error occurred. Please try again or contact support with this request ID.",
                },
                headers={"X-Request-ID": request_id},
            )

        duration_ms = (time.monotonic() - start) * 1000
        success = response.status_code < 400
        self._logger.info(
            "%s %s -> %d (%.1fms)",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
            extra={
                "action": "HTTP_REQUEST",
                "method": request.method,
                "endpoint": request.url.path,
                "status_code": response.status_code,
                "duration_ms": round(duration_ms, 1),
                "success": success,
            },
        )
        metrics.record_request(request.method, request.url.path, response.status_code, round(duration_ms, 1))
        response.headers["X-Request-ID"] = request_id
        return response
