"""One reading of a stored technician answer, for every consumer that shows one.

WHY THIS EXISTS
Technician-answer fields that used to be `boolean` controls are becoming `select` controls
answered "OK" / "Not OK" (migration 069). The checksheets already submitted against those fields
hold the literal string the boolean control wrote - `true` - and they are history: a submitted or
approved record is never rewritten, and a digitally signed one could not be rewritten honestly at
all. So the VALUE stays exactly as it was stored and only its PRESENTATION is normalised, here, in
one place:

    true  -> OK
    false -> Not OK

Nothing else is touched, and the mapping is SCOPED TO THE FIELD it belongs to: only a boolean
control, or the OK / Not OK list that replaced one, is read this way. That scoping matters -
"1" and "0" are perfectly good answers to a numeric reading, and rewriting those as OK / Not OK
would corrupt what the technician recorded.
"""

OK = "OK"
NOT_OK = "Not OK"

# Every spelling a boolean answer control has ever stored, lower-cased. Kept deliberately narrow:
# only values whose boolean meaning is unambiguous are mapped, and anything else is left alone.
_TRUE = frozenset({"true", "yes", "1"})
_FALSE = frozenset({"false", "no", "0"})


def field_uses_ok_not_ok(field) -> bool:
    """Whether this field is a boolean control, or the OK / Not OK list that replaced one."""
    if field is None:
        return False
    if (field.field_type or "").strip().lower() == "boolean":
        return True
    options = {o.strip().lower() for o in (field.options or "").split(",") if o.strip()}
    return {OK.lower(), NOT_OK.lower()} <= options


def display_answer(value: str | None, field=None) -> str | None:
    """The stored answer as it should be READ. Never used when writing - storage is untouched.

    `field` scopes the mapping: without it, only the unambiguous word forms are mapped, never "1"
    or "0", because those are ordinary answers to a reading.
    """
    if value is None:
        return None
    token = value.strip().lower()
    numeric_ok = field is not None and field_uses_ok_not_ok(field)
    if token in _TRUE and (numeric_ok or token != "1"):
        return OK
    if token in _FALSE and (numeric_ok or token != "0"):
        return NOT_OK
    return value


def is_legacy_boolean_answer(value: str | None) -> bool:
    """True when this stored value came from a boolean control rather than the OK / Not OK list."""
    return value is not None and value.strip().lower() in (_TRUE | _FALSE)
