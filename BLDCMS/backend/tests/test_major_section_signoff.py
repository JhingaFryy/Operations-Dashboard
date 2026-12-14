from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_value import ChecksheetValue
from app.models.digital_signature import DigitalSignature
from app.schemas.checksheet_header import ChecksheetStatus
from app.services import minor_inspection_signoff_service as service
from app.services import minor_inspection_review_service as review
from app.services import digital_signature_v2_service as dsc
from app.services.pdf_service import PdfService
from test_minor_inspection_section_signoff import db, world, _adopt, _status, _sign, client_module, VISIT_ID


def major(world, monkeypatch, variant='TOH'):
    db = world['db']
    _adopt(db)
    template = world['templates']['hb']
    template.minor_inspection_equipment_id = None
    template.minor_inspection_performa_variant = None
    db.commit()
    h = ChecksheetHeader(locomotive_id=world['loco'].id, section_id=world['m6'].id,
        template_id=template.id, technician_mobile=world['technician'].mobile,
        work_type=variant, status='SUBMITTED', shed_visit_id=VISIT_ID,
        schedule_family='MAJOR', schedule_variant=variant, workflow_stage_type=None)
    db.add(h)
    db.flush()
    db.add(ChecksheetValue(checksheet_id=h.id, field_id=template.fields[0].id, field_value='OK'))
    db.commit()
    payload = {'frozen': True, 'schedule_family': 'MAJOR', 'requirements': [{
        'requirement_id': 1, 'workflow_stage_type': None, 'template_id': template.id,
        'is_required': True, 'is_active': True, 'section_id': h.section_id,
        'equipment_id': None, 'maintenance_type': None}]}
    monkeypatch.setattr(client_module, 'fetch_frozen_work_package', lambda _: payload)
    monkeypatch.setattr(client_module, 'reconcile_shed_visit', lambda *a, **kw: None)
    return h, payload


@pytest.mark.parametrize('variant', ['TOH', 'IOH'])
def test_major_review_approval_and_combined_pdf(world, monkeypatch, variant):
    h, payload = major(world, monkeypatch, variant)
    db = world['db']
    assert service.evaluate_section(db, VISIT_ID, h.section_id).reason == service.NOT_ALL_APPROVED
    response = _status(db, h, world['supervisor'], ChecksheetStatus.APPROVED)
    assert response['individual_dsc_allowed'] is False
    assert db.query(DigitalSignature).count() == 0
    state = service.evaluate_section(db, VISIT_ID, h.section_id)
    assert state.ready and state.requirements[0].checksheet_id == h.id
    from app.services.minor_section_signature_service import _draft_signoff
    signoff = _draft_signoff(db, VISIT_ID, h.section_id, [h])
    title, _, sections, _, _ = PdfService()._build_minor_section_signoff_document(signoff, [h], 'Supervisor')
    assert variant in title
    assert any('OK' in str(s['rows']) for s in sections)
    assert PdfService().generate_minor_section_signoff_pdf_bytes(signoff, [h]).startswith(b'%PDF')


def test_major_full_identity_optional_amc_and_cross_section(world, monkeypatch):
    h, payload = major(world, monkeypatch)
    db = world['db']
    req = payload['requirements'][0]
    req['maintenance_type'] = 'Different work'
    assert service.evaluate_section(db, VISIT_ID, h.section_id).reason == service.MISSING_CHECKSHEETS
    req['maintenance_type'] = None
    req['under_amc'] = True
    assert service.evaluate_section(db, VISIT_ID, h.section_id).reason == service.NO_REQUIREMENTS
    req['under_amc'] = False
    req['is_required'] = False
    assert service.evaluate_section(db, VISIT_ID, h.section_id).reason == service.NO_REQUIREMENTS
    with pytest.raises(HTTPException) as error:
        _status(db, h, world['other_supervisor'], ChecksheetStatus.APPROVED)
    assert error.value.status_code == 403
    _status(db, h, world['supervisor'], ChecksheetStatus.UNDER_REVIEW)
    with pytest.raises(HTTPException) as error:
        dsc.check_signature_eligibility(db, h.id, world['supervisor'])
    assert error.value.status_code == 409


def test_major_tab_scopes_visit_and_section(world, monkeypatch):
    h, _ = major(world, monkeypatch)
    monkeypatch.setattr(review, 'list_active_shed_visits', lambda db: [SimpleNamespace(
        shed_visit_id=VISIT_ID, schedule_family='MAJOR', schedule_variant='TOH',
        loco_number='30542', locomotive_type='WAP-7', technology='3_PHASE', arrival_at=None)])
    assert not review.build_review(world['db'], world['supervisor']).visits
    result = review.build_review(world['db'], world['supervisor'], 'MAJOR')
    assert result.visits[0].sections[0].checksheets[0].checksheet_id == h.id
    assert not review.build_review(world['db'], world['other_supervisor'], 'MAJOR').visits[0].sections


@pytest.mark.parametrize('variant', ['TOH', 'IOH'])
def test_major_signing_pins_approved_checksheets_and_locks_them(world, monkeypatch, variant):
    h, _ = major(world, monkeypatch, variant)
    _status(world['db'], h, world['supervisor'], ChecksheetStatus.APPROVED)
    signoff = _sign(world, monkeypatch)
    assert signoff.schedule_variant == variant and signoff.status == 'SIGNED'
    assert service.load_pinned_checksheets(world['db'], signoff)[0].id == h.id
    with pytest.raises(HTTPException) as error:
        _status(world['db'], h, world['supervisor'], ChecksheetStatus.REJECTED, reason='Cannot alter signed record')
    assert error.value.status_code == 409
