"""Finalized (combined) PDFs never print less recorded maintenance data than the individual document (2026-11-24).

Covers the shared resolver (app/services/pdf_field_resolution.py) and every combined path: the Minor section
document (equipment header parameters, historical checkpoints, additional recorded values, locomotive type on the
draft that is signed), the Major section document's per-checksheet identity, and the Test Before / Test After
pairing (field-key collisions, deactivated fields). Values print exactly as stored.
"""

import collections
import io
from datetime import datetime, timezone
from types import SimpleNamespace

import pdfplumber
import pytest

from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_value import ChecksheetValue
from app.models.minor_inspection import MinorInspectionCheckpoint, MinorInspectionCheckpointSchedule, MinorInspectionInstanceField
from app.models.template_field import TemplateField
from app.services import minor_inspection_signoff_service as signoff_service
from app.services import minor_section_signature_service as signer
from app.services.pdf_field_resolution import resolve_minor_inspection_fields
from app.services.pdf_service import PdfService
from tests.test_minor_inspection_section_signoff import (  # noqa: F401 - fixtures
    VISIT_ID, _adopt, _approve_all, _freeze, db, world,
)
from tests.test_tb_ta_report import (  # noqa: F401 - fixtures
    _make_header, _make_locomotive, _make_section, _make_shared_template, db_session,
)

MULTILINE = "Strip replaced\nShunt re-tightened"
LONG = "Observed minor scoring on the left horn; dressed, cleaned and rechecked; " * 4
PARAMS = [("PT Details", "S.N.", "Jo.7244.1018"), ("PT Details", "Mfg.", "not available"), ("PCU Details", "S.N.", "042"),
          ("PCU Details", "Count", "0"), ("PCU Details", "Note", ""), ("Remarks", "Long", LONG), ("Remarks", "Multi", MULTILINE)]


def _field(db, template, key, label, order, ftype="text", standard=None, active=True):
    f = TemplateField(template_id=template.id, field_key=key, field_label=label, field_type=ftype, required=False,
                      display_order=order, standard_value=standard, is_active=active)
    db.add(f)
    db.commit()
    return f


def _with_header_params(world):
    """HB CUBICLE's template gets instance (header) parameters - SB CUBICLE keeps none."""
    db, t = world["db"], world["templates"]["hb"]
    fields = []
    for i, (group, prompt, _) in enumerate(PARAMS, start=1):
        f = _field(db, t, f"hb_param_{i}", f"{group} {prompt}", 100 + i, active=False)
        db.add(MinorInspectionInstanceField(template_id=t.id, template_field_id=f.id, source_group_label=group,
                                            source_prompt=prompt, display_order=i))
        fields.append(f)
    db.commit()
    return fields


def _record(world, header, fields_values):
    for f, v in fields_values:
        world["db"].add(ChecksheetValue(checksheet_id=header.id, field_id=f.id, field_value=v))
    world["db"].commit()
    world["db"].refresh(header)


def _section_doc(world, monkeypatch, record=None, after=None):
    """Freeze + adopt the visit, approve HB and SB, record extra values on HB, then return (draft, headers, hb)."""
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    state = signoff_service.evaluate_section(world["db"], VISIT_ID, world["m6"].id)
    headers = signer._load_headers_in_order(world["db"], [r.checksheet_id for r in state.requirements])
    hb = next(h for h in headers if h.template_id == world["templates"]["hb"].id)
    if record:
        _record(world, hb, record)
    if after:
        after()
    draft = signer._draft_signoff(world["db"], VISIT_ID, world["m6"].id, headers)
    return draft, headers, hb


def _blocks(sections):
    """Per checksheet id: the sections of its equipment block (a block ends with its attribution table)."""
    out, cur = {}, []
    for s in sections:
        cur.append(s)
        ref = next((r[1] for r in s.get("rows", []) if r and r[0] == "Checksheet Ref."), None)
        if ref:
            out[int(str(ref).lstrip("#"))] = cur
            cur = []
    return out


def _printed(block):
    c = collections.Counter()
    for s in block:
        if any(r and r[0] == "Checksheet Ref." for r in s.get("rows", [])):
            continue
        for r in s.get("rows", []):
            v = r[1] if s.get("headers") == ["Field", "Value"] else r[3]
            if v not in (None, ""):
                c[v] += 1
    return c


def _recorded(header):
    return collections.Counter(v.field_value for v in header.values if v.field.field_type != "group" and v.field_value not in (None, ""))


def _text(pdf_bytes):
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        return "\n".join(p.extract_text() or "" for p in pdf.pages)


# =========================================================================== combined Minor section document ==

def test_the_signed_draft_prints_the_locomotive_type_and_stays_out_of_the_session(monkeypatch, world):
    draft, headers, _hb = _section_doc(world, monkeypatch)
    assert draft not in world["db"]                                            # still never persisted
    _t, metadata, *_ = PdfService()._build_minor_section_signoff_document(draft, headers, "S")
    assert metadata["Locomotive Type"] == "WAP-7"
    assert draft not in world["db"] and world["db"].query(signer.MinorInspectionSectionSignoff).count() == 0


def test_equipment_header_parameters_print_under_their_own_equipment_before_the_checkpoints(monkeypatch, world):
    fields = _with_header_params(world)
    draft, headers, hb = _section_doc(world, monkeypatch, record=[(f, v) for f, (_, _, v) in zip(fields, PARAMS)])
    _t, _m, sections, *_ = PdfService()._build_minor_section_signoff_document(draft, headers, "S")
    blocks = _blocks(sections)
    hb_block, sb_block = blocks[hb.id], blocks[[h.id for h in headers if h.id != hb.id][0]]
    params = hb_block[0]
    assert params["title"].startswith("EQUIPMENT: HB CUBICLE") and params["headers"] == ["Field", "Value"]
    assert params["rows"] == [(f"{g} {p}", v) for g, p, v in PARAMS]          # order + exact values, "042", "0", ""
    assert hb_block[1]["title"] is None and hb_block[1]["headers"][:2] == ["Sr. No.", "Schedule Activity"]
    # equipment without header parameters keeps the compact layout (heading on the checkpoint table)
    assert sb_block[0]["title"].startswith("EQUIPMENT: SB CUBICLE") and sb_block[0]["headers"][1] == "Schedule Activity"
    assert not any("Jo.7244.1018" in str(r) for s in sb_block for r in s.get("rows", []))   # never the wrong equipment
    for h in headers:                                                          # exact parity, no loss, no duplicate
        assert _printed(blocks[h.id]) == _recorded(h)


def test_individual_and_combined_documents_print_the_same_recorded_values(monkeypatch, world):
    fields = _with_header_params(world)
    draft, headers, hb = _section_doc(world, monkeypatch, record=[(f, v) for f, (_, _, v) in zip(fields, PARAMS)])
    svc = PdfService()
    _t, _m, sections, *_ = svc._build_minor_section_signoff_document(draft, headers, "S")
    blocks = _blocks(sections)
    for h in headers:
        _ti, meta, ind_sections, *_ = svc._build_checksheet_document(h)
        params = {r.label for r in resolve_minor_inspection_fields(h).header_params}
        individual = _printed([s for s in ind_sections if s.get("title") != "Final Status"])
        individual.update(v for k, v in meta.items() if k in params and v not in (None, ""))
        assert individual == _printed(blocks[h.id]) == _recorded(h)


def test_rendered_pdf_contains_every_value_with_leading_zeros_and_line_breaks(monkeypatch, world):
    fields = _with_header_params(world)
    draft, headers, hb = _section_doc(world, monkeypatch, record=[(f, v) for f, (_, _, v) in zip(fields, PARAMS)])
    text = _text(PdfService().generate_minor_section_signoff_pdf_bytes(draft, headers, "S"))
    for needle in ("Jo.7244.1018", "not available", "042", "WAP-7", "Strip replaced", "Shunt re-tightened"):
        assert needle in text, needle
    assert "Locomotive Type —" not in text
    lines = text.splitlines()
    assert any(l.strip().endswith("Strip replaced") for l in lines)        # the line break survived
    assert "Strip replaced Shunt re-tightened" not in text


def test_a_recorded_checkpoint_survives_a_later_schedule_correction_and_deactivation(monkeypatch, world):
    db = world["db"]
    t, eq = world["templates"]["hb"], world["equipment"]["hb"]
    later = _field(db, t, "hb_later", "Check earthing (later IC-only)", 2, standard="Tight")
    cp = MinorInspectionCheckpoint(minor_inspection_equipment_id=eq.id, template_field_id=later.id, template_id=t.id,
                                   source_serial_no="2", display_order=2, is_active=True)
    db.add(cp)
    db.commit()
    db.add(MinorInspectionCheckpointSchedule(checkpoint_id=cp.id, schedule_variant="IA"))
    db.commit()

    def correct_later():
        # afterwards: the checkpoint is moved to IC only and deactivated, the field retired
        db.query(MinorInspectionCheckpointSchedule).filter_by(checkpoint_id=cp.id).update({"schedule_variant": "IC"})
        cp.is_active, later.is_active = False, False
        db.commit()
        db.expire_all()

    draft, headers, hb = _section_doc(world, monkeypatch, record=[(later, "Tight - ok")], after=correct_later)
    _t, _m, sections, *_ = PdfService()._build_minor_section_signoff_document(draft, headers, "S")
    rows = [r for s in _blocks(sections)[hb.id] for r in s.get("rows", [])]
    assert ("2", "Check earthing (later IC-only)", "Tight", "Tight - ok") in rows


def test_an_unrecorded_checkpoint_of_another_schedule_still_is_not_printed(monkeypatch, world):
    db = world["db"]
    t, eq = world["templates"]["hb"], world["equipment"]["hb"]
    ic = _field(db, t, "hb_ic_only", "IC-only activity", 3)
    cp = MinorInspectionCheckpoint(minor_inspection_equipment_id=eq.id, template_field_id=ic.id, template_id=t.id,
                                   source_serial_no="3", display_order=3, is_active=True)
    db.add(cp)
    db.commit()
    db.add(MinorInspectionCheckpointSchedule(checkpoint_id=cp.id, schedule_variant="IC"))
    db.commit()
    draft, headers, hb = _section_doc(world, monkeypatch)
    _t, _m, sections, *_ = PdfService()._build_minor_section_signoff_document(draft, headers, "S")
    assert not any(r[1] == "IC-only activity" for s in _blocks(sections)[hb.id] for r in s.get("rows", []))


def test_a_value_on_a_field_with_no_directory_row_is_printed_as_an_additional_recorded_value(monkeypatch, world):
    db = world["db"]
    orphan = _field(db, world["templates"]["hb"], "hb_retired", "Retired remark", 9, standard="Note", active=False)
    draft, headers, hb = _section_doc(world, monkeypatch, record=[(orphan, "Recorded before retirement")])
    _t, _m, sections, *_ = PdfService()._build_minor_section_signoff_document(draft, headers, "S")
    extra = [s for s in _blocks(sections)[hb.id] if s.get("title") == "Additional Recorded Values"]
    assert extra and extra[0]["rows"] == [(9, "Retired remark", "Note", "Recorded before retirement")]
    _ti, _me, ind, *_ = PdfService()._build_checksheet_document(hb)
    assert any(s.get("title") == "Additional Recorded Values" for s in ind)


def test_major_blocks_keep_the_checksheet_identity(monkeypatch, world):
    svc = PdfService()
    meta = {"Equipment": "Main Compressor 2", "Traction Motor Number": "TM-0042", "Maintenance Type": "IOH", "Template": "x"}
    monkeypatch.setattr(svc, "_build_checksheet_document", lambda h: ("t", meta, [{"title": "Checking Points", "rows": []}], "b", []))
    major = SimpleNamespace(id=77, schedule_family="MAJOR", template=SimpleNamespace(template_name="M35-CP"),
                            technician=SimpleNamespace(name="T"), submitted_at=None, approved_at=None, locomotive=None)
    signoff = SimpleNamespace(locomotive_number_snapshot="30542", locomotive=SimpleNamespace(loco_model="WAG9HC"),
                              technology="3_PHASE", schedule_variant="TOH", section_name_snapshot="M35-CP", shed_visit_id=1)
    _t, metadata, sections, *_ = svc._build_minor_section_signoff_document(signoff, [major], "S")
    rows = dict(sections[0]["rows"])
    assert rows["Equipment"] == "Main Compressor 2" and rows["Traction Motor Number"] == "TM-0042" and rows["Maintenance Type"] == "IOH"
    assert metadata["Locomotive Type"] == "WAG9HC"


# =============================================================================== Test Before / Test After ==

def _leaf(db, id, key, label, order, active=True, deleted=False):
    f = TemplateField(id=id, template_id=1, field_key=key, field_label=label, field_type="text", display_order=order,
                      required=True, is_active=active, is_deleted=deleted)
    db.add(f)
    db.commit()
    return f


def _value(db, checksheet_id, field_id, value):
    db.add(ChecksheetValue(checksheet_id=checksheet_id, field_id=field_id, field_value=value))
    db.commit()


def _tbta(db, tb_id=1, ta_id=None):
    tb = db.get(ChecksheetHeader, tb_id)
    db.refresh(tb)
    ta = db.get(ChecksheetHeader, ta_id) if ta_id else None
    if ta is not None:
        db.refresh(ta)
    _, _, sections, _, _ = PdfService(output_dir="/tmp")._build_tb_ta_document(tb, ta)
    return [r for s in sections for r in s["rows"]]


def test_two_fields_sharing_a_key_each_print_their_own_reading(db_session):
    _make_locomotive(db_session); _make_section(db_session); _make_shared_template(db_session)
    _leaf(db_session, 10, "pn_sn07_cab1", "Cab 1 pressure", 1)
    _leaf(db_session, 11, "pn_sn07_cab1", "Cab 1 pressure (repeat)", 2)
    _make_header(db_session, id=1, template_id=1, locomotive_id=1, shed_visit_id=9, workflow_stage_type="TEST_BEFORE")
    _value(db_session, 1, 10, "5.0"); _value(db_session, 1, 11, "5.2")
    rows = _tbta(db_session)
    assert [(r[1], r[3]) for r in rows] == [("Cab 1 pressure", "5.0"), ("Cab 1 pressure (repeat)", "5.2")]
    assert all(r[4] is None for r in rows)                                  # Test After never copied


def test_a_reading_on_a_field_deleted_later_keeps_its_row_and_never_fills_its_replacement(db_session):
    _make_locomotive(db_session); _make_section(db_session); _make_shared_template(db_session)
    _leaf(db_session, 20, "hog1_c1", "HOG 1 (old)", 1, active=False, deleted=True)
    _leaf(db_session, 21, "hog1_c1", "HOG 1", 2)
    _make_header(db_session, id=1, template_id=1, locomotive_id=1, shed_visit_id=9, workflow_stage_type="TEST_BEFORE")
    _value(db_session, 1, 20, "0")
    rows = _tbta(db_session)
    assert ("HOG 1 (old)", "0") in [(r[1], r[3]) for r in rows]             # numeric zero kept
    assert ("HOG 1", None) in [(r[1], r[3]) for r in rows]                   # replacement not filled
