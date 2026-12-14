"""Isolated regression coverage for TB approval and the paired TA document."""
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from test_tb_ta_report import (db_session, _make_locomotive, _make_section,
    _build_two_group_template, _make_header, _add_value)
from app.models.user import User
from app.schemas.checksheet_header import ChecksheetStatusUpdate, ChecksheetStatus
from app.services import tbta_signing_service as paired, checksheet_service, digital_signature_v2_service as signing
from app.services.pdf_service import PdfService

@pytest.fixture
def pair(db_session, monkeypatch):
    db=db_session
    _make_locomotive(db); _make_section(db); _build_two_group_template(db)
    tb=_make_header(db,1,1,1,501,'TEST_BEFORE')
    ta=_make_header(db,2,1,1,501,'TEST_AFTER')
    user=User(employee_id='REVIEW', name='Test Supervisor', mobile='9000000099',role='Supervisor',section_id=18,is_active=True)
    db.add(user)
    for h in (tb,ta):
        for f in (10,11,12): _add_value(db,h.id,f,'3.2' if f==10 else 'Checked')
    tb.status='APPROVED'; tb.approved_by=user.id; ta.status='UNDER_REVIEW'; db.commit()
    monkeypatch.setattr(paired.operations_dashboard_client,'fetch_active_shed_visits',lambda **kw:[{'shed_visit_id':501}])
    monkeypatch.setattr(checksheet_service,'_notify_dashboard_of_lifecycle_change',lambda h:None)
    return db,tb,ta,user

def test_tb_approval_records_supervisor_without_signature(pair):
    db,tb,ta,user=pair; tb.status='UNDER_REVIEW'; db.commit()
    result=checksheet_service.change_checksheet_status(db,tb.id,ChecksheetStatusUpdate(status=ChecksheetStatus.APPROVED),user)
    assert tb.status=='APPROVED' and tb.approved_by==user.id and tb.approved_at
    assert tb.digital_signature is None
    assert result['signoff_mode']=='TBTA_PAIRED' and result['individual_dsc_allowed'] is False

def test_tb_cannot_be_individually_signed(pair):
    db,tb,ta,user=pair; tb.status='UNDER_REVIEW'; db.commit()
    with pytest.raises(HTTPException,match='supervisor approval only'):
        signing.check_signature_eligibility(db,tb.id,user)

def test_ta_requires_review_and_matching_tb_approval(pair):
    db,tb,ta,user=pair
    assert signing.check_signature_eligibility(db,ta.id,user)=={'eligible':True}
    tb.status='SUBMITTED'; db.commit()
    with pytest.raises(HTTPException,match='Approve the matching Test Before'):
        signing.check_signature_eligibility(db,ta.id,user)

def test_pair_rejects_cross_visit_or_mismatched_identity(pair):
    db,tb,ta,user=pair; tb.shed_visit_id=502; db.commit()
    with pytest.raises(HTTPException,match='Exactly one'):
        paired.resolve_pair(db,ta)
    tb.shed_visit_id=501; tb.schedule_variant='IC'; db.commit()
    with pytest.raises(HTTPException,match='identities do not match'):
        paired.resolve_pair(db,ta)

def test_skip_renders_no_invented_readings(pair,monkeypatch):
    db,tb,ta,user=pair
    monkeypatch.setattr(paired.operations_dashboard_client,'fetch_active_shed_visits',lambda **kw:[{'shed_visit_id':501,'test_before_skipped':True}])
    before,exception=paired.resolve_pair(db,ta)
    assert before is None
    _,metadata,sections,_,_=PdfService(output_dir='/tmp')._build_tb_ta_document(before,ta,tb_exception=exception)
    assert 'Skipped' in metadata['Test Before Status']
    assert all(row[3]=='Not performed' for section in sections for row in section['rows'])
    assert any(row[4]=='3.2' for section in sections for row in section['rows'])

@pytest.mark.parametrize('change',['pdf','actor','token','data','expired'])
def test_signing_preparation_rejects_changed_data_or_actor(pair,monkeypatch,change):
    db,tb,ta,user=pair; pdf=b'%PDF-reviewed-pair'
    token=paired.preparation_token(db,ta,user,pdf)
    paired.verify_preparation(db,ta,user,pdf,token)
    if change=='pdf': pdf+=b'altered'
    if change=='actor': user=SimpleNamespace(id=user.id+1)
    if change=='token': token=token[:-1]+('1' if token[-1]!='1' else '2')
    if change=='data': ta.values[0].field_value='9.0'
    if change=='expired': monkeypatch.setattr(paired.time,'time',lambda:99999999999)
    with pytest.raises(HTTPException,match='preparation is missing, expired or changed'):
        paired.verify_preparation(db,ta,user,pdf,token)

def test_prepare_renders_one_combined_pdf(pair,monkeypatch):
    from app.schemas.digital_signature_v2 import PrepareSignatureRequestV2
    db,tb,ta,user=pair
    captured={}
    def render(before,after,**kw):
        captured.update(before=before,after=after,signature=kw['digital_signature'])
        return b'%PDF-paired'
    monkeypatch.setattr(signing.pdf_service,'generate_tb_ta_pdf_bytes',render)
    monkeypatch.setattr(signing,'prepare_for_external_signing',lambda pdf:(pdf,b'digest','region'))
    result=signing.prepare_document_for_signing(db,ta.id,PrepareSignatureRequestV2(certificate_subject='Test',certificate_issuer='Test CA',certificate_serial_number='123'),user)
    assert result[0]==b'%PDF-paired' and captured['before'].id==tb.id and captured['after'].id==ta.id
    assert captured['signature'].supervisor_name==user.name


def test_failed_reading_is_highlighted_only_in_its_own_column(pair):
    db,tb,ta,user=pair
    field=ta.values[0].field
    field.min_value=3.0; field.max_value=3.5
    ta.values[0].field_value='4.5'
    _,_,sections,_,_=PdfService(output_dir='/tmp')._build_tb_ta_document(tb,ta)
    assert sections[0]['row_styles'][0]=={4:'fail'}


def test_signed_combined_report_serves_original_bytes_after_visit_closes(pair,monkeypatch):
    from app.api import checksheet as api
    from app.models.digital_signature import DigitalSignature
    db,tb,ta,user=pair
    ta.digital_signature=DigitalSignature()
    ta.pdf_path='/private/tbta_501_1_2_signed_original.pdf'
    monkeypatch.setattr(api,'get_tb_ta_pair',lambda *args,**kw:(tb,ta))
    expected=object()
    monkeypatch.setattr(api.signed_document_service,'signed_document_response',lambda h:expected if h is ta else None)
    def forbidden(**kw): raise AssertionError('Historical signed report must not need an active visit')
    monkeypatch.setattr(paired.operations_dashboard_client,'fetch_active_shed_visits',forbidden)
    assert api.download_tb_ta_pdf(501,template_id=1,db=db,current_user=user) is expected


def test_test_before_recorded_before_planning_pairs_with_the_planned_test_after(pair):
    """Migration 096: a Test Before recorded while the visit was UNPLANNED carries no schedule. It must pair with the
    planned Test After of the same visit/template/loco/section/equipment (05-07 Dec: 31 pairs, e.g. loco 42258)."""
    db,tb,ta,user=pair; tb.schedule_family=None; tb.schedule_variant=None; db.commit()
    before,exception=paired.resolve_pair(db,ta)
    assert before.id==tb.id and exception is None
    pdf=b'%PDF-reviewed-pair'; token=paired.preparation_token(db,ta,user,pdf)
    paired.verify_preparation(db,ta,user,pdf,token)               # signing binds to the reviewed data as before
    ta.values[0].field_value='9.0'
    with pytest.raises(HTTPException,match='preparation is missing, expired or changed'):
        paired.verify_preparation(db,ta,user,pdf,token)            # a genuinely altered record is still rejected


@pytest.mark.parametrize('family,variant',[('MINOR','IC'),('MINOR','IA0')])  # half-null is impossible: chk_checksheet_visit_family_model
def test_a_partial_or_different_schedule_is_still_a_mismatch(pair,family,variant):
    db,tb,ta,user=pair; tb.schedule_family=family; tb.schedule_variant=variant; db.commit()
    with pytest.raises(HTTPException,match='identities do not match'):
        paired.resolve_pair(db,ta)


def test_unplanned_test_before_of_another_section_or_loco_is_still_refused(pair):
    db,tb,ta,user=pair; tb.schedule_family=None; tb.schedule_variant=None; tb.section_id=(ta.section_id or 0)+1; db.commit()
    with pytest.raises(HTTPException,match='identities do not match'):
        paired.resolve_pair(db,ta)
