"""Single source of truth for the shed-visit schedule domain THIS backend (checksheet-work
resolution) understands: which (schedule_family, schedule_variant) pairs are legal, without
touching either of the two MINOR-only vocabularies this project already has:

  * app/schemas/checksheet_header.py's VALID_SCHEDULE_FAMILIES/VALID_SCHEDULE_VARIANTS, which
    gate ChecksheetHeaderCreate's own "legacy vs integrated" request validation.
  * app/models/checksheet_template_applicability.py's identically-named tuples, which back the
    checksheet_template_applicability table's CHECK constraints (chk_applicability_schedule_family
    IN ('MINOR'), chk_applicability_schedule_variant IN ('IA','IB','IC')) - that table and its DB
    CHECK are the Minor applicability model specifically and MUST stay MINOR-only; Major (see
    below) is resolved through an entirely different path (section_equipment_map +
    checksheet_templates.equipment_id/technology/maintenance_type - the "legacy model") and never
    gets a row there.

Both of those tuples are correct and unchanged for what they gate. This module exists because
GET /shed-visits/{id}/checksheet-work (app/services/checksheet_work_service.py) needs a THIRD,
family-aware notion of validity - "is (family, variant) a pair this endpoint has ANY resolution
path for" - that widening either MINOR-only tuple above to include MAJOR/IOH/TOH would have
broken (both are read by Minor-specific validators that must never accept a Major value).

Conceptually mirrors Operations Dashboard's own app/domain/schedule.py SCHEDULE_MATRIX (a
read-only reference for consistency - that project's file was not modified, and this one does not
import it: the two backends do not share code, only the same shape of idea).
"""

SCHEDULE_MATRIX: dict[str, frozenset[str]] = {
    # IA0/IC0 are distinct Minor variants, not aliases of IA/IC - never normalized, never
    # resolved through IA/IC applicability. Until their own applicability rows exist, every stage
    # resolves to zero rows and is reported NOT_CONFIGURED (see checksheet_work_service).
    "MINOR": frozenset({"IA", "IA0", "IB", "IC", "IC0"}),
    "MAJOR": frozenset({"IOH", "TOH"}),
}

VALID_SCHEDULE_FAMILIES: frozenset[str] = frozenset(SCHEDULE_MATRIX)
VALID_SCHEDULE_VARIANTS: frozenset[str] = frozenset(
    variant for variants in SCHEDULE_MATRIX.values() for variant in variants
)


def is_valid_schedule_pair(family: str | None, variant: str | None) -> bool:
    """True only for a (family, variant) pair that is actually a member of the SAME family's
    variant set - MINOR/TOH or MAJOR/IA are both False, exactly like a single global "is variant
    in the union of all variants" check would wrongly accept. This is the cross-family rejection
    the task brief calls out by name: never widen one flat tuple across families."""
    if family is None or variant is None:
        return False
    return variant in SCHEDULE_MATRIX.get(family, frozenset())
