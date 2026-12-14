"""Historical-visibility hotfix: a Shed-Out (CLOSED) visit's checksheets are read-only for every BL writer, while
section signing (and so post-Shed-Out signing) and document access are untouched."""

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.schemas.checksheet_header import ChecksheetFieldValue, ChecksheetHeaderUpdate, ChecksheetStatusUpdate
from app.services import checksheet_service as svc
from app.services import visit_scope_lock
from tests.test_minor_inspection_section_signoff import (  # noqa: F401
    VISIT_ID, _adopt, _approve_all, _checksheet, _freeze, _sign, db, world,
)


def _visit_status(db, status):
    db.execute(text("CREATE TABLE IF NOT EXISTS shed_visits (id INTEGER PRIMARY KEY, status TEXT)"))
    db.execute(text("DELETE FROM shed_visits WHERE id = :v"), {"v": VISIT_ID})
    db.execute(text("INSERT INTO shed_visits (id, status) VALUES (:v, :s)"), {"v": VISIT_ID, "s": status})
    db.commit()


def _refused(fn):
    with pytest.raises(HTTPException) as exc:
        fn()
    assert exc.value.status_code == 409 and exc.value.detail["code"] == visit_scope_lock.CLOSED_VISIT_READ_ONLY


def test_every_writer_is_refused_on_a_closed_visit(world):
    db = world["db"]
    header = _checksheet(world, "hb", status="SUBMITTED")
    _visit_status(db, "CLOSED")
    sup, tech = world["supervisor"], world.get("technician") or world["supervisor"]
    _refused(lambda: svc.change_checksheet_status(db, header.id, ChecksheetStatusUpdate(status="UNDER_REVIEW"), sup))
    _refused(lambda: svc.change_checksheet_status(db, header.id, ChecksheetStatusUpdate(status="APPROVED"), sup))
    _refused(lambda: svc.change_checksheet_status(db, header.id, ChecksheetStatusUpdate(status="REJECTED", rejection_reason="late edit attempt"), sup))
    _refused(lambda: svc.update_checksheet(db, header.id, ChecksheetHeaderUpdate(values=[]), tech))
    _refused(lambda: svc.delete_checksheet(db, header.id, sup))
    db.rollback()
    assert db.get(type(header), header.id).status == "SUBMITTED"


def test_open_visit_writers_are_unchanged(world):
    db = world["db"]
    header = _checksheet(world, "hb", status="SUBMITTED")
    _visit_status(db, "IN_SHED")
    visit_scope_lock.refuse_closed_visit_write(db, VISIT_ID)          # no refusal
    svc.change_checksheet_status(db, header.id, ChecksheetStatusUpdate(status="UNDER_REVIEW"), world["supervisor"])
    assert db.get(type(header), header.id).status == "UNDER_REVIEW"


def test_section_signing_still_works_after_shed_out(world, monkeypatch):
    _freeze(monkeypatch, world)
    _adopt(world["db"])
    _approve_all(world, ("hb", "sb"))
    _visit_status(world["db"], "CLOSED")
    signoff = _sign(world, monkeypatch)
    assert signoff.status == "SIGNED" and signoff.signed_at is not None
