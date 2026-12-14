"""Inactive / out-of-scope checkpoints in checksheet PDFs (shared rule: pdf_field_resolution.is_printable_value).

An EMPTY value row on a deactivated, deleted or other-model field is not evidence and is not printed. A field that
is still in scope prints even when empty; a value actually recorded prints even after its field is deactivated."""

from app.models.checksheet_header import ChecksheetHeader
from app.models.minor_inspection import MinorInspectionCheckpoint, MinorInspectionCheckpointSchedule
from app.models.template_field import TemplateField
from app.services.pdf_field_resolution import resolve_minor_inspection_fields
from app.services.pdf_service import PdfService
from tests.test_pdf_finalized_data_integrity import (  # noqa: F401 - fixtures and helpers
    _blocks, _field, _leaf, _section_doc, _tbta, _value, world,
)
from tests.test_pdf_finalized_data_integrity import *  # noqa: F401,F403 - the fixtures it imports in turn
from tests.test_tb_ta_report import _make_header, _make_locomotive, _make_section, _make_shared_template


def _checkpoint(db, eq, t, f, serial, variant="IA", active=True):
    cp = MinorInspectionCheckpoint(minor_inspection_equipment_id=eq.id, template_field_id=f.id, template_id=t.id,
                                   source_serial_no=serial, display_order=int(serial), is_active=active)
    db.add(cp)
    db.commit()
    db.add(MinorInspectionCheckpointSchedule(checkpoint_id=cp.id, schedule_variant=variant))
    db.commit()
    return cp


def test_minor_combined_and_individual_drop_empty_inactive_rows_and_keep_active_empty_and_recorded(monkeypatch, world):
    db = world["db"]
    t, eq = world["templates"]["hb"], world["equipment"]["hb"]
    group = _field(db, t, "hb_grp", "Retired group", 20, ftype="group", active=False)
    gone = _field(db, t, "hb_gone", "Retired check", 21, active=False)
    gone.parent_field_id = group.id
    empty = _field(db, t, "hb_empty", "Active but empty", 22)
    kept = _field(db, t, "hb_kept", "Recorded then retired", 23)
    db.commit()
    for f, s in ((group, "20"), (gone, "21"), (empty, "22"), (kept, "23")):
        _checkpoint(db, eq, t, f, s)

    def retire():
        kept.is_active = False
        db.commit()
        db.expire_all()

    draft, headers, hb = _section_doc(world, monkeypatch, record=[(gone, ""), (empty, ""), (kept, "OK")], after=retire)
    _t, _m, sections, *_ = PdfService()._build_minor_section_signoff_document(draft, headers, "S")
    combined = [r for s in _blocks(sections)[hb.id] for r in s.get("rows", [])]
    labels = [r[1] for r in combined]
    assert "Retired check" not in labels and "Retired group" not in labels     # empty inactive row + empty heading
    assert "Active but empty" in labels                                          # active checkpoint stays
    assert ("23", "Recorded then retired", None, "OK") in [tuple(r[:4]) for r in combined]   # history kept, S.No kept
    assert not any("Retired check" in str(r) for s in sections for r in s.get("rows", []))   # not as "additional"

    resolved = resolve_minor_inspection_fields(hb)          # the individual document's own resolution
    ind = [str(r) for r in resolved.checkpoints + resolved.additional]
    assert not any("Retired check" in r for r in ind) and any("Active but empty" in r for r in ind)
    assert any("Recorded then retired" in r for r in ind)


def test_minor_checkpoint_of_another_schedule_is_still_filtered(monkeypatch, world):
    db = world["db"]
    t, eq = world["templates"]["hb"], world["equipment"]["hb"]
    ic = _field(db, t, "hb_ic", "IC only", 30)
    _checkpoint(db, eq, t, ic, "30", variant="IC")
    draft, headers, hb = _section_doc(world, monkeypatch, record=[(ic, "")])
    _t, _m, sections, *_ = PdfService()._build_minor_section_signoff_document(draft, headers, "S")
    assert not any("IC only" in str(r) for s in sections for r in s.get("rows", []))


def _tbta_world(db):
    _make_locomotive(db); _make_section(db); _make_shared_template(db)
    _leaf(db, 40, "a", "Active empty", 1)
    _leaf(db, 41, "b", "Inactive empty", 2, active=False)
    _leaf(db, 42, "c", "Inactive recorded", 3, active=False)
    _leaf(db, 43, "d", "Deleted empty", 4, active=False, deleted=True)
    _make_header(db, id=1, template_id=1, locomotive_id=1, shed_visit_id=9, workflow_stage_type="TEST_BEFORE")
    for fid, v in ((40, ""), (41, ""), (42, "7.5"), (43, None)):
        _value(db, 1, fid, v)


def test_test_before_after_pdf_uses_the_same_rule(db_session):
    _tbta_world(db_session)
    labels = [r[1] for r in _tbta(db_session)]
    assert "Active empty" in labels and "Inactive recorded" in labels
    assert "Inactive empty" not in labels and "Deleted empty" not in labels


def test_generic_major_and_other_checksheet_pdf_uses_the_same_rule(db_session):
    _tbta_world(db_session)
    header = db_session.get(ChecksheetHeader, 1)
    db_session.refresh(header)
    _t, _m, sections, *_ = PdfService(output_dir="/tmp")._build_checksheet_document(header)
    rows = [str(r) for s in sections for r in s.get("rows", [])]
    assert any("Active empty" in r for r in rows) and any("Inactive recorded" in r for r in rows)
    assert not any("Inactive empty" in r or "Deleted empty" in r for r in rows)
