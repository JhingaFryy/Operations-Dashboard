"""The single authoritative Minor Schedule INSPECTION schedule resolver.

A shed visit's schedule_variant (IA, IA0, IB, IC, IC0) is its real identity everywhere - visits,
checksheet headers, reports, filters, analytics - and is never rewritten. Only when deciding which
Minor Inspection CHECKPOINTS apply does a variant map to the inspection checkpoint set printed on a
section performa:

    IA  -> IA       IB  -> IB       IC  -> IC
    IC0 -> IC
    IA0 -> IC       (business rule: IA0 uses the IC Inspection checkpoint set)

This mapping is Inspection-only. Test Before / Test After applicability is exact-match on the real
variant and never consults it.

Performa "Sch." labels name the effective schedules a checkpoint belongs to ("IA/IB/IC", "IC").
materialize_runtime_variants() turns a label into the explicit runtime variants stored in
minor_inspection_checkpoint_schedule, so runtime queries filter on the visit's real variant and
never re-parse printed text. Nothing else in the codebase should branch on IA0/IC0 for Inspection.
"""

import re

MINOR_RUNTIME_VARIANTS: tuple[str, ...] = ("IA", "IA0", "IB", "IC", "IC0")

EFFECTIVE_INSPECTION_SCHEDULE: dict[str, str] = {
    "IA": "IA",
    "IB": "IB",
    "IC": "IC",
    "IC0": "IC",
    "IA0": "IC",
}

EFFECTIVE_SCHEDULES: frozenset[str] = frozenset(EFFECTIVE_INSPECTION_SCHEDULE.values())


class UnrecognizedScheduleLabel(ValueError):
    pass


def effective_inspection_schedule(schedule_variant: str) -> str:
    """Raises KeyError for anything that is not a MINOR runtime variant - never guesses."""
    return EFFECTIVE_INSPECTION_SCHEDULE[schedule_variant]


def parse_source_schedule_label(label: str) -> frozenset[str]:
    """'IA/IB/IC', 'IA/ IB/ IC', 'IC' -> the effective schedules it names. Rejects anything else
    (empty, unknown tokens) rather than silently dropping a token."""
    tokens = [t for t in re.split(r"\s*/\s*", (label or "").strip()) if t]
    if not tokens or any(t not in EFFECTIVE_SCHEDULES for t in tokens):
        raise UnrecognizedScheduleLabel(f"Unrecognized Minor Inspection schedule label {label!r}")
    return frozenset(tokens)


def materialize_runtime_variants(label: str) -> tuple[str, ...]:
    """Every runtime variant whose effective inspection schedule is named by the label, in
    canonical order. 'IA/IB/IC' -> IA, IA0, IB, IC, IC0;  'IC' -> IA0, IC, IC0."""
    effective = parse_source_schedule_label(label)
    return tuple(v for v in MINOR_RUNTIME_VARIANTS if EFFECTIVE_INSPECTION_SCHEDULE[v] in effective)
