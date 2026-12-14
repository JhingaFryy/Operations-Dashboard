"""Canonical field resolution for every checksheet PDF (individual, combined section, Test Before / Test After).

ONE answer to "which recorded values does this checksheet's document print, and where", shared by every PDF path
so that a combined (finalized, signed) document can never print less recorded maintenance data than the
individual one.

THE RULE: EVERY RECORDED VALUE IS ACCOUNTED FOR
A value row the technician recorded is history. It is resolved against the checksheet's OWN template and the
template field it was recorded on - never against "what the directory says today" alone:

  * header_params - the equipment-specific instance parameters printed at the top of a performa (e.g.
    PT Details S.N., PCU Details S.N.), in the template's own display order. Shown for every instance field the
    template defines, recorded or not (None prints as the existing "—"), exactly as the individual document
    always has;
  * checkpoints   - the Minor Inspection directory rows of this template, in directory order. A checkpoint is
    printed when it applies to the visit's schedule today OR when a value was recorded against it (a later
    schedule correction or deactivation must not erase what was recorded). Group headings print when they apply
    or when anything beneath them was recorded;
  * additional    - any other recorded value (a field later deactivated/deleted with no directory row, a common
    page field, ...), printed under "Additional Recorded Values" with its own label and standard - never
    dropped silently.

Nothing here reads the current state of anything outside the checksheet, its template and its directory rows;
no value is ever invented, re-ordered between equipment, or re-formatted (leading zeros, decimals, "not
available", "0" print exactly as stored - only the established boolean presentation of display_answer applies).
"""

from __future__ import annotations

import collections

from dataclasses import dataclass, field as dc_field
from typing import Any

from app.domain.answer_display import display_answer


@dataclass
class FieldRow:
    field_id: int | None
    serial: Any
    label: str
    standard: Any
    value: Any
    is_group: bool = False


@dataclass
class ResolvedFields:
    header_params: list[FieldRow] = dc_field(default_factory=list)
    checkpoints: list[FieldRow] = dc_field(default_factory=list)
    additional: list[FieldRow] = dc_field(default_factory=list)
    checkpoint_fields: list[Any] = dc_field(default_factory=list)      # for validation (non-group)

    def all_rows(self) -> list[FieldRow]:
        return [*self.header_params, *self.checkpoints, *self.additional]


def _loco_model(header):
    return getattr(getattr(header, "locomotive", None), "loco_model", None)


def field_in_scope(f, loco_model) -> bool:
    """The template field is part of the performa today: not deleted, active, and for this locomotive model."""
    applies = getattr(f, "applies_to_loco_model", None)
    return (not getattr(f, "is_deleted", False) and bool(getattr(f, "is_active", True))
            and (applies(loco_model) if applies else True))


def is_printable_value(v, loco_model) -> bool:
    """THE rule for every PDF: a value row prints when something was actually recorded on it (history survives a
    later deactivation), or when its field is still in scope (an active checkpoint prints even when empty). An
    EMPTY row on a deactivated / deleted / other-model field was never part of this performa's evidence."""
    f = getattr(v, "field", None)
    if f is None or f.field_type == "group":
        return False
    raw = v.field_value
    return (raw is not None and str(raw).strip() != "") or field_in_scope(f, loco_model)


def _recorded(header, every_row: bool = False) -> dict[int, Any]:
    """field_id -> displayed value, for every printable value row of a non-group field (see is_printable_value;
    an empty row on an in-scope field stays, as empty)."""
    out = {}
    loco_model = _loco_model(header)
    for v in getattr(header, "values", None) or []:
        if not (is_printable_value(v, loco_model) or (every_row and getattr(v, "field", None) is not None
                                                        and v.field.field_type != "group")):
            continue
        out[v.field_id] = display_answer(v.field_value, v.field)
    return out


def _value_field(header, field_id):
    return next((v.field for v in (header.values or []) if v.field_id == field_id), None)


def _ancestors(field) -> list[int]:
    out, node = [], getattr(field, "parent", None)
    while node is not None:
        out.append(node.id)
        node = getattr(node, "parent", None)
    return out


def additional_rows(header, accounted: set[int], recorded: dict[int, Any] | None = None) -> list[FieldRow]:
    """Recorded values not printed anywhere else, in (page, order) of their own field."""
    recorded = _recorded(header) if recorded is None else recorded
    rows = []
    for fid, value in recorded.items():
        if fid in accounted:
            continue
        f = _value_field(header, fid)
        standard = f.effective_standard_value() if hasattr(f, "effective_standard_value") else getattr(f, "standard_value", None)
        unit = getattr(f, "unit", None)
        if unit and standard:
            standard = f"{standard} ({unit})"
        rows.append((getattr(f, "page_number", 0) or 0, getattr(f, "display_order", 0) or 0, fid,
                     FieldRow(fid, getattr(f, "display_order", None), f.breadcrumb_label() if hasattr(f, "breadcrumb_label") else f.field_label,
                              standard or unit, value)))
    return [r for *_, r in sorted(rows, key=lambda t: (t[0], t[1], t[2]))]


def resolve_minor_inspection_fields(header, equipment=None) -> ResolvedFields:
    """Minor Inspection equipment checksheet: header parameters, checkpoints, additional recorded values."""
    equipment = equipment if equipment is not None else getattr(header, "minor_inspection_equipment", None)
    recorded = _recorded(header)
    every_row = _recorded(header, every_row=True)
    loco_model = _loco_model(header)
    out = ResolvedFields()

    instance_ids: set[int] = set()
    for mf in sorted(getattr(header.template, "minor_inspection_instance_fields", None) or [], key=lambda x: x.display_order):
        instance_ids.add(mf.template_field_id)
        label = f"{mf.source_group_label + ' ' if mf.source_group_label else ''}{mf.source_prompt}"
        # header parameters print for every instance field the template defines, as recorded (unchanged)
        out.header_params.append(FieldRow(mf.template_field_id, None, label, None, every_row.get(mf.template_field_id)))

    candidates, seen = [], set()
    for cp in (equipment.checkpoints if equipment is not None else []):
        if cp.template_id != header.template_id or cp.field is None or cp.template_field_id in seen:
            continue
        seen.add(cp.template_field_id)
        applies = (cp.is_active and header.schedule_variant in {s.schedule_variant for s in cp.schedules}
                   and field_in_scope(cp.field, loco_model))
        candidates.append((cp, applies))

    # A checkpoint prints when it applies today, or when a value was actually RECORDED on it (an empty row on a
    # checkpoint that does not apply - another schedule, deactivated - is not evidence).
    evidence = {v.field_id for v in (header.values or [])
                if v.field_value is not None and str(v.field_value).strip() != ""}
    included = {cp.template_field_id for cp, applies in candidates
                if cp.field.field_type != "group" and (applies or cp.template_field_id in evidence)}
    needed_groups = {gid for cp, _ in candidates if cp.template_field_id in included for gid in _ancestors(cp.field)}
    for cp, applies in candidates:
        if cp.field.field_type == "group":
            if cp.template_field_id in needed_groups:      # a heading with nothing beneath it is not printed
                out.checkpoints.append(FieldRow(cp.template_field_id, cp.source_serial_no or "", cp.field.field_label, "", "", True))
            continue
        if cp.template_field_id in included:
            out.checkpoints.append(FieldRow(cp.template_field_id, cp.source_serial_no or "", cp.field.field_label,
                                            cp.field.standard_value, recorded.get(cp.template_field_id)))
            out.checkpoint_fields.append(cp.field)

    # directory checkpoints are governed by the directory above: never re-printed as "additional"
    out.additional = additional_rows(header, instance_ids | included | {cp.template_field_id for cp, _ in candidates},
                                     recorded)
    return out


def resolve_checksheet_fields(header) -> ResolvedFields:
    """Every checksheet kind (used by the coverage audit and tests): Minor Inspection via the directory; any
    other checksheet prints each of its value rows (its builders already do), so all recorded values are rows."""
    if getattr(header, "minor_inspection_equipment", None) is not None:
        return resolve_minor_inspection_fields(header)
    recorded = _recorded(header)
    return ResolvedFields(checkpoints=[FieldRow(fid, None, "", None, v) for fid, v in recorded.items()])


def resolve_tb_ta_fields(reference, tb_header=None, ta_header=None) -> tuple[list[Any], list[FieldRow], list[FieldRow]]:
    """Combined Test Before / Test After: (template fields to print as paired rows, TB additional, TA additional).

    Paired rows are the reference template's active, in-scope fields PLUS any of its fields that either side
    actually recorded a value on (a field deactivated or deleted after recording keeps its recorded row).
    Values recorded on another template's fields are returned per side as additional rows."""
    loco_model = getattr(getattr(reference, "locomotive", None), "loco_model", None)
    tb_rec = _recorded(tb_header) if tb_header is not None else {}
    ta_rec = _recorded(ta_header) if ta_header is not None else {}
    recorded_ids = set(tb_rec) | set(ta_rec)
    fields = [
        f for f in (reference.template.fields if reference.template else [])
        if f.field_type != "group" and (
            f.id in recorded_ids
            or (not getattr(f, "is_deleted", False) and f.is_active and f.applies_to_loco_model(loco_model)))
    ]
    own = {f.id for f in fields}
    own_keys = {f.field_key for f in fields}

    def _extra(header, rec):
        if header is None:
            return []
        rows = [v for v in (header.values or []) if getattr(v, "field", None) and v.field.field_type != "group"]
        # a reading on another template's field is printed in the paired row when its key is unique on its side
        foreign = [v for v in rows if v.field.template_id != reference.template_id]
        keys = collections.Counter(v.field.field_key for v in foreign)
        paired = {v.field_id for v in foreign if keys[v.field.field_key] == 1 and v.field.field_key in own_keys}
        return additional_rows(header, own | paired, rec)

    return fields, _extra(tb_header, tb_rec), _extra(ta_header, ta_rec)
