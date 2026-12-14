"""The REQUIRED Minor Inspection section set, per locomotive technology.

Which sections a technology's Minor Inspection must cover is a business decision, not something
that can be read off "whatever currently has templates" - deriving it that way would make the
stage look complete the moment the last configured section was configured, whatever was still
missing. It was previously not represented anywhere at all: the database carries only the boolean
minor_inspection_stage_configuration.all_required_sections_configured, whose own docstring says
"every section required for a technology" without stating which those are.

It lives here, in code, on purpose. The set is a safety-relevant rule that should change only
through a reviewed, deployed change - never through a screen. (Approved 2026-09-19.)

INFORMATIONAL FOR NOW: nothing in this module changes how Test After is gated.
minor_inspection_service.inspection_stage_configuration_complete() still reads the stored flag
alone. The intended end state is fail-closed - stored flag AND computed completeness - and that is
a separate, separately-approved change.

SHIFT is deliberately absent: it owns the Test Before / Test After performas and is not an
Inspection section. PRE-MONSOON, MILL-WRIGHT, MACHINE SHOP and CMS Lab are out of Minor Inspection
scope. M7-HR is CONVENTIONAL-only until an authoritative source proves otherwise.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.domain.minor_inspection_schedule import MINOR_RUNTIME_VARIANTS
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.minor_inspection import MinorInspectionEquipment
from app.models.section import Section

REQUIRED_MINOR_SECTIONS: dict[str, tuple[str, ...]] = {
    "3_PHASE": (
        "M1-HR",
        "M2-HR",
        "M4-HR",
        "M6-HR",
        "M8-HR",
        "M9-HR",
        "M35-Aux",
        "M35-CP",
        "M35-TM",
    ),
    "CONVENTIONAL": (
        "M1-HR",
        "M2-HR",
        "M4-HR",
        "M6-HR",
        "M7-HR",
        "M8-HR",
        "M9-HR",
        "M35-Aux",
        "M35-CP",
        "M35-TM",
    ),
}

SCHEDULE_INSPECTION = "SCHEDULE_INSPECTION"


@dataclass(frozen=True)
class RequiredSectionStatus:
    """What a technology still needs before its Minor Inspection stage could be declared complete."""

    technology: str
    required: tuple[str, ...]
    configured: tuple[str, ...]
    missing: tuple[str, ...]

    @property
    def complete(self) -> bool:
        return bool(self.required) and not self.missing

    @property
    def summary(self) -> str:
        return f"{len(self.configured)} / {len(self.required)} configured"


def configured_sections(db: Session, technology: str | None) -> tuple[str, ...]:
    """Section names that genuinely have usable Minor Inspection content for `technology`.

    A section counts only when it has at least one active Minor Inspection equipment of that
    technology, and EVERY one of those equipment has an active template whose SCHEDULE_INSPECTION
    applicability covers all five runtime variants (IA, IA0, IB, IC, IC0). A half-configured
    section - equipment with no template, or applicability for only some variants - never counts,
    because a visit of an uncovered variant would silently receive no requirement for it.

    Read-only: this never writes, and never consults the stored completeness flag.
    """
    if not technology or technology not in REQUIRED_MINOR_SECTIONS:
        return ()

    rows = (
        db.query(MinorInspectionEquipment, Section.name, ChecksheetTemplate)
        .join(Section, Section.id == MinorInspectionEquipment.section_id)
        .outerjoin(
            ChecksheetTemplate,
            (ChecksheetTemplate.minor_inspection_equipment_id == MinorInspectionEquipment.id)
            & (ChecksheetTemplate.is_active.is_(True)),
        )
        .filter(
            MinorInspectionEquipment.technology == technology,
            MinorInspectionEquipment.is_active.is_(True),
        )
        .all()
    )
    if not rows:
        return ()

    template_ids = {t.id for _e, _s, t in rows if t is not None}
    covered: dict[int, set[str]] = {}
    if template_ids:
        for template_id, variant in (
            db.query(
                ChecksheetTemplateApplicability.template_id,
                ChecksheetTemplateApplicability.schedule_variant,
            )
            .filter(
                ChecksheetTemplateApplicability.template_id.in_(template_ids),
                ChecksheetTemplateApplicability.is_active.is_(True),
                ChecksheetTemplateApplicability.schedule_family == "MINOR",
                ChecksheetTemplateApplicability.workflow_stage_type == SCHEDULE_INSPECTION,
            )
            .all()
        ):
            covered.setdefault(template_id, set()).add(variant)

    # equipment id -> the variants at least one of its active templates fully covers
    per_equipment: dict[int, set[str]] = {}
    section_of: dict[int, str] = {}
    for equipment, section_name, template in rows:
        section_of[equipment.id] = section_name
        variants = per_equipment.setdefault(equipment.id, set())
        if template is not None:
            variants |= covered.get(template.id, set())

    wanted = set(MINOR_RUNTIME_VARIANTS)
    by_section: dict[str, list[bool]] = {}
    for equipment_id, variants in per_equipment.items():
        by_section.setdefault(section_of[equipment_id], []).append(wanted <= variants)

    return tuple(sorted(name for name, flags in by_section.items() if flags and all(flags)))


def missing_required_sections(db: Session, technology: str | None) -> tuple[str, ...]:
    """Required sections for `technology` that are not yet usable. Unknown technology -> every
    section would be missing, so callers get the fail-closed answer: an empty required set."""
    required = REQUIRED_MINOR_SECTIONS.get(technology or "", ())
    have = set(configured_sections(db, technology))
    return tuple(name for name in required if name not in have)


def required_section_status(db: Session, technology: str | None) -> RequiredSectionStatus:
    """The whole picture for one technology, for reporting and (later) completeness gating."""
    required = REQUIRED_MINOR_SECTIONS.get(technology or "", ())
    configured = tuple(name for name in required if name in set(configured_sections(db, technology)))
    return RequiredSectionStatus(
        technology=technology or "",
        required=required,
        configured=configured,
        missing=tuple(name for name in required if name not in configured),
    )
