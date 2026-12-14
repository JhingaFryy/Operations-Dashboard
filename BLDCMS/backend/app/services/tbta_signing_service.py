"""Pair one visit's matching TB/TA performa and bind signing to its reviewed data."""
import base64
import hashlib
import hmac
import json
import time

from fastapi import HTTPException
from sqlalchemy import inspect
from app.models.checksheet_header import ChecksheetHeader
from app.security.jwt import SECRET_KEY
from app.services import operations_dashboard_client


def is_tbta(header):
    return (header.schedule_family in ('MINOR', None) and header.shed_visit_id is not None
            and header.workflow_stage_type in ('TEST_BEFORE', 'TEST_AFTER'))


def resolve_pair(db, ta, *, require_approval=True):
    """Never pair different visits, templates, sections, equipment or locomotive identities."""
    visits = operations_dashboard_client.fetch_active_shed_visits(schedule_family='MINOR')
    visit = next((v for v in visits if v.get('shed_visit_id', v.get('id')) == ta.shed_visit_id), None)
    if visit is None:
        visit = _closed_visit_context(db, ta.shed_visit_id)
    if visit is None:
        raise HTTPException(409, 'The shed visit is no longer active; combined signing is unavailable.')
    if visit.get('test_before_skipped'):
        return None, 'Skipped for this shed visit; no Test Before readings are certified.'
    candidates = db.query(ChecksheetHeader).filter(
        ChecksheetHeader.superseded_at.is_(None), ChecksheetHeader.shed_visit_id == ta.shed_visit_id,
        ChecksheetHeader.template_id == ta.template_id,
        ChecksheetHeader.workflow_stage_type == 'TEST_BEFORE',
    ).all()
    if not candidates and visit.get('test_before_legacy_waived'):
        return None, 'Not recorded: this visit has an explicitly grandfathered Test Before waiver.'
    if len(candidates) != 1:
        raise HTTPException(409, 'Exactly one matching Test Before checksheet is required for combined signing.')
    tb = candidates[0]
    for name in ('locomotive_id', 'section_id', 'equipment_id'):
        if getattr(tb, name) != getattr(ta, name):
            raise HTTPException(409, 'Test Before and Test After identities do not match.')
    # A Test Before recorded while the visit was UNPLANNED (migration 096) is stored with NO schedule - it was offered
    # only because its performa is identical for every Minor variant. It pairs with the planned Test After of the same
    # visit and template. Any other schedule difference is still a mismatch.
    unplanned_tb = tb.schedule_family is None and tb.schedule_variant is None
    if not unplanned_tb and (tb.schedule_family != ta.schedule_family or tb.schedule_variant != ta.schedule_variant):
        raise HTTPException(409, 'Test Before and Test After identities do not match.')
    if require_approval and tb.status != 'APPROVED':
        raise HTTPException(409, 'Approve the matching Test Before checksheet before signing Test After.')
    return tb, None


def _closed_visit_context(db, shed_visit_id):
    """SHIFT workflow correction (2026-12-10): a Shed-Out (CLOSED) visit's Test Before / Test After are still signed
    by the SHIFT Supervisor, so the pairing reads the SAME context for that one visit from Operations Dashboard. Only
    for a visit the shared table says is CLOSED; None (-> the existing 409) otherwise or when Dashboard cannot say."""
    from app.services import visit_scope_lock
    if not visit_scope_lock.is_closed_visit(db, shed_visit_id):
        return None
    try:
        visit = operations_dashboard_client.fetch_closed_visit_context(shed_visit_id)
    except operations_dashboard_client.OperationsDashboardIntegrationError:
        return None
    if not isinstance(visit, dict) or visit.get('shed_visit_id') != shed_visit_id or visit.get('status') != 'CLOSED':
        return None
    return visit


def _columns(obj):
    return {a.key: getattr(obj, a.key) for a in inspect(type(obj)).column_attrs}


def fingerprint(tb, ta, exception):
    data = {'exception': exception, 'headers': []}
    for h in (tb, ta):
        if h is not None:
            data['headers'].append({'header': _columns(h),
                'values': sorted([_columns(v) for v in h.values], key=lambda v: v['id']),
                'fields': sorted([_columns(f) for f in h.template.fields], key=lambda f: f['id'])})
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def preparation_token(db, header, user, pdf):
    if not is_tbta(header) or header.workflow_stage_type != 'TEST_AFTER':
        return None
    tb, exception = resolve_pair(db, header)
    body = json.dumps({'purpose':'tbta-signing', 'actor':user.id, 'ta':header.id,
        'pdf':hashlib.sha256(pdf).hexdigest(), 'snapshot':fingerprint(tb, header, exception),
        'expires':int(time.time())+1800}, sort_keys=True).encode()
    encoded = base64.urlsafe_b64encode(body).decode()
    signature = hmac.new(SECRET_KEY.encode(), body, hashlib.sha256).hexdigest()
    return encoded+'.'+signature


def verify_preparation(db, header, user, pdf, token):
    try:
        encoded, signature = (token or '').rsplit('.', 1)
        body = base64.urlsafe_b64decode(encoded)
        expected = hmac.new(SECRET_KEY.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError("Invalid preparation signature")
        data = json.loads(body)
        tb, exception = resolve_pair(db, header)
        valid = (data['purpose'] == 'tbta-signing' and data['actor'] == user.id
                 and data['ta'] == header.id and data['expires'] >= time.time()
                 and data['pdf'] == hashlib.sha256(pdf).hexdigest()
                 and data['snapshot'] == fingerprint(tb, header, exception))
        if not valid:
            raise ValueError('Preparation no longer matches')
    except (ValueError, KeyError, TypeError, AssertionError):
        raise HTTPException(409, 'The combined signing preparation is missing, expired or changed. Reload and prepare it again.') from None
