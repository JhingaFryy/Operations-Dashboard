"""Checkpoint position is a backend concern.

An Admin inserting a checkpoint at position 7 of a 100-row template must not have to renumber 8..100
by hand. Position is expressed as an intent - before / after / top / bottom, or a complete drag-and-
drop order - and the backend computes every display_order.

Two mirrors carry an order alongside template_fields, and exactly one of them follows:
minor_inspection_checkpoint (UNIQUE (template_id, display_order), so every write is two-phase), and
minor_inspection_instance_field, whose display_order is its own metadata sequence and must not move.
Printed source serials ("1.1", "9.4") are provenance and are never renumbered.
"""

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.base import Base
from app.models.checksheet_template import ChecksheetTemplate
from app.models.minor_inspection import MinorInspectionCheckpoint, MinorInspectionEquipment
from app.models.section import Section
from app.models.template_field import TemplateField
from app.models.user_session import UserSession  # noqa: F401 - mapper registration
from app.services import template_field_ordering as ordering

TEMPLATE = 500
SIZE = 100


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def big_template(db):
    """A 100-checkpoint Minor template, with the checkpoint mirror populated like production."""
    db.add(Section(id=12, name="M7-HR"))
    db.add(MinorInspectionEquipment(id=1, section_id=12, technology="3_PHASE", source_code="PNEUMATIC",
                                    source_code_is_printed=True, name="Pneumatic", display_order=1,
                                    is_active=True))
    db.add(ChecksheetTemplate(id=TEMPLATE, template_code="MINSP-TEST", version=1, section_id=12,
                              technology="3_PHASE", template_name="Big", is_active=True,
                              minor_inspection_equipment_id=1))
    db.commit()
    for i in range(1, SIZE + 1):
        db.add(TemplateField(id=i, template_id=TEMPLATE, field_key=f"cp_{i:03d}",
                             field_label=f"Checkpoint {i}", field_type="text", display_order=i,
                             required=True, is_active=True, page_number=1))
    db.commit()
    for i in range(1, SIZE + 1):
        db.add(MinorInspectionCheckpoint(id=i, minor_inspection_equipment_id=1, template_id=TEMPLATE,
                                         template_field_id=i, source_serial_no=str(i),
                                         display_order=i, is_active=True))
    db.commit()
    return db


def _orders(db):
    return [(f.id, f.display_order) for f in ordering.ordered_fields(db, TEMPLATE)]


def _ids(db):
    return [f.id for f in ordering.ordered_fields(db, TEMPLATE)]


def _assert_contiguous(db, expected_count):
    orders = [o for _id, o in _orders(db)]
    assert orders == list(range(1, expected_count + 1)), "display_order must be contiguous 1..N"


def _mirror(db):
    return {cp.template_field_id: cp.display_order
            for cp in db.query(MinorInspectionCheckpoint)
            .filter(MinorInspectionCheckpoint.template_id == TEMPLATE).all()}


# ======================================================================= insertion without renumber ==

def test_a_new_checkpoint_lands_at_position_7_and_the_backend_renumbers(big_template):
    db = big_template
    before_ids = _ids(db)
    new = TemplateField(id=9001, template_id=TEMPLATE, field_key="cp_new", field_label="Inserted",
                        field_type="text", display_order=0, required=True, is_active=True, page_number=1)
    db.add(new)
    db.flush()

    ordering.place_new_field(db, TEMPLATE, new, before_field_id=7)
    db.commit()

    ids = _ids(db)
    assert ids[6] == 9001, "the new checkpoint is at position 7"
    _assert_contiguous(db, SIZE + 1)
    # Every pre-existing field keeps its identity and its relative order.
    assert [i for i in ids if i != 9001] == before_ids
    assert db.get(TemplateField, 9001).display_order == 7
    assert db.get(TemplateField, 7).display_order == 8


def test_insert_after_a_field(big_template):
    db = big_template
    new = TemplateField(id=9002, template_id=TEMPLATE, field_key="cp_new2", field_label="After 7",
                        field_type="text", display_order=0, required=True, is_active=True, page_number=1)
    db.add(new); db.flush()
    ordering.place_new_field(db, TEMPLATE, new, after_field_id=7)
    db.commit()
    assert _ids(db)[7] == 9002
    _assert_contiguous(db, SIZE + 1)


def test_a_new_field_with_no_anchor_goes_to_the_end(big_template):
    db = big_template
    new = TemplateField(id=9003, template_id=TEMPLATE, field_key="cp_new3", field_label="Last",
                        field_type="text", display_order=0, required=True, is_active=True, page_number=1)
    db.add(new); db.flush()
    ordering.place_new_field(db, TEMPLATE, new)
    db.commit()
    assert _ids(db)[-1] == 9003
    _assert_contiguous(db, SIZE + 1)


# ==================================================================================== moving around ==

@pytest.mark.parametrize("field_id,kwargs,expected_index", [
    (100, {"to_top": True}, 0),
    (1, {"to_bottom": True}, SIZE - 1),
    (50, {"before_field_id": 7}, 6),
    (50, {"after_field_id": 7}, 7),
])
def test_moves(big_template, field_id, kwargs, expected_index):
    db = big_template
    ordering.move_field(db, TEMPLATE, field_id, **kwargs)
    db.commit()
    assert _ids(db)[expected_index] == field_id
    _assert_contiguous(db, SIZE)


def test_repeated_moves_stay_consistent(big_template):
    db = big_template
    for _ in range(5):
        ordering.move_field(db, TEMPLATE, 100, to_top=True)
        ordering.move_field(db, TEMPLATE, 1, to_bottom=True)
        db.commit()
    _assert_contiguous(db, SIZE)
    assert len(set(_ids(db))) == SIZE


def test_the_checkpoint_mirror_follows_and_never_collides(big_template):
    """minor_inspection_checkpoint carries UNIQUE (template_id, display_order): a naive 7->8 shift
    would violate it mid-update. The two-phase renumber is what makes this pass."""
    db = big_template
    ordering.move_field(db, TEMPLATE, 100, before_field_id=1)
    db.commit()

    mirror = _mirror(db)
    for field in ordering.ordered_fields(db, TEMPLATE):
        assert mirror[field.id] == field.display_order, "the mirror tracks the runtime order"
    assert sorted(mirror.values()) == list(range(1, SIZE + 1))


def test_printed_source_serials_are_never_renumbered(big_template):
    db = big_template
    before = {cp.template_field_id: cp.source_serial_no
              for cp in db.query(MinorInspectionCheckpoint).all()}
    ordering.move_field(db, TEMPLATE, 50, to_top=True)
    ordering.reorder(db, TEMPLATE, list(reversed(_ids(db))))
    db.commit()
    after = {cp.template_field_id: cp.source_serial_no
             for cp in db.query(MinorInspectionCheckpoint).all()}
    assert after == before, "a printed serial belongs to the paper performa, not to the position"


# ================================================================================= the full reorder ==

def test_a_complete_reorder_is_applied(big_template):
    db = big_template
    new_order = list(reversed(_ids(db)))
    ordering.reorder(db, TEMPLATE, new_order)
    db.commit()
    assert _ids(db) == new_order
    _assert_contiguous(db, SIZE)


@pytest.mark.parametrize("field_ids,code", [
    ([1, 1] + list(range(2, SIZE + 1)), "DUPLICATE_FIELD_IDS"),
    (list(range(1, SIZE)), "INCOMPLETE_FIELD_ORDER"),
    (list(range(1, SIZE + 1)) + [99999], "FIELD_NOT_IN_TEMPLATE"),
])
def test_a_bad_reorder_is_refused(big_template, field_ids, code):
    db = big_template
    before = _orders(db)
    with pytest.raises(HTTPException) as exc:
        ordering.reorder(db, TEMPLATE, field_ids)
    assert exc.value.detail["code"] == code
    db.rollback()
    assert _orders(db) == before, "a refused reorder changes nothing"


def test_moving_a_field_of_another_template_is_refused(big_template):
    db = big_template
    with pytest.raises(HTTPException) as exc:
        ordering.move_field(db, TEMPLATE, 99999, to_top=True)
    assert exc.value.status_code == 404


def test_positioning_against_a_foreign_field_is_refused(big_template):
    db = big_template
    with pytest.raises(HTTPException) as exc:
        ordering.move_field(db, TEMPLATE, 5, before_field_id=99999)
    assert exc.value.detail["code"] == "FIELD_NOT_IN_TEMPLATE"


def test_a_field_cannot_be_positioned_against_itself(big_template):
    db = big_template
    with pytest.raises(HTTPException) as exc:
        ordering.move_field(db, TEMPLATE, 5, before_field_id=5)
    assert exc.value.detail["code"] == "INVALID_POSITION"


def test_a_position_is_required(big_template):
    db = big_template
    with pytest.raises(HTTPException) as exc:
        ordering.move_field(db, TEMPLATE, 5)
    assert exc.value.detail["code"] == "POSITION_REQUIRED"


# ================================================================== group headings and their rows ==

@pytest.fixture()
def grouped_template(db):
    """Heading G1 (rows a, b), heading G2 (rows c, d), and one ungrouped row."""
    db.add(Section(id=12, name="M7-HR"))
    db.add(ChecksheetTemplate(id=TEMPLATE, template_code="GRP-TEST", version=1, section_id=12,
                              technology="3_PHASE", template_name="Grouped", is_active=True))
    db.commit()
    rows = [(1, "G1", "group", None), (2, "a", "text", 1), (3, "b", "text", 1),
            (4, "G2", "group", None), (5, "c", "text", 4), (6, "d", "text", 4),
            (7, "loose", "text", None)]
    for order, (fid, key, ftype, parent) in enumerate(rows, start=1):
        db.add(TemplateField(id=fid, template_id=TEMPLATE, field_key=key, field_label=key,
                             field_type=ftype, display_order=order, required=ftype != "group",
                             is_active=True, page_number=1, parent_field_id=parent))
    db.commit()
    return db


def test_moving_a_heading_takes_its_rows_with_it(grouped_template):
    db = grouped_template
    ordering.move_field(db, TEMPLATE, 1, to_bottom=True)   # G1 to the end
    db.commit()
    assert _ids(db) == [4, 5, 6, 7, 1, 2, 3], "the heading and its two rows travel together"
    _assert_contiguous(db, 7)


def test_a_row_moves_within_its_own_heading(grouped_template):
    db = grouped_template
    ordering.move_field(db, TEMPLATE, 3, before_field_id=2)   # b before a
    db.commit()
    assert _ids(db) == [1, 3, 2, 4, 5, 6, 7]


def test_a_row_may_not_be_moved_under_a_different_heading(grouped_template):
    """Moving between headings is a parent change, not a position change - it must be explicit."""
    db = grouped_template
    with pytest.raises(HTTPException) as exc:
        ordering.move_field(db, TEMPLATE, 2, before_field_id=5)   # a -> into G2
    assert exc.value.detail["code"] == "CROSS_GROUP_MOVE"
    db.rollback()
    assert _ids(db) == [1, 2, 3, 4, 5, 6, 7]


def test_a_heading_cannot_be_positioned_against_its_own_child(grouped_template):
    db = grouped_template
    with pytest.raises(HTTPException) as exc:
        ordering.move_field(db, TEMPLATE, 1, after_field_id=2)
    assert exc.value.detail["code"] == "INVALID_POSITION"


def test_a_full_reorder_refuses_to_lift_a_row_above_its_heading(grouped_template):
    db = grouped_template
    with pytest.raises(HTTPException) as exc:
        ordering.reorder(db, TEMPLATE, [2, 1, 3, 4, 5, 6, 7])
    assert exc.value.detail["code"] == "CHILD_BEFORE_PARENT"


def test_inserting_into_a_group(grouped_template):
    db = grouped_template
    new = TemplateField(id=99, template_id=TEMPLATE, field_key="a2", field_label="a2",
                        field_type="text", display_order=0, required=True, is_active=True,
                        page_number=1, parent_field_id=1)
    db.add(new); db.flush()
    ordering.place_new_field(db, TEMPLATE, new, after_field_id=2)
    db.commit()
    assert _ids(db) == [1, 2, 99, 3, 4, 5, 6, 7]


def test_an_inactive_field_keeps_its_place(grouped_template):
    """Deactivating is not deleting: the row stays where it was so reactivating restores it."""
    db = grouped_template
    db.get(TemplateField, 3).is_active = False
    db.commit()
    ordering.normalize(db, TEMPLATE)
    db.commit()
    assert _ids(db) == [1, 2, 3, 4, 5, 6, 7]


# ================================================== anchored creation through the create endpoint ==

def _create(db, **overrides):
    """create_field() as the Dashboard calls it, with an anchor instead of a typed position."""
    from app.schemas.template_field import TemplateFieldCreate
    from app.services.template_field_service import create_field

    # A manual Minor checkpoint must name the runtime schedule it renders on - unrelated to
    # position, but required by create_field for a Minor Inspection template.
    payload = dict(template_id=TEMPLATE, field_key="cp_new", field_label="Inserted",
                   field_type="text", required=True, page_number=1, schedule_label="IA/IB/IC")
    payload.update(overrides)
    return create_field(db, TemplateFieldCreate(**payload))


def test_add_before_position_7_of_a_100_field_template(big_template):
    """The original use case: choose checkpoint 7, Add Before, and nothing is renumbered by hand."""
    db = big_template
    before_ids = _ids(db)

    created = _create(db, insert_before_field_id=7)

    ids = _ids(db)
    assert ids[6] == created.id, "the new checkpoint is position 7"
    assert created.display_order == 7
    assert db.get(TemplateField, 7).display_order == 8, "old 7 became 8"
    assert db.get(TemplateField, 100).display_order == 101, "old 100 became 101"
    _assert_contiguous(db, SIZE + 1)
    assert [i for i in ids if i != created.id] == before_ids, "no existing field changed identity"


def test_add_after(big_template):
    db = big_template
    created = _create(db, insert_after_field_id=7, field_key="cp_after")
    assert _ids(db)[7] == created.id
    assert created.display_order == 8
    _assert_contiguous(db, SIZE + 1)


def test_add_to_top_and_bottom(big_template):
    """The Dashboard's Add to Top / Add to Bottom are the same anchored call against the edges."""
    db = big_template
    top = _create(db, insert_before_field_id=_ids(db)[0], field_key="cp_top")
    assert _ids(db)[0] == top.id and top.display_order == 1
    bottom = _create(db, insert_after_field_id=_ids(db)[-1], field_key="cp_bottom")
    assert _ids(db)[-1] == bottom.id
    _assert_contiguous(db, SIZE + 2)


def test_creation_without_an_anchor_appends(big_template):
    db = big_template
    created = _create(db, field_key="cp_end")
    assert _ids(db)[-1] == created.id
    assert created.display_order == SIZE + 1
    _assert_contiguous(db, SIZE + 1)


def test_anchored_creation_keeps_the_mirror_and_serials_intact(big_template):
    db = big_template
    serials_before = {cp.template_field_id: cp.source_serial_no
                      for cp in db.query(MinorInspectionCheckpoint).all()}

    _create(db, insert_before_field_id=7, field_key="cp_mirror")

    mirror = _mirror(db)
    for field in ordering.ordered_fields(db, TEMPLATE):
        if field.id in mirror:
            assert mirror[field.id] == field.display_order
    serials_after = {cp.template_field_id: cp.source_serial_no
                     for cp in db.query(MinorInspectionCheckpoint).all()}
    assert {k: v for k, v in serials_after.items() if k in serials_before} == serials_before


def test_an_anchor_outside_the_template_is_refused(big_template):
    db = big_template
    before = _orders(db)
    with pytest.raises(HTTPException) as exc:
        _create(db, insert_before_field_id=99999, field_key="cp_bad")
    assert exc.value.detail["code"] == "FIELD_NOT_IN_TEMPLATE"
    db.rollback()
    assert _orders(db) == before


# ============================================ archived field's checkpoint holds a position (prod 2026-11-28) ==

def test_archived_fields_checkpoint_keeps_its_position_and_adding_a_field_does_not_collide(big_template):
    """Production defect: field 1 was archived but its checkpoint still held display_order 1. Every add /
    reorder renumbered the active checkpoints 1..N and hit uq_minor_inspection_checkpoint_order (HTTP 500).
    The archived row must stay exactly where it is (historical checksheets render through it)."""
    db = big_template
    db.get(TemplateField, 1).is_deleted = True
    db.get(MinorInspectionCheckpoint, 1).is_active = False
    db.commit()
    new = TemplateField(id=9002, template_id=TEMPLATE, field_key="cp_new2", field_label="Added",
                        field_type="text", display_order=0, required=True, is_active=True, page_number=1)
    db.add(new)
    db.flush()
    db.add(MinorInspectionCheckpoint(id=9002, minor_inspection_equipment_id=1, template_id=TEMPLATE,
                                     template_field_id=9002, display_order=SIZE + 1, is_active=True))
    db.flush()

    ordering.place_new_field(db, TEMPLATE, new, before_field_id=2)
    db.commit()

    mirror = _mirror(db)
    assert mirror[1] == 1, "the archived field's checkpoint is untouched"
    active = [mirror[i] for i in _ids(db)]
    assert len(set(active)) == len(active) and active == sorted(active) and 1 not in active
    assert _ids(db)[0] == 9002
    _assert_contiguous(db, SIZE)          # fields: 99 active + the new one, contiguous 1..N
