"""Where a checkpoint sits in its template - decided by the backend, never by the Admin's arithmetic.

THE PROBLEM THIS SOLVES
A template can carry 300 checkpoints. Inserting one at position 7 used to mean an Admin editing
display_order on positions 7 through 300 by hand, one field at a time. Position is now expressed as
an INTENT - "before this field", "after that one", "to the top" - and this module computes the final
numbering.

THE AUTHORITATIVE ORDER is template_fields.display_order. It is what every runtime consumer sorts
by (the Android form, the Dashboard, the PDF), and after any operation here it is a contiguous
1..N per template.

TWO MIRRORS EXIST AND ONLY ONE FOLLOWS
  * minor_inspection_checkpoint.display_order mirrors the runtime position of a checkpoint and is
    kept in step. It carries UNIQUE (template_id, display_order), which is why every write here is
    two-phase (see _renumber).
  * minor_inspection_instance_field.display_order is NOT a runtime position. It is the instance
    metadata's own 1..n sequence (the seed writes `display_order - 1000` into the field, so metadata
    always sorts ahead of checkpoints); renumbering it from a checkpoint move would corrupt it. It
    is deliberately left alone.
  * minor_inspection_checkpoint.source_serial_no ("1.1", "9.4") is PROVENANCE - what the paper
    performa printed. It is never renumbered by a move; a checkpoint keeps its printed serial
    wherever an Admin puts it.
"""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.minor_inspection import MinorInspectionCheckpoint
from app.models.template_field import TemplateField

# The parking range used while a renumber is in flight. It must be POSITIVE: both mirrors carry
# CHECK (display_order > 0), so a negative staging value is refused outright. Far above any real
# template (the largest in production has a few hundred rows), so it cannot collide with a live row.
_STAGING_OFFSET = 1_000_000


def _error(status_code: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message, **extra})


def ordered_fields(db: Session, template_id: int) -> list[TemplateField]:
    """Every field of the template in runtime order, archived ones excluded.

    Deactivated fields ARE included: they keep their place so that reactivating one puts it back
    where it was, rather than at the end.
    """
    return (
        db.query(TemplateField)
        .filter(TemplateField.template_id == template_id,
                TemplateField.is_deleted.isnot(True))
        .order_by(TemplateField.display_order.asc(), TemplateField.id.asc())
        .all()
    )


def _renumber(db: Session, template_id: int, ordered: list[TemplateField]) -> None:
    """Assign 1..N in the given order, in two phases so no unique index is ever transiently violated.

    minor_inspection_checkpoint has UNIQUE (template_id, display_order): moving field 7 to 8 while 8
    still exists would collide. Phase one parks every affected row in a negative range nothing else
    occupies; phase two writes the final contiguous numbers.
    """
    checkpoints = {
        cp.template_field_id: cp
        for cp in db.query(MinorInspectionCheckpoint)
        .filter(MinorInspectionCheckpoint.template_id == template_id).all()
    }

    # Checkpoints of fields NOT being renumbered (archived fields, history of a revised field) keep their
    # display_order untouched - historical checksheets still render through them. Active checkpoints are
    # numbered in field order using only the positions those rows do not hold, so the unique index can
    # never be hit (it was: an archived field's checkpoint at 1 made every later add/reorder fail 500).
    ordered_ids = {f.id for f in ordered}
    reserved = {cp.display_order for fid, cp in checkpoints.items() if fid not in ordered_ids}

    def free_positions():
        n = 0
        while True:
            n += 1
            if n not in reserved:
                yield n

    for index, field in enumerate(ordered, start=1):
        field.display_order = _STAGING_OFFSET + index
        checkpoint = checkpoints.get(field.id)
        if checkpoint is not None:
            checkpoint.display_order = _STAGING_OFFSET + index
    db.flush()

    positions = free_positions()
    for index, field in enumerate(ordered, start=1):
        field.display_order = index
        checkpoint = checkpoints.get(field.id)
        if checkpoint is not None:
            checkpoint.display_order = next(positions)
    db.flush()


def normalize(db: Session, template_id: int) -> list[TemplateField]:
    """Make the template's order contiguous 1..N without changing anyone's relative position."""
    ordered = ordered_fields(db, template_id)
    _renumber(db, template_id, ordered)
    return ordered


def _resolve_anchor(ordered: list[TemplateField], template_id: int,
                    before_field_id: int | None, after_field_id: int | None) -> int:
    """The index in `ordered` at which the moving field must land."""
    if before_field_id is not None and after_field_id is not None:
        raise _error(status.HTTP_400_BAD_REQUEST, "AMBIGUOUS_POSITION",
                     "Give either before_field_id or after_field_id, not both.")
    anchor_id = before_field_id if before_field_id is not None else after_field_id
    if anchor_id is None:
        raise _error(status.HTTP_400_BAD_REQUEST, "POSITION_REQUIRED",
                     "A position is required: before_field_id, after_field_id, or to_top/to_bottom.")
    for index, field in enumerate(ordered):
        if field.id == anchor_id:
            return index if before_field_id is not None else index + 1
    raise _error(status.HTTP_400_BAD_REQUEST, "FIELD_NOT_IN_TEMPLATE",
                 "The field to position against does not belong to this template.",
                 field_id=anchor_id, template_id=template_id)


def _group_block(ordered: list[TemplateField], field: TemplateField) -> list[TemplateField]:
    """A field and, when it is a heading, the children that must travel with it.

    A group heading owns the rows under it: moving the heading alone would leave its children
    stranded under whatever heading happened to follow. Children keep their order within the block.
    """
    if (field.field_type or "").strip().lower() != "group":
        return [field]
    children = [f for f in ordered if f.parent_field_id == field.id]
    return [field, *children]


def move_field(db: Session, template_id: int, field_id: int, *,
               before_field_id: int | None = None, after_field_id: int | None = None,
               to_top: bool = False, to_bottom: bool = False) -> list[TemplateField]:
    """Move one field (with its children, if it is a heading) to a new position.

    A child may only be positioned against a sibling of its own group: a row that belongs under a
    heading cannot be dropped somewhere that would silently detach it from its parent. Moving it
    OUT of a group is a parent change, which is a different, explicit operation.
    """
    ordered = ordered_fields(db, template_id)
    moving = next((f for f in ordered if f.id == field_id), None)
    if moving is None:
        raise _error(status.HTTP_404_NOT_FOUND, "FIELD_NOT_IN_TEMPLATE",
                     "That field does not belong to this template.",
                     field_id=field_id, template_id=template_id)

    block = _group_block(ordered, moving)
    block_ids = {f.id for f in block}
    rest = [f for f in ordered if f.id not in block_ids]

    if to_top and to_bottom:
        raise _error(status.HTTP_400_BAD_REQUEST, "AMBIGUOUS_POSITION",
                     "Give either to_top or to_bottom, not both.")
    if to_top:
        target = 0
    elif to_bottom:
        target = len(rest)
    else:
        anchor_id = before_field_id if before_field_id is not None else after_field_id
        if anchor_id in block_ids:
            raise _error(status.HTTP_400_BAD_REQUEST, "INVALID_POSITION",
                         "A field cannot be positioned against itself or against its own children.")
        _assert_same_parent(ordered, moving, anchor_id)
        anchor_index = _resolve_anchor(ordered, template_id, before_field_id, after_field_id)
        # The index is computed against the full list; convert it to an index in `rest`.
        target = sum(1 for f in ordered[:anchor_index] if f.id not in block_ids)

    reordered = rest[:target] + block + rest[target:]
    _renumber(db, template_id, reordered)
    return reordered


def _assert_same_parent(ordered: list[TemplateField], moving: TemplateField,
                        anchor_id: int | None) -> None:
    anchor = next((f for f in ordered if f.id == anchor_id), None)
    if anchor is None:
        return  # reported by _resolve_anchor with the proper code
    if moving.parent_field_id != anchor.parent_field_id:
        raise _error(status.HTTP_400_BAD_REQUEST, "CROSS_GROUP_MOVE",
                     "A field can only be moved among the rows of its own heading. To move it to a "
                     "different heading, change its parent first.",
                     field_id=moving.id, anchor_field_id=anchor.id)


def place_new_field(db: Session, template_id: int, field: TemplateField, *,
                    before_field_id: int | None = None,
                    after_field_id: int | None = None) -> None:
    """Give a newly created field its position. No anchor means "at the end", as before."""
    ordered = [f for f in ordered_fields(db, template_id) if f.id != field.id]
    if before_field_id is None and after_field_id is None:
        field.display_order = len(ordered) + 1
        _renumber(db, template_id, [*ordered, field])
        return
    index = _resolve_anchor(ordered, template_id, before_field_id, after_field_id)
    _renumber(db, template_id, [*ordered[:index], field, *ordered[index:]])


def reorder(db: Session, template_id: int, field_ids: list[int]) -> list[TemplateField]:
    """Apply a complete new order. Every field of the template must appear exactly once."""
    ordered = ordered_fields(db, template_id)
    known = {f.id: f for f in ordered}
    if len(set(field_ids)) != len(field_ids):
        raise _error(status.HTTP_400_BAD_REQUEST, "DUPLICATE_FIELD_IDS",
                     "The same field appears more than once in the requested order.")
    unknown = sorted(set(field_ids) - set(known))
    if unknown:
        raise _error(status.HTTP_400_BAD_REQUEST, "FIELD_NOT_IN_TEMPLATE",
                     "The requested order names fields that do not belong to this template.",
                     field_ids=unknown, template_id=template_id)
    missing = sorted(set(known) - set(field_ids))
    if missing:
        raise _error(status.HTTP_400_BAD_REQUEST, "INCOMPLETE_FIELD_ORDER",
                     "A full reorder must list every field of the template exactly once.",
                     missing_field_ids=missing, template_id=template_id)
    _assert_children_follow_parents([known[i] for i in field_ids])
    reordered = [known[i] for i in field_ids]
    _renumber(db, template_id, reordered)
    return reordered


def _assert_children_follow_parents(ordered: list[TemplateField]) -> None:
    """A child must still sit after its heading, and under no other heading in between."""
    position = {f.id: index for index, f in enumerate(ordered)}
    for field in ordered:
        parent_id = field.parent_field_id
        if parent_id is None or parent_id not in position:
            continue
        if position[parent_id] > position[field.id]:
            raise _error(status.HTTP_400_BAD_REQUEST, "CHILD_BEFORE_PARENT",
                         "A row cannot be placed above the heading it belongs to.",
                         field_id=field.id, parent_field_id=parent_id)
