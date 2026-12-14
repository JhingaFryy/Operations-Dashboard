"""PPIO Phase 2C - explicit requirement LINEAGE across schedule revisions (migration 094).

A schedule revision (schedule_revision_service) creates package version N+1. A COMMON requirement of
the new package names the requirement it continues (carried_from_requirement_id); NEW and INCOMPATIBLE
requirements name none, and INCOMPATIBLE ones carry an evidence floor (evidence_not_before).

This module is the ONE place that turns that lineage into an answer to "may this checksheet count for
this CURRENT requirement?":

  * the checksheet's (schedule_family, schedule_variant) must be the schedule of a package version the
    requirement's own lineage passed through (a form recorded under IA counts for the IC requirement
    only because the IC requirement explicitly continues the IA one) - never matched by name;
  * for satisfaction, a requirement with an evidence floor only accepts evidence submitted at or after
    it (fresh Test After, D6; re-done incompatible inspection);
  * superseded forms never reach this module (BL-DCMS's visit feed excludes them).

SCOPE IDENTITY, NOT REVISION NUMBER. The maintenance scope is the ACTIVE PACKAGE VERSION. An
effective-start-only correction raises the planning revision but keeps the package (and so every
stage, form, sign-off and Ready status) untouched. Every rule here applies only to a REVISED scope
(active package version >= 2): an unrevised visit (version 1) behaves exactly as before 094.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.db.models import (
    ShedVisitChecksheetPackage,
    ShedVisitChecksheetRequirement,
    ShedVisitScheduleRevision,
)


def _aware(value):
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


@dataclass
class Lineage:
    """Lineage of one visit's ACTIVE package. `revised` False => no rule applies (unrevised scope)."""

    revised: bool
    package_version: int | None = None
    #: requirement id (active package) -> {(family, variant), ...} its evidence may be recorded under
    accepted: dict[int, set[tuple[str, str]]] = field(default_factory=dict)
    #: requirement id (active package) -> [ancestor requirement ids, nearest first]
    ancestors: dict[int, list[int]] = field(default_factory=dict)
    #: version -> (family, variant)
    schedules: dict[int, tuple[str, str]] = field(default_factory=dict)

    def accepts(self, requirement, item: dict, *, for_satisfaction: bool = True) -> bool:
        """Whether BL-DCMS checksheet `item` may count for `requirement` of the active package."""
        if not self.revised:
            return True
        allowed = self.accepted.get(requirement.id)
        if allowed is not None and (item.get("schedule_family"), item.get("schedule_variant")) not in allowed:
            return False
        floor = _aware(getattr(requirement, "evidence_not_before", None))
        if for_satisfaction and floor is not None:
            submitted = _aware(item.get("submitted_at"))
            if submitted is None or submitted < floor:
                return False
        return True


def package_schedules(db: Session, visit_id: int) -> dict[int, tuple[str, str]]:
    """version -> (family, variant), from the immutable revision history (the LATEST row naming a
    version wins; an effective-start-only correction repeats the same schedule for the same version)."""
    rows = (db.query(ShedVisitScheduleRevision)
            .filter(ShedVisitScheduleRevision.shed_visit_id == visit_id)
            .order_by(ShedVisitScheduleRevision.revision).all())
    out: dict[int, tuple[str, str]] = {}
    for r in rows:
        if r.to_package_version is not None:
            out[r.to_package_version] = (r.to_schedule_family, r.to_schedule_variant)
    return out


def for_package(db: Session, visit, package: ShedVisitChecksheetPackage | None) -> Lineage:
    if package is None or (package.version or 1) < 2:
        return Lineage(revised=False, package_version=package.version if package is not None else None)
    schedules = package_schedules(db, visit.id)
    current = (visit.schedule_family, visit.schedule_variant)
    schedules.setdefault(package.version, current)
    rows = (db.query(ShedVisitChecksheetRequirement.id, ShedVisitChecksheetRequirement.carried_from_requirement_id,
                     ShedVisitChecksheetPackage.version)
            .join(ShedVisitChecksheetPackage, ShedVisitChecksheetPackage.id == ShedVisitChecksheetRequirement.package_id)
            .filter(ShedVisitChecksheetPackage.shed_visit_id == visit.id).all())
    parent = {rid: carried for rid, carried, _v in rows}
    version_of = {rid: v for rid, _c, v in rows}
    lineage = Lineage(revised=True, package_version=package.version, schedules=schedules)
    for req in package.requirements:
        chain, seen, cur = [], {req.id}, parent.get(req.id)
        while cur is not None and cur not in seen:
            chain.append(cur)
            seen.add(cur)
            cur = parent.get(cur)
        lineage.ancestors[req.id] = chain
        allowed = {schedules.get(package.version, current)}
        for anc in chain:
            sched = schedules.get(version_of.get(anc))
            if sched is not None:
                allowed.add(sched)
        # Migration 096: TB/TA recorded before planning belong to the INITIAL scope (version 1) only; they
        # stay valid through a revision only when the requirement's lineage reaches that scope (carried).
        if req.workflow_stage_type in ("TEST_BEFORE", "TEST_AFTER") and any(version_of.get(a) == 1 for a in chain):
            allowed.add((None, None))
        lineage.accepted[req.id] = allowed
    return lineage


def for_visit(db: Session, visit) -> Lineage:
    from app.services.checksheet_work_package_service import _get_existing_package

    return for_package(db, visit, _get_existing_package(db, visit.id))


def legacy_closed_current_ids(db: Session, visit, package, lineage: Lineage, closed_ids: set[int]) -> set[int]:
    """Active-package requirement ids a Legacy Inspection closure still covers after a revision.

    The closure (legacy_inspection_closure_service) named the exact requirement rows whose documentation
    the maintenance authority accepted. After a revision it covers a current row ONLY when that row is
    UNCHANGED: it continues a closed row through explicit lineage, with the same template, and the
    visit is back on the schedule the closure was authorised under. NEW and INCOMPATIBLE rows have no
    lineage and stay outstanding; a family change never shares lineage at all."""
    if not closed_ids:
        return set()
    if not lineage.revised:
        return {r.id for r in package.requirements if r.id in closed_ids}
    closed_rows = {r.id: r for r in db.query(ShedVisitChecksheetRequirement)
                   .filter(ShedVisitChecksheetRequirement.id.in_(closed_ids)).all()}
    # The schedule the closure was authorised under = the schedule of the package its named rows belong to.
    versions = {v for (v,) in db.query(ShedVisitChecksheetPackage.version)
                .filter(ShedVisitChecksheetPackage.id.in_({r.package_id for r in closed_rows.values()})).all()}
    closure_schedules = {lineage.schedules.get(v) for v in versions}
    if len(closure_schedules) != 1 or (visit.schedule_family, visit.schedule_variant) not in closure_schedules:
        return set()
    out = set()
    for req in package.requirements:
        if req.workflow_stage_type != "SCHEDULE_INSPECTION" or req.carried_from_requirement_id is None:
            continue
        for anc in lineage.ancestors.get(req.id, []):
            if anc in closed_rows:
                if closed_rows[anc].template_id == req.template_id:
                    out.add(req.id)
                break
    return out
