"""PT-1 and PT-2 are two physical pantographs and must never collapse into one requirement.

Two collapses exist in this design and they are not the same thing:

  * WITHIN one pantograph slot, the alternative make performas (FTRTIL LX3600 / Schunk WBL 85 HR)
    collapse to ONE requirement - the loco has one pantograph in that position and it is one make,
    so filing either performa satisfies the slot.
  * BETWEEN slots, nothing collapses. PT-1 and PT-2 are separate minor_inspection_equipment rows,
    so they are separate work-list items, separate checksheet instances and separate requirements.

Migration 041 gives the two slots identical UI metadata because they are generated from one shared
performa definition (that is what keeps their rows synchronised). These tests prove that sharing a
DEFINITION never merges the two IDENTITIES.
"""

import pytest
from fastapi import HTTPException

from app.models.checksheet_header import ChecksheetHeader
from app.schemas.checksheet_header import ChecksheetStatus, ChecksheetStatusUpdate
from app.services import minor_inspection_service
from app.services.checksheet_service import change_checksheet_status, create_checksheet
from app.services.checksheet_work_service import get_checksheet_work
from tests.minor_inspection_fixtures import M1HR_JSON, load_source
from tests.test_minor_inspection_m1hr import (  # noqa: F401 - fixtures are reused deliberately
    FTRTIL,
    MINOR,
    SCHUNK,
    VISIT,
    _active_visit,
    _open_and_submit,
    _payload,
    _tpl,
    _values,
    db,
    w,
)

PT1, PT2 = "HRPT_PT_1", "HRPT_PT_2"


def _inspection_items(w, monkeypatch, variant="IB"):
    _active_visit(monkeypatch, variant)
    work = get_checksheet_work(w["db"], VISIT, w["users"]["m1"])
    return work.inspection_items


def _pantograph_items(items):
    return [i for i in items if (i.minor_inspection_equipment_code or "").startswith("HRPT_PT_")]


def _headers(w, equipment_code=None):
    q = w["db"].query(ChecksheetHeader)
    rows = q.all()
    if equipment_code is None:
        return rows
    equipment_id = w["equipment"][equipment_code].id
    return [h for h in rows if h.minor_inspection_equipment_id == equipment_id]


# ---------------------------------------------------------------------- 1. the work list -----

@pytest.mark.parametrize("variant", MINOR)
def test_both_pantograph_slots_appear_independently_in_the_work_list(w, monkeypatch, variant):
    items = _pantograph_items(_inspection_items(w, monkeypatch, variant))

    assert {i.minor_inspection_equipment_code for i in items} == {PT1, PT2}
    assert len({i.minor_inspection_equipment_id for i in items}) == 2
    # Each slot offers its two makes until one is opened; the slots never share an entry.
    by_slot = {}
    for i in items:
        by_slot.setdefault(i.minor_inspection_equipment_code, []).append(i.template_id)
    assert len(by_slot[PT1]) == 2 and len(by_slot[PT2]) == 2
    assert not set(by_slot[PT1]) & set(by_slot[PT2])


# -------------------------------------------------------- 3 & 4. independent satisfaction ----

def test_submitting_pt1_leaves_pt2_outstanding(w, monkeypatch):
    _open_and_submit(w, _tpl(w, PT1, FTRTIL), "IB")

    items = _pantograph_items(_inspection_items(w, monkeypatch, "IB"))

    # PT-1 is settled and gone from the list; PT-2 is untouched and still offers both makes.
    assert {i.minor_inspection_equipment_code for i in items} == {PT2}
    assert len(items) == 2
    assert _headers(w, PT1) and not _headers(w, PT2)


def test_submitting_pt2_does_not_alter_pt1(w, monkeypatch):
    pt1 = _open_and_submit(w, _tpl(w, PT1, SCHUNK), "IB")
    before = {(h.id, h.status, h.template_id, h.minor_inspection_equipment_id) for h in _headers(w, PT1)}

    _open_and_submit(w, _tpl(w, PT2, FTRTIL), "IB")

    w["db"].expire_all()
    assert {(h.id, h.status, h.template_id, h.minor_inspection_equipment_id)
            for h in _headers(w, PT1)} == before
    assert len(_headers(w, PT1)) == 1 and len(_headers(w, PT2)) == 1
    assert _headers(w, PT1)[0].id != _headers(w, PT2)[0].id
    assert w["db"].get(ChecksheetHeader, pt1["id"]).status == ChecksheetStatus.SUBMITTED.value


def test_each_slot_is_independently_creatable_and_submittable(w, monkeypatch):
    """Neither order nor make of one slot constrains the other."""
    for code, performa in ((PT2, SCHUNK), (PT1, FTRTIL)):
        created = _open_and_submit(w, _tpl(w, code, performa), "IC")
        assert created["id"]

    assert len(_pantograph_items(_inspection_items(w, monkeypatch, "IC"))) == 0
    assert {h.minor_inspection_equipment_id for h in _headers(w)} == {
        w["equipment"][PT1].id, w["equipment"][PT2].id}


# ------------------------------------------------------ 6. the two collapses, kept apart -----

def test_alternative_makes_collapse_within_a_slot(w, monkeypatch):
    """One pantograph, one make: filing FTRTIL closes the slot, so Schunk is refused for it."""
    _open_and_submit(w, _tpl(w, PT1, FTRTIL), "IB")

    with pytest.raises(HTTPException) as exc:
        create_checksheet(w["db"], _payload(w, _tpl(w, PT1, SCHUNK), "IB"), w["users"]["m1"])

    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "CHECKSHEET_ALREADY_EXISTS"


def test_the_two_slots_never_collapse_into_one(w, monkeypatch):
    """The same make on the OTHER slot is always allowed - that is a different pantograph."""
    _open_and_submit(w, _tpl(w, PT1, FTRTIL), "IB")

    created = create_checksheet(w["db"], _payload(w, _tpl(w, PT2, FTRTIL), "IB"), w["users"]["m1"])

    assert created["id"]
    assert len(_headers(w, PT1)) == 1 and len(_headers(w, PT2)) == 1


def test_the_slots_are_two_directory_equipment_records(w):
    pt1, pt2 = w["equipment"][PT1], w["equipment"][PT2]

    assert pt1.id != pt2.id
    assert (pt1.source_code, pt2.source_code) == (PT1, PT2)
    assert (pt1.name, pt2.name) == ("HR Pantograph PT-1", "HR Pantograph PT-2")
    assert pt1.display_order != pt2.display_order


# ------------------------------------------- 5. one shared definition, two synchronised slots --

@pytest.mark.parametrize("performa", [FTRTIL, SCHUNK])
def test_both_slots_carry_byte_identical_rows_for_the_same_make(w, performa):
    def rows(code):
        tpl = _tpl(w, code, performa)
        out = []
        for cp in minor_inspection_service.all_checkpoints(w["db"], tpl.id):
            f = cp.field
            out.append((cp.display_order, cp.source_serial_no, cp.source_schedule_label, cp.source_page,
                        f.field_label, f.field_type, f.options, f.required, f.standard_value))
        return out

    assert rows(PT1) == rows(PT2)
    assert rows(PT1)                                   # and they are not trivially empty
    assert _tpl(w, PT1, performa).id != _tpl(w, PT2, performa).id


@pytest.mark.parametrize("performa", [FTRTIL, SCHUNK])
def test_the_shared_definition_gives_both_slots_the_same_ui_metadata(w, performa):
    """Migration 041's approved consequence: a control chosen for one slot's row applies to the
    other slot's identical row, because both are generated from one performa definition."""
    data = load_source(M1HR_JSON)
    pt1 = next(e for e in data["equipment"] if e["code"] == PT1)
    pt2 = next(e for e in data["equipment"] if e["code"] == PT2)
    key = [k for k in pt1["performa_refs"] if k == performa][0]

    assert key in pt2["performa_refs"]                 # the very same definition, not a copy
    ui_rows = lambda e: [c.get("ui") for p in e["performas"] if p["key"] == performa
                         for c in p["checkpoints"]]
    assert ui_rows(pt1) == ui_rows(pt2)

    seeded = [(f.field_type, f.options) for f in
              sorted(w["templates_by_performa"][PT1][performa].fields, key=lambda f: f.display_order)]
    other = [(f.field_type, f.options) for f in
             sorted(w["templates_by_performa"][PT2][performa].fields, key=lambda f: f.display_order)]
    assert seeded == other


def test_sharing_a_definition_does_not_share_a_requirement_identity(w):
    """The seam that matters: one definition, two equipment ids -> two requirement identities."""
    templates = [_tpl(w, PT1, FTRTIL), _tpl(w, PT1, SCHUNK), _tpl(w, PT2, FTRTIL), _tpl(w, PT2, SCHUNK)]

    identities = {minor_inspection_service.get_equipment_for_template(w["db"], t).id for t in templates}

    assert len(identities) == 2                        # four templates, two pantographs
    assert identities == {w["equipment"][PT1].id, w["equipment"][PT2].id}
