"""BL-DCMS Integration Phase 5B.4B: outbound notification to Operations Dashboard after a
checksheet reaches APPROVED.

This is the OUTBOUND counterpart of app/security/internal_auth.py (which authenticates Operations
Dashboard's INBOUND read-only calls into this backend). Here, this backend is the caller: after an
integrated checksheet (one with a non-NULL shed_visit_id - see
app/models/checksheet_header.py:ChecksheetHeader) is digitally signed and reaches APPROVED, BL-DCMS
asks Dashboard to re-evaluate that shed visit's workflow stages.

Fire-and-forget by design. Dashboard remains the sole authority over stage completion - it
independently re-fetches this backend's own checksheet state and recomputes everything itself
(see Operations Dashboard's reconcile_visit_checksheet_stages); this call carries no completion
evidence, only a visit id, and its outcome (success, timeout, 401, 5xx, connection refused) must
never affect the checksheet that triggered it. The signature was already committed and valid
before this module is ever called - see digital_signature_v2_service.complete_signature, which
calls this strictly after its own db.commit(), never before and never inside that transaction.

No retry queue/background worker in this phase (see docs for the later hardening phase this may
warrant) - one immediate attempt, logged if it fails. The existing Operations Dashboard Admin
"Reconcile Workflow" button is the recovery path for a missed callback.
"""
import os

import httpx

from app.core.logging import get_logger

logger = get_logger("app.operations_dashboard")

INTERNAL_API_KEY_HEADER = "X-Internal-API-Key"
DEFAULT_TIMEOUT_SECONDS = 5.0


class OperationsDashboardRequestRejected(Exception):
    """Operations Dashboard understood the request and refused it with a 4xx business rule (e.g.
    TEST_AFTER_ALWAYS_REQUIRED, VISIT_CLOSED). Distinct from OperationsDashboardIntegrationError: the
    API layer relays this status and Dashboard's own structured detail to the user instead of
    reporting a transport failure (502)."""

    def __init__(self, status_code: int, detail):
        super().__init__(f"Operations Dashboard rejected the request (HTTP {status_code}).")
        self.status_code = status_code
        self.detail = detail


class OperationsDashboardIntegrationError(Exception):
    """Raised by fetch_active_shed_visits() (unlike reconcile_shed_visit() above, which never
    raises) for every failure mode - config missing, connection refused, timeout, non-2xx
    response, or a 2xx response whose body doesn't parse as the expected list shape. This
    function answers a synchronous human request (GET /shed-visits/active, see app/api/*), so a
    swallowed failure would silently misrepresent "Dashboard is unreachable" as "no locomotives
    are currently in the shed" - the one outcome that must never happen (see the endpoint's own
    docstring). The message is always a short, generic description safe to surface in an HTTP
    error response; the internal API key is never interpolated into it, mirroring
    reconcile_shed_visit()'s own log-safety guarantee."""


def _base_url() -> str | None:
    # Read fresh on every call, not module-level - mirrors internal_auth._configured_key()'s own
    # reasoning: lets a test vary the environment per-test without import-order tricks, and lets
    # an operator change/set this without restarting for it to be *read* (though the process still
    # needs a restart to pick up a *new* os.environ value set via systemd - see the deployment
    # section of the Phase 5B.4B report).
    url = os.getenv("OPERATIONS_DASHBOARD_BASE_URL")
    return url.rstrip("/") if url else None


def _api_key() -> str | None:
    # Deliberately a distinct environment variable from BLDCMS_INTERNAL_API_KEY (that one
    # authenticates Dashboard calling INTO this backend; this one authenticates this backend
    # calling INTO Dashboard) - see this module's own docstring and the Phase 5B.4B report.
    key = os.getenv("OPERATIONS_INTERNAL_API_KEY")
    return key if key else None


def _timeout_seconds() -> float:
    raw = os.getenv("OPERATIONS_DASHBOARD_TIMEOUT_SECONDS")
    if not raw:
        return DEFAULT_TIMEOUT_SECONDS
    try:
        return float(raw)
    except ValueError:
        return DEFAULT_TIMEOUT_SECONDS


def reconcile_shed_visit(shed_visit_id: int) -> bool:
    """Best-effort notification that shed_visit_id's checksheet stages should be re-evaluated.
    Never raises - every failure mode (config missing, connection refused, timeout, non-2xx
    response) is caught here, logged as a safe warning (never the API key, never signature/
    certificate material), and swallowed. Returns True only if Dashboard responded 2xx; the
    return value is informational for logging/tests, never something a caller should act on -
    Operations Dashboard's own reconciliation result is not interpreted here."""
    base_url = _base_url()
    api_key = _api_key()

    if not base_url or not api_key:
        logger.warning(
            "Skipped Operations Dashboard reconciliation callback for shed_visit_id=%s: "
            "OPERATIONS_DASHBOARD_BASE_URL/OPERATIONS_INTERNAL_API_KEY not configured.",
            shed_visit_id,
            extra={
                "action": "DASHBOARD_CALLBACK_SKIPPED",
                "shed_visit_id": shed_visit_id,
                "failure_category": "NOT_CONFIGURED",
                "success": False,
            },
        )
        return False

    url = f"{base_url}/api/internal/shed-visits/{shed_visit_id}/reconcile-checksheet-stages"

    try:
        response = httpx.post(url, headers={INTERNAL_API_KEY_HEADER: api_key}, timeout=_timeout_seconds())
    except httpx.HTTPError as exc:
        logger.warning(
            "Operations Dashboard reconciliation callback failed for shed_visit_id=%s: %s",
            shed_visit_id,
            type(exc).__name__,
            extra={
                "action": "DASHBOARD_CALLBACK_FAILED",
                "shed_visit_id": shed_visit_id,
                "failure_category": type(exc).__name__,
                "success": False,
            },
        )
        return False

    if response.status_code >= 400:
        logger.warning(
            "Operations Dashboard reconciliation callback rejected for shed_visit_id=%s: HTTP %s",
            shed_visit_id,
            response.status_code,
            extra={
                "action": "DASHBOARD_CALLBACK_REJECTED",
                "shed_visit_id": shed_visit_id,
                "failure_category": "HTTP_ERROR_STATUS",
                "http_status": response.status_code,
                "success": False,
            },
        )
        return False

    logger.info(
        "Operations Dashboard reconciliation callback delivered for shed_visit_id=%s (HTTP %s)",
        shed_visit_id,
        response.status_code,
        extra={
            "action": "DASHBOARD_CALLBACK_DELIVERED",
            "shed_visit_id": shed_visit_id,
            "http_status": response.status_code,
            "success": True,
        },
    )
    return True


def fetch_active_shed_visits(schedule_family: str | None = None) -> list[dict]:
    """Calls Operations Dashboard's internal GET /api/internal/shed-visits/active - BL-DCMS
    Integration Phase 5B.4C. Backs the human-facing GET /shed-visits/active endpoint (see
    app/api/shed_visit.py), which needs a trustworthy answer, not a best-effort one - so, unlike
    reconcile_shed_visit() above, this NEVER swallows a failure into a falsy/empty return value.
    Every failure mode (config missing, connection refused, timeout, non-2xx response, or an
    unparseable/malformed 2xx body) raises OperationsDashboardIntegrationError for the API layer
    to translate into a 502/503. schedule_family, when given, is forwarded as a query param -
    Dashboard's own endpoint already supports server-side filtering by it (see
    /opt/operations-dashboard/backend/app/api/internal.py's internal_list_active_shed_visits),
    so there is no need to over-fetch and filter locally.

    Returns the parsed JSON list of raw dicts (Dashboard's ActiveShedVisitOut shape) - mapping
    into this backend's own Pydantic response schema, and enriching with the local locomotive
    lookup, is the caller's job (app/services/shed_visit_service.py), not this HTTP client's."""
    base_url = _base_url()
    api_key = _api_key()

    if not base_url or not api_key:
        logger.warning(
            "Cannot fetch active shed visits: OPERATIONS_DASHBOARD_BASE_URL/"
            "OPERATIONS_INTERNAL_API_KEY not configured.",
            extra={
                "action": "DASHBOARD_ACTIVE_VISITS_SKIPPED",
                "failure_category": "NOT_CONFIGURED",
                "success": False,
            },
        )
        raise OperationsDashboardIntegrationError(
            "Operations Dashboard integration is not configured."
        )

    url = f"{base_url}/api/internal/shed-visits/active"
    params = {"schedule_family": schedule_family} if schedule_family else None

    try:
        response = httpx.get(
            url,
            headers={INTERNAL_API_KEY_HEADER: api_key},
            params=params,
            timeout=_timeout_seconds(),
        )
    except httpx.HTTPError as exc:
        logger.warning(
            "Operations Dashboard active shed visits fetch failed: %s",
            type(exc).__name__,
            extra={
                "action": "DASHBOARD_ACTIVE_VISITS_FAILED",
                "failure_category": type(exc).__name__,
                "success": False,
            },
        )
        raise OperationsDashboardIntegrationError(
            "Could not reach Operations Dashboard to fetch active shed visits."
        ) from exc

    if response.status_code >= 400:
        logger.warning(
            "Operations Dashboard active shed visits fetch rejected: HTTP %s",
            response.status_code,
            extra={
                "action": "DASHBOARD_ACTIVE_VISITS_REJECTED",
                "failure_category": "HTTP_ERROR_STATUS",
                "http_status": response.status_code,
                "success": False,
            },
        )
        raise OperationsDashboardIntegrationError(
            f"Operations Dashboard rejected the active shed visits request (HTTP {response.status_code})."
        )

    try:
        payload = response.json()
    except ValueError as exc:
        logger.warning(
            "Operations Dashboard active shed visits response was not valid JSON.",
            extra={
                "action": "DASHBOARD_ACTIVE_VISITS_MALFORMED",
                "failure_category": "INVALID_JSON",
                "success": False,
            },
        )
        raise OperationsDashboardIntegrationError(
            "Operations Dashboard returned a malformed active shed visits response."
        ) from exc

    if not isinstance(payload, list):
        logger.warning(
            "Operations Dashboard active shed visits response was not a list.",
            extra={
                "action": "DASHBOARD_ACTIVE_VISITS_MALFORMED",
                "failure_category": "UNEXPECTED_SHAPE",
                "success": False,
            },
        )
        raise OperationsDashboardIntegrationError(
            "Operations Dashboard returned an unexpected active shed visits response shape."
        )

    logger.info(
        "Operations Dashboard active shed visits fetch succeeded (%s visits).",
        len(payload),
        extra={
            "action": "DASHBOARD_ACTIVE_VISITS_DELIVERED",
            "visit_count": len(payload),
            "success": True,
        },
    )
    return payload


class OperationsDashboardRejectedError(OperationsDashboardIntegrationError):
    """Dashboard was reached successfully and DELIBERATELY refused the request (a 4xx), as opposed
    to being unreachable or broken. Carries Dashboard's own HTTP status and, when it sent one, its
    structured {"code", "message"} error detail, so the BL-DCMS API layer can relay a specific,
    actionable reason (NO_SECTION_MAPPING, IDEMPOTENCY_CONFLICT, VISIT_CLOSED, ...) instead of
    flattening every refusal into "upstream unavailable".

    The distinction matters to the Android client's retry behaviour: an unavailability is worth
    retrying later, a refusal generally is not."""

    def __init__(self, message: str, http_status: int, code: str | None = None, detail: dict | None = None):
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.detail = detail or {}


def _extract_error_detail(response) -> tuple[str | None, dict]:
    """Operations Dashboard raises its structured errors as
    HTTPException(detail={"code": ..., "message": ..., ...}), which FastAPI serialises as
    {"detail": {...}}. Some of its errors are still plain-string details. Both shapes are handled;
    anything else yields (None, {}) rather than raising - a malformed error body must not turn a
    clean 4xx into an unhandled exception here."""
    try:
        body = response.json()
    except ValueError:
        return None, {}
    if not isinstance(body, dict):
        return None, {}
    detail = body.get("detail")
    if isinstance(detail, dict):
        code = detail.get("code")
        return (code if isinstance(code, str) else None), detail
    if isinstance(detail, str):
        return None, {"message": detail}
    return None, {}


def _post_internal(path: str, json_body: dict, action: str) -> dict:
    """Shared POST helper for the internal Dashboard routes this backend calls on behalf of a
    synchronous human request. Attaches the internal API key SERVER-SIDE, exactly like
    fetch_active_shed_visits() above - the key is read from this process's own environment and is
    never accepted from, echoed to, or otherwise exposed to the calling client. It is never
    interpolated into a log line or an exception message either."""
    base_url = _base_url()
    api_key = _api_key()

    if not base_url or not api_key:
        logger.warning(
            "Cannot call Operations Dashboard %s: OPERATIONS_DASHBOARD_BASE_URL/"
            "OPERATIONS_INTERNAL_API_KEY not configured.",
            path,
            extra={"action": f"{action}_SKIPPED", "failure_category": "NOT_CONFIGURED", "success": False},
        )
        raise OperationsDashboardIntegrationError(
            "Operations Dashboard integration is not configured."
        )

    try:
        response = httpx.post(
            f"{base_url}{path}",
            headers={INTERNAL_API_KEY_HEADER: api_key},
            json=json_body,
            timeout=_timeout_seconds(),
        )
    except httpx.HTTPError as exc:
        logger.warning(
            "Operations Dashboard %s failed: %s",
            path,
            type(exc).__name__,
            extra={"action": f"{action}_FAILED", "failure_category": type(exc).__name__, "success": False},
        )
        raise OperationsDashboardIntegrationError(
            "Could not reach Operations Dashboard."
        ) from exc

    if 400 <= response.status_code < 500:
        code, detail = _extract_error_detail(response)
        logger.warning(
            "Operations Dashboard %s rejected: HTTP %s (%s)",
            path,
            response.status_code,
            code or "no code",
            extra={
                "action": f"{action}_REJECTED",
                "failure_category": "HTTP_ERROR_STATUS",
                "http_status": response.status_code,
                "dashboard_error_code": code,
                "success": False,
            },
        )
        raise OperationsDashboardRejectedError(
            "Operations Dashboard rejected the request.",
            http_status=response.status_code,
            code=code,
            detail=detail,
        )

    if response.status_code >= 500:
        logger.warning(
            "Operations Dashboard %s returned a server error: HTTP %s",
            path,
            response.status_code,
            extra={
                "action": f"{action}_FAILED",
                "failure_category": "HTTP_ERROR_STATUS",
                "http_status": response.status_code,
                "success": False,
            },
        )
        raise OperationsDashboardIntegrationError(
            "Operations Dashboard returned a server error."
        )

    try:
        payload = response.json()
    except ValueError as exc:
        raise OperationsDashboardIntegrationError(
            "Operations Dashboard returned a malformed response."
        ) from exc

    if not isinstance(payload, dict):
        raise OperationsDashboardIntegrationError(
            "Operations Dashboard returned an unexpected response shape."
        )

    logger.info(
        "Operations Dashboard %s succeeded (HTTP %s).",
        path,
        response.status_code,
        extra={"action": f"{action}_DELIVERED", "http_status": response.status_code, "success": True},
    )
    return payload


def create_booking(payload: dict) -> dict:
    """Calls Operations Dashboard's internal POST /api/internal/bookings.

    Dashboard, not this backend, decides which section(s) the booking routes to and whether it may
    be created at all - see that endpoint. This function only transports an already-validated
    request and surfaces the outcome; it never inspects, second-guesses or retries the routing
    decision, and it deliberately does not retry the call itself (the request carries a
    client_booking_id, so a retry is the CLIENT's decision to make and is safe when it makes it).

    Raises OperationsDashboardRejectedError for a 4xx (carrying Dashboard's own error code) and
    OperationsDashboardIntegrationError for every unavailability/malformed-response mode."""
    return _post_internal("/api/internal/bookings", payload, action="DASHBOARD_CREATE_BOOKING")


def fetch_booking_defect_types() -> list[dict]:
    """Calls Operations Dashboard's internal GET /api/internal/booking-defect-types.

    Backs the technician-facing GET /booking-defect-types proxy (app/api/booking.py). Same
    never-swallow-a-failure contract as fetch_active_shed_visits(): an empty list means "Dashboard
    answered, and has no active defect types", never "Dashboard could not be reached"."""
    base_url = _base_url()
    api_key = _api_key()

    if not base_url or not api_key:
        logger.warning(
            "Cannot fetch booking defect types: OPERATIONS_DASHBOARD_BASE_URL/"
            "OPERATIONS_INTERNAL_API_KEY not configured.",
            extra={
                "action": "DASHBOARD_DEFECT_TYPES_SKIPPED",
                "failure_category": "NOT_CONFIGURED",
                "success": False,
            },
        )
        raise OperationsDashboardIntegrationError(
            "Operations Dashboard integration is not configured."
        )

    try:
        response = httpx.get(
            f"{base_url}/api/internal/booking-defect-types",
            headers={INTERNAL_API_KEY_HEADER: api_key},
            timeout=_timeout_seconds(),
        )
    except httpx.HTTPError as exc:
        logger.warning(
            "Operations Dashboard booking defect types fetch failed: %s",
            type(exc).__name__,
            extra={
                "action": "DASHBOARD_DEFECT_TYPES_FAILED",
                "failure_category": type(exc).__name__,
                "success": False,
            },
        )
        raise OperationsDashboardIntegrationError(
            "Could not reach Operations Dashboard to fetch booking defect types."
        ) from exc

    if response.status_code >= 400:
        logger.warning(
            "Operations Dashboard booking defect types fetch rejected: HTTP %s",
            response.status_code,
            extra={
                "action": "DASHBOARD_DEFECT_TYPES_REJECTED",
                "failure_category": "HTTP_ERROR_STATUS",
                "http_status": response.status_code,
                "success": False,
            },
        )
        raise OperationsDashboardIntegrationError(
            f"Operations Dashboard rejected the booking defect types request "
            f"(HTTP {response.status_code})."
        )

    try:
        payload = response.json()
    except ValueError as exc:
        raise OperationsDashboardIntegrationError(
            "Operations Dashboard returned a malformed booking defect types response."
        ) from exc

    if not isinstance(payload, list):
        raise OperationsDashboardIntegrationError(
            "Operations Dashboard returned an unexpected booking defect types response shape."
        )

    logger.info(
        "Operations Dashboard booking defect types fetch succeeded (%s types).",
        len(payload),
        extra={
            "action": "DASHBOARD_DEFECT_TYPES_DELIVERED",
            "defect_type_count": len(payload),
            "success": True,
        },
    )
    return payload


def _dashboard_request(
    method: str, path: str, params: dict | None, action: str, json_body: dict | None = None,
    relay_not_found: bool = False,
) -> dict:
    """Shared transport for the Pending Checksheets panel's Operations Dashboard calls.

    Same never-swallow-a-failure contract as fetch_active_shed_visits(): every failure mode
    (unconfigured, unreachable, non-2xx, unparseable body) raises
    OperationsDashboardIntegrationError for the API layer to turn into a 502/503. An operational
    control panel must never render a transport failure as "nothing is pending".
    """
    base_url = _base_url()
    api_key = _api_key()

    if not base_url or not api_key:
        logger.warning(
            "Cannot reach Operations Dashboard: base URL / internal API key not configured.",
            extra={"action": f"{action}_SKIPPED", "failure_category": "NOT_CONFIGURED", "success": False},
        )
        raise OperationsDashboardIntegrationError(
            "Operations Dashboard integration is not configured."
        )

    try:
        response = httpx.request(
            method,
            f"{base_url}{path}",
            headers={INTERNAL_API_KEY_HEADER: api_key},
            params=params,
            json=json_body,
            timeout=_timeout_seconds(),
        )
    except httpx.HTTPError as exc:
        logger.warning(
            "Operations Dashboard request failed: %s", type(exc).__name__,
            extra={"action": f"{action}_FAILED", "failure_category": type(exc).__name__, "success": False},
        )
        raise OperationsDashboardIntegrationError(
            "Could not reach Operations Dashboard."
        ) from exc

    if relay_not_found and response.status_code == 404:
        # A route that looks a record up by id answers 404 for a record that does not exist. That
        # is a real answer to relay - unlike FastAPI's bare {"detail": "Not Found"} for a route
        # this Dashboard does not have, which stays an integration error below.
        try:
            detail = response.json().get("detail")
        except (ValueError, AttributeError):
            detail = None
        if detail and detail != "Not Found":
            raise OperationsDashboardRequestRejected(404, detail)

    if response.status_code == 403:
        try:
            refusal = response.json().get('detail')
        except (ValueError, AttributeError):
            refusal = None
        if isinstance(refusal, dict) and refusal.get('code') in {
            'ACTOR_NOT_PERMITTED', 'REQUIREMENT_OUTSIDE_SECTION', 'REQUIREMENT_SECTION_UNKNOWN',
            'REQUIREMENT_PLANNING_SECTION', 'AMC_SECTION_UNKNOWN', 'AMC_OUTSIDE_SECTION',
        }:
            raise OperationsDashboardRequestRejected(403, refusal)
    if 400 <= response.status_code < 500 and response.status_code not in (401, 403, 404):
        # A business-rule refusal (409/422): relay Dashboard's structured detail. 401/403 on the
        # internal route mean a key/configuration problem and 404 an unknown route on the service
        # boundary - those stay integration errors below.
        try:
            detail = response.json().get("detail")
        except (ValueError, AttributeError):
            detail = None
        logger.info(
            "Operations Dashboard refused the request: HTTP %s", response.status_code,
            extra={"action": f"{action}_REFUSED", "http_status": response.status_code, "success": False},
        )
        raise OperationsDashboardRequestRejected(response.status_code, detail)

    if response.status_code >= 400:
        logger.warning(
            "Operations Dashboard request rejected: HTTP %s", response.status_code,
            extra={
                "action": f"{action}_REJECTED",
                "failure_category": "HTTP_ERROR_STATUS",
                "http_status": response.status_code,
                "success": False,
            },
        )
        raise OperationsDashboardIntegrationError(
            f"Operations Dashboard rejected the request (HTTP {response.status_code})."
        )

    try:
        payload = response.json()
    except ValueError as exc:
        raise OperationsDashboardIntegrationError(
            "Operations Dashboard returned an unreadable response."
        ) from exc

    if not isinstance(payload, dict):
        raise OperationsDashboardIntegrationError(
            "Operations Dashboard returned an unexpected response shape."
        )
    return payload


def fetch_pending_checksheet_requirements(**filters) -> dict:
    """GET the whole Pending Checksheets panel in one call - every active visit and all of its
    requirement rows - so the Dashboard never fans out one request per locomotive."""
    params = {k: v for k, v in filters.items() if v is not None and v is not False}
    return _dashboard_request(
        "GET", "/api/internal/pending-checksheet-requirements", params, "DASHBOARD_PENDING_REQS"
    )


def set_requirement_required(requirement_id: int, is_required: bool, remark: str | None = None, *, actor_user_id: int) -> dict:
    """Mark Optional / Mark Required for one requirement on ONE shed visit."""
    return _dashboard_request(
        "PATCH",
        f"/api/internal/pending-checksheet-requirements/{requirement_id}/required",
        {"is_required": is_required},
        "DASHBOARD_REQ_REQUIRED",
        json_body={"remark": remark, "actor_user_id": actor_user_id},
    )


def set_requirement_under_amc(requirement_id: int, under_amc: bool, actor_user_id: int) -> dict:
    """Mark / clear "Under AMC" for one requirement on ONE shed visit.

    actor_user_id is sent and Operations Dashboard re-reads that user to decide: unlike Mark Optional
    and Deactivate - which are Admin-only, so any authorized caller is equivalent - AMC may be set by
    a Supervisor for THEIR OWN SECTION only. That decision belongs to the service that owns the row,
    so BL-DCMS's own authorization below is a first gate, never the only one.
    """
    return _dashboard_request(
        "PATCH",
        f"/api/internal/pending-checksheet-requirements/{requirement_id}/under-amc",
        None,
        "DASHBOARD_REQ_UNDER_AMC",
        json_body={"under_amc": under_amc, "actor_user_id": actor_user_id},
    )


def set_requirement_active(requirement_id: int, is_active: bool, *, actor_user_id: int) -> dict:
    """Deactivate / Re-enable one requirement on ONE shed visit."""
    return _dashboard_request(
        "PATCH",
        f"/api/internal/pending-checksheet-requirements/{requirement_id}/active",
        {"is_active": is_active},
        "DASHBOARD_REQ_ACTIVE",
        json_body={"actor_user_id": actor_user_id},
    )


def skip_test_before(shed_visit_id: int, actor_user_id: int, reason: str | None, request_id: str | None = None) -> dict:
    """Skip THIS visit's Test Before on behalf of an authenticated BL-DCMS Admin or SHIFT Supervisor.
    Dashboard re-checks that actor_user_id is such an active user and owns every workflow rule
    (visit in shed, already completed or skipped, completed Test Before work, the audit event).
    request_id is recorded in that audit event for correlation."""
    return _dashboard_request(
        "POST",
        f"/api/internal/shed-visits/{shed_visit_id}/stages/test-before/skip",
        None,
        "DASHBOARD_SKIP_TEST_BEFORE",
        json_body={"actor_user_id": actor_user_id, "reason": reason, "request_id": request_id},
    )


def generate_checksheet_work_package(shed_visit_id: int, actor_user_id: int) -> dict:
    """Retry this visit's checksheet work-package generation on behalf of an authenticated BL-DCMS
    Admin. Operations Dashboard re-checks that actor_user_id is an active Admin, picks the Minor or
    Major generator from the visit's own schedule_family, and owns every rule (idempotency - an
    already-generated visit is returned untouched - unknown visit, unreachable resolver). BL-DCMS
    never decides what the requirements are."""
    return _dashboard_request(
        "POST",
        f"/api/internal/shed-visits/{shed_visit_id}/checksheet-work-package/generate",
        None,
        "DASHBOARD_GENERATE_WORK_PACKAGE",
        json_body={"actor_user_id": actor_user_id},
    )


def fetch_shed_visit_history(params: dict) -> dict:
    """One server-side filtered page of Shed Visit History. `params` already carries the scope
    decided by BL-DCMS for its authenticated user (scope_section_id)."""
    clean = {k: v for k, v in params.items() if v is not None and v != ""}
    return _dashboard_request("GET", "/api/internal/shed-visit-history", clean, "DASHBOARD_VISIT_HISTORY")


def fetch_shed_visit_history_detail(shed_visit_id: int, scope_section_id: int | None, include_raw: bool) -> dict:
    """One visit's timings, section-grouped bookings and events (Operations Dashboard owns these).
    Checksheets are not included - BL-DCMS composes its own. An unknown visit is relayed as 404."""
    params: dict = {"include_raw": "true" if include_raw else "false"}
    if scope_section_id is not None:
        params["scope_section_id"] = scope_section_id
    return _dashboard_request(
        "GET", f"/api/internal/shed-visit-history/{shed_visit_id}", params,
        "DASHBOARD_VISIT_HISTORY_DETAIL", relay_not_found=True,
    )


def record_stage_started(shed_visit_id: int, workflow_stage_type: str, started_at, checksheet_id: int | None) -> bool:
    """Best-effort: tell Dashboard this visit's Test Before / Test After work started (its first
    checksheet was just created). Never raises - like reconcile_shed_visit(), a failure must never
    undo the already-committed checksheet. Dashboard keeps the FIRST recorded start, so a retry or a
    later creation can never move it. Returns True only on a 2xx."""
    try:
        _dashboard_request(
            "POST",
            f"/api/internal/shed-visits/{shed_visit_id}/stages/{workflow_stage_type}/started",
            None,
            "DASHBOARD_STAGE_STARTED",
            json_body={"started_at": started_at.isoformat(), "checksheet_id": checksheet_id},
        )
        return True
    except (OperationsDashboardIntegrationError, OperationsDashboardRequestRejected) as exc:
        logger.warning(
            "Could not record %s start for shed_visit_id=%s on Operations Dashboard: %s",
            workflow_stage_type, shed_visit_id, type(exc).__name__,
            extra={"action": "DASHBOARD_STAGE_STARTED_FAILED", "shed_visit_id": shed_visit_id, "success": False},
        )
        return False


def fetch_internal_list(path: str, params: dict | None, action: str) -> list[dict]:
    """GET an internal Operations Dashboard route that returns a JSON list (e.g. the Loco Master
    equipment hierarchy). Same never-swallow contract as fetch_booking_defect_types(): every failure
    raises OperationsDashboardIntegrationError; an empty list is a real answer."""
    base_url = _base_url()
    api_key = _api_key()
    if not base_url or not api_key:
        raise OperationsDashboardIntegrationError("Operations Dashboard integration is not configured.")
    try:
        response = httpx.get(
            f"{base_url}{path}",
            headers={INTERNAL_API_KEY_HEADER: api_key},
            params={k: v for k, v in (params or {}).items() if v is not None},
            timeout=_timeout_seconds(),
        )
    except httpx.HTTPError as exc:
        logger.warning(
            "Operations Dashboard request failed: %s", type(exc).__name__,
            extra={"action": f"{action}_FAILED", "failure_category": type(exc).__name__, "success": False},
        )
        raise OperationsDashboardIntegrationError("Could not reach Operations Dashboard.") from exc
    if response.status_code >= 400:
        logger.warning(
            "Operations Dashboard request rejected: HTTP %s", response.status_code,
            extra={"action": f"{action}_REJECTED", "http_status": response.status_code, "success": False},
        )
        if 400 <= response.status_code < 500 and response.status_code not in (401, 403, 404):
            # A refusal on a rule the caller can act on - e.g. Loco Master answering that a
            # parent_id does not belong to the requested family. The caller translates it into the
            # user's own words; reporting it as a transport failure (502) would hide a real answer.
            # 401/403/404 stay integration errors, exactly as in the mutating call above: on the
            # internal channel they mean a key or routing problem, not something the user did.
            try:
                detail = response.json().get("detail")
            except (ValueError, AttributeError):
                detail = None
            raise OperationsDashboardRequestRejected(response.status_code, detail)
        raise OperationsDashboardIntegrationError(
            f"Operations Dashboard rejected the request (HTTP {response.status_code})."
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise OperationsDashboardIntegrationError("Operations Dashboard returned an unreadable response.") from exc
    if not isinstance(payload, list):
        raise OperationsDashboardIntegrationError("Operations Dashboard returned an unexpected response shape.")
    return payload


def fetch_frozen_work_package(shed_visit_id: int) -> dict:
    """GET Operations Dashboard's frozen work package for one visit - the visit's authoritative
    checksheet scope once it exists (see app/services/frozen_work_package.py). Same never-swallow
    contract as fetch_active_shed_visits(): any failure raises OperationsDashboardIntegrationError,
    so a visit's scope is never silently widened to live configuration because Dashboard was
    unreachable."""
    return _dashboard_request(
        "GET", f"/api/internal/shed-visits/{shed_visit_id}/checksheet-work-package/frozen", None,
        "DASHBOARD_FROZEN_PACKAGE",
    )


def fetch_maintenance_state(shed_visit_id: int) -> dict:
    """Operations Dashboard's authoritative physical-maintenance state for this visit (migration 091,
    gate B3): {"complete", "digest", "inspection_stage_status", "unresolved_booking_ids", "reasons"}.
    Raises OperationsDashboardIntegrationError on any failure - callers fail closed."""
    return _dashboard_request(
        "GET", f"/api/internal/shed-visits/{shed_visit_id}/maintenance-state", None, "DASHBOARD_MAINTENANCE_STATE",
    )


def fetch_closed_visit_context(shed_visit_id: int) -> dict:
    """SHIFT workflow correction (2026-12-10): the active-list context (test_before_skipped,
    test_before_legacy_waived, ...) of ONE Shed-Out (CLOSED) visit, for post-Shed-Out Test Before /
    Test After combined signing. Raises OperationsDashboardIntegrationError on any failure, including
    404 for a visit that is not CLOSED - callers fail closed."""
    return _dashboard_request(
        "GET", f"/api/internal/shed-visits/{shed_visit_id}/closed-context", None, "DASHBOARD_CLOSED_VISIT_CONTEXT",
    )
