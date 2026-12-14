"""Module 40: Digital Signature (DSC) v2 - eMudhra emBridge integration, the sole supported
digital-signature provider (the earlier IREPSSigner-based v1 endpoints on app.api.checksheet were
removed in Module 41.5; see docs/EMBRIDGE_INTEGRATION.md).
"""
import base64
import os
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.logging import get_logger
from app.core.rate_limit import LOCAL_SCOPE_HEADER, rate_limit_by_employee, shared_limit_by_employee
from app.database.database import get_db
from app.models.user import User
from app.schemas.checksheet_header import ChecksheetHeaderDetailResponse
from app.schemas.digital_signature_v2 import (
    CompleteSignatureRequestV2,
    DigitalSignatureResponseV2,
    EmBridgeHelperProxyRequest,
    PrepareSignatureRequestV2,
    PrepareSignatureResponseV2,
    SignatureEligibilityResponseV2,
)
from app.security.dependencies import get_current_user
from app.services import digital_signature_v2_service
from sqlalchemy.orm import Session

router = APIRouter(prefix="/checksheet", tags=["Digital Signature v2 (emBridge)"])

# eMudhra's own encryption service for emBridge requests/responses. Confirmed live and real (a raw
# request returns an actual Java stack trace naming the internal servlet class `bridglet.helper`),
# but it does not send permissive CORS headers for third-party origins - eMudhra's own demo page
# only ever calls it same-origin (see docs/EMBRIDGE_INTEGRATION.md). Calling it from this backend
# instead of the browser sidesteps that entirely: CORS is a browser same-origin policy, it does not
# apply to server-to-server HTTP calls at all, so this is not a workaround of any kind - it's the
# standard "backend proxy" pattern for a third-party API that only allows first-party browser
# access, which is well-established.
EMBRIDGE_HELPER_URL = "https://embridge.emudhra.com/helper"
# Connect fast or fail; eMudhra's encryption itself can take several seconds (p90 9.6 s on 22 Oct).
EMBRIDGE_HELPER_TIMEOUT = httpx.Timeout(20.0, connect=5.0)
_SLOW_HELPER_MS = 5000

# One signature makes ~6 helper calls (encrypt + decrypt for list-tokens, list-certificates and
# sign; median 6 measured over 41 signatures on 22 Oct, more with several tokens or a retried PIN).
# The helper therefore has its OWN budget: it used to share RATE_LIMIT_DIGITAL_SIGNATURE (20 per
# 5 min) with prepare/complete, which a supervisor signing sections back to back exhausted in about
# 3 signatures. Busiest 5-minute window on record (14-23 Oct, ALL users together): 101 calls; peak
# concurrency 3. So, PER EMPLOYEE and ACROSS ALL WORKERS (app.core.shared_limits): 120 per 5 min
# (about 20 signatures) and 4 in flight.
# A slot is held by its worker for the whole call (never freed early, however long the call), and
# its 30 s lease is renewed every 10 s. If eMudhra's outcome is unknown (timeout after sending, or
# the worker died) the slot stays counted for a further lease, as eMudhra may still be processing.
# (Environment overrides exist for the multi-worker tests; production sets neither.)
HELPER_LIMITS = dict(max_requests=120, window_seconds=300, max_in_flight=4, action="LIMIT_EMBRIDGE_HELPER",
                     lease_seconds=float(os.getenv("BLDCMS_HELPER_LEASE_SECONDS", "30")),
                     renew_every=float(os.getenv("BLDCMS_HELPER_LEASE_RENEW_SECONDS", "10")))
_UPSTREAM_RETRY_AFTER_CAP = 300

logger = get_logger("app.digital_signature_v2")


@router.post(
    "/signature-v2/embridge-helper",
    # scope="function": the slot is released BEFORE the response is sent. With the default
    # ("request") it would be released after, so a client's next call could arrive while its
    # previous, already-answered call still held a slot - and be refused as "in progress".
    dependencies=[Depends(shared_limit_by_employee(**HELPER_LIMITS), scope="function")],
)
def proxy_embridge_helper(
    payload: EmBridgeHelperProxyRequest,
    request: Request,
    current_user: User = Depends(get_current_user)
):
    """Relays a request verbatim to eMudhra's own encryption service (see EMBRIDGE_HELPER_URL
    above) and returns its response verbatim. This backend never inspects, decrypts, or otherwise
    understands the payload - it exists purely because the browser cannot call
    embridge.emudhra.com/helper directly (no CORS allowance for third-party origins), not because
    this backend needs to be involved in emBridge's encryption scheme."""
    ref = getattr(request.state, "request_id", None) or "-"
    mode = payload.requestMode if payload.requestMode in ("enc", "dec") else "other"   # client-supplied
    started = time.monotonic()

    def fail(category: str, message: str, upstream_status: int | None, exc: Exception | None = None,
             http_status: int = status.HTTP_502_BAD_GATEWAY, headers: dict | None = None):
        # Sanitized: category, upstream status, latency, mode and correlation id only - never the
        # payload (it carries the encrypted DSC request/response, which includes the PIN for a
        # signing call), tokens, document contents or certificate details.
        logger.warning(
            "emBridge helper failed: category=%s upstream_status=%s latency_ms=%d mode=%s ref=%s",
            category, upstream_status, (time.monotonic() - started) * 1000, mode, ref,
            extra={"action": "EMBRIDGE_HELPER_FAILED", "success": False},
        )
        raise HTTPException(status_code=http_status, detail=f"{message} (ref {ref})", headers=headers) from exc

    # Tells the limiter (shared_limit_by_employee) whether eMudhra may still be working on this call:
    # "answered" / "not_sent" free the slot at once; anything else leaves it "unknown" -> quarantine.
    try:
        response = httpx.post(EMBRIDGE_HELPER_URL, json=payload.model_dump(), timeout=EMBRIDGE_HELPER_TIMEOUT)
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        request.state.upstream_outcome = "not_sent"          # no connection: nothing reached eMudhra
        fail("timeout" if isinstance(exc, httpx.ConnectTimeout) else "connect_error",
             "Could not reach eMudhra's emBridge encryption service.", None, exc)
    except httpx.TimeoutException as exc:                     # sent; no answer in time
        fail("timeout", "eMudhra's emBridge encryption service did not respond in time.", None, exc)
    except httpx.HTTPError as exc:                            # connection broke after sending
        fail("connect_error", "Could not reach eMudhra's emBridge encryption service.", None, exc)
    request.state.upstream_outcome = "answered"
    if response.status_code == 429:
        # eMudhra itself is throttling. Relayed as 429 marked "upstream" - distinct from our own
        # (local) throttling, and NOT automatically retried by the Dashboard: the request did
        # reach the provider, so whether it was acted on is not ours to assume.
        wait = response.headers.get("Retry-After", "")
        wait = str(min(int(wait), _UPSTREAM_RETRY_AFTER_CAP)) if wait.isdigit() else "30"
        fail("upstream_throttled", "eMudhra's emBridge encryption service is busy.", 429, None,
             http_status=status.HTTP_429_TOO_MANY_REQUESTS, headers={"Retry-After": wait, LOCAL_SCOPE_HEADER: "upstream"})
    if response.status_code != 200:
        fail("upstream_status", f"emBridge encryption service returned HTTP {response.status_code}.", response.status_code)
    try:
        body = response.json()
    except ValueError as exc:
        fail("invalid_response", "emBridge encryption service returned an unreadable response.", 200, exc)
    latency_ms = (time.monotonic() - started) * 1000
    if latency_ms >= _SLOW_HELPER_MS:
        logger.info("emBridge helper slow: latency_ms=%d mode=%s ref=%s", latency_ms, mode, ref)
    return body


@router.get("/{checksheet_id}/signature-v2/eligibility", response_model=SignatureEligibilityResponseV2)
def check_signature_eligibility_v2(
    checksheet_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return digital_signature_v2_service.check_signature_eligibility(db, checksheet_id, current_user)


@router.post(
    "/{checksheet_id}/signature-v2/prepare",
    response_model=PrepareSignatureResponseV2,
    dependencies=[Depends(rate_limit_by_employee(20, 300, "RATE_LIMIT_DIGITAL_SIGNATURE"))],
)
def prepare_signature_document_v2(
    checksheet_id: int,
    payload: PrepareSignatureRequestV2,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    prepared_pdf_bytes, document_digest, region = digital_signature_v2_service.prepare_document_for_signing(
        db, checksheet_id, payload, current_user,
    )
    from app.services import tbta_signing_service
    from app.models.checksheet_header import ChecksheetHeader
    token = tbta_signing_service.preparation_token(db, db.get(ChecksheetHeader, checksheet_id), current_user, prepared_pdf_bytes)
    return PrepareSignatureResponseV2(
        prepared_pdf_base64=base64.b64encode(prepared_pdf_bytes).decode("ascii"),
        document_digest_base64=base64.b64encode(document_digest).decode("ascii"),
        reserved_region_start=region.reserved_region_start,
        reserved_region_end=region.reserved_region_end,
        preparation_token=token,
    )


@router.post(
    "/{checksheet_id}/signature-v2/complete",
    response_model=ChecksheetHeaderDetailResponse,
    dependencies=[Depends(rate_limit_by_employee(20, 300, "RATE_LIMIT_DIGITAL_SIGNATURE"))],
)
def complete_signature_v2(
    checksheet_id: int,
    payload: CompleteSignatureRequestV2,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    ip_address = request.client.host if request.client else None
    return digital_signature_v2_service.complete_signature(db, checksheet_id, payload, current_user, ip_address)


@router.get("/{checksheet_id}/signature-v2", response_model=DigitalSignatureResponseV2)
def get_signature_v2(
    checksheet_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return digital_signature_v2_service.get_signature_detail(db, checksheet_id, current_user)
