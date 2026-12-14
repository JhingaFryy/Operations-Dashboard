"""PPIO centralized planning, Phase 2B - schedule REVISION of a planned, open shed visit.

PREVIEW (read-only) and CONFIRM (atomic). Built on migration 094 (versioned packages / stages /
sign-offs, immutable revision history, the per-visit scope lock).

KINDS
  NO_OP                      same schedule, same effective start: nothing is recorded.
  EFFECTIVE_START_CORRECTION same schedule, different effective start: audited as a revision (history
                             row, event, visit revision +1); scope, package, stages, evidence untouched.
  SCOPE_REVISION             different schedule (Minor<->Minor, Minor<->Major, Major<->Major): the
                             target package is resolved by the SAME resolvers that generate packages,
                             and every requirement is classified by full IDENTITY (template, stage,
                             section, equipment, maintenance type, Minor equipment slot - the identity
                             completion already uses; never a display name):
     COMMON        same identity and technically compatible -> carried (lineage carried_from_*,
                   per-visit overrides kept, its existing checksheets stay its evidence untouched);
     NEW           newly applicable -> a fresh checksheet is required;
     RETIRED       no longer applicable -> its checksheets are superseded (kept as history);
     INCOMPATIBLE  same identity, compatibility NOT proven -> fresh checksheet required, the old form
                   superseded (per-visit overrides still apply - Phase 2C). Always the case for TEST_AFTER (D6: every scope change needs fresh Test
                   After) and for a Minor Inspection slot whose new variant needs a checkpoint the old
                   variant did not cover (BL-DCMS answers from its checkpoint definitions). Minor<->Major
                   never share an identity.
   Nothing is copied or re-dated: carried evidence keeps its original rows, readings, signatures and
   timestamps. Superseded forms, superseded section sign-offs (and their signed PDFs), retired stages
   and the previous package version stay in the database as history. Bookings are not touched - an
   unresolved defect stays unresolved and visible.

TOKEN. The preview returns a SHA-256 over everything the decision depends on: the visit's revision,
schedule, phase and status; the active package's rows and overrides; the resolved target identities;
BL-DCMS's compatibility answers; the visit's current checksheets (status and change times), section
sign-offs and stages. CONFIRM recomputes it UNDER the visit's EXCLUSIVE scope lock and refuses any
difference (409 PREVIEW_STALE) - so whatever is applied is exactly what was previewed.

PHASE 2C - RECONCILIATION. A scope revision marks affected evidence (superseded checksheets, superseded
section sign-offs, an evidence_not_before floor on new Test After / incompatible requirements). A sign-off
is CARRIED FORWARD only when its section has no changed requirement and every checksheet it pinned stays
current carried evidence; otherwise the section is re-signed at the new scope version (BL-DCMS). Every
gate (stage reconciliation, Ready, Shed Out, pending requirements, BL-DCMS sign-off readiness) resolves
carried forms through explicit lineage (scope_lineage). Test Before: carried only when compatible;
otherwise required again, and when maintenance already began the plan reports TEST_BEFORE_POLICY_CONFLICT
(no automatic waiver - see workflow_common.test_before_legacy_waived).

DISABLED BY DEFAULT: PPIO_SCHEDULE_REVISION_ENABLED must be "1". PPIO members only.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core import authz
from app.core.roles import canonical_role
from app.db import shared_tables as bl
from app.db.models import (
    ShedVisit,
    ShedVisitChecksheetPackage,
    ShedVisitChecksheetRequirement,
    ShedVisitEvent,
    ShedVisitScheduleRevision,
    ShedVisitStage,
    User,
)
from app.domain.schedule import is_unplanned, validate_schedule_pair
from app.services.checksheet_requirement_completion_service import _identity, _requirement_identity
from app.services.checksheet_work_package_service import _get_existing_package, resolve_target_requirements
from app.services.visit_scope_lock import ScheduleRevisedError, lock_for_replan
from app.services.workflow_common import error, get_visit_or_404

KIND_NO_OP = "NO_OP"
KIND_EFFECTIVE = "EFFECTIVE_START_CORRECTION"
KIND_SCOPE = "SCOPE_REVISION"
COMMON, NEW, RETIRED, INCOMPATIBLE = "COMMON_COMPATIBLE", "NEW", "RETIRED", "INCOMPATIBLE"
MINOR_STAGES = ("TEST_BEFORE", "SCHEDULE_INSPECTION", "TEST_AFTER")
FUTURE_TOLERANCE = timedelta(minutes=2)
_OVERRIDE_COLUMNS = ("is_required", "is_active", "changed_by", "optional_remark", "under_amc",
                     "amc_marked_by", "amc_marked_at", "amc_cleared_by", "amc_cleared_at")


def revision_enabled() -> bool:
    return os.environ.get("PPIO_SCHEDULE_REVISION_ENABLED", "").strip() == "1"


def _aware(v):
    return None if v is None else (v if v.tzinfo else v.replace(tzinfo=timezone.utc))


def _iso(v):
    return None if v is None else _aware(v).isoformat()


def _minute(v):
    return _aware(v).replace(second=0, microsecond=0)


# ------------------------------------------------------------------------------- guards ------

def _authorise(actor: User) -> None:
    if not revision_enabled():
        raise error(404, "SCHEDULE_REVISION_DISABLED", "Schedule revision is not enabled.")
    if not authz.is_ppio_member(actor):
        raise error(403, "SCHEDULE_REVISION_FORBIDDEN", "Schedule revision is performed by PPIO personnel only.")


def _validate_request(visit: ShedVisit, family: str, variant: str, effective_from: datetime, reason: str | None,
                      expected_revision: int, now: datetime) -> None:
    if visit.status not in ("IN_SHED", "READY"):
        raise error(409, "VISIT_NOT_OPEN", "Only a locomotive that is in shed (or Ready) can have its schedule revised.")
    if is_unplanned(visit):
        raise error(409, "SCHEDULE_NOT_ASSIGNED", "This visit has no schedule yet - assign it first (Schedule Planning).")
    if expected_revision != visit.schedule_revision:
        raise error(409, "STALE_REVISION", "The visit's schedule changed since you loaded it. Refresh and preview again.",
                    current_revision=visit.schedule_revision)
    try:
        validate_schedule_pair(family, variant)
    except ValueError as exc:
        raise error(422, "INVALID_SCHEDULE", str(exc))
    if not (reason or "").strip():
        raise error(422, "REASON_REQUIRED", "A reason is required for every schedule revision.")
    eff = _aware(effective_from)
    if eff is None:
        raise error(422, "EFFECTIVE_FROM_REQUIRED", "An effective maintenance start is required.")
    if eff < _aware(visit.arrival_at):
        raise error(422, "EFFECTIVE_FROM_BEFORE_ARRIVAL", "The effective start cannot be before Shed In.")
    if eff > now + FUTURE_TOLERANCE:
        raise error(422, "EFFECTIVE_FROM_IN_FUTURE", "The effective start cannot be in the future.")


# ------------------------------------------------------------------------------- evidence ----

def _evidence(db: Session, visit_id: int) -> dict:
    """The visit's CURRENT maintenance evidence, read in THIS transaction (same database as BL-DCMS)."""
    h = bl.checksheet_header
    headers = db.execute(select(
        h.c.id, h.c.template_id, h.c.workflow_stage_type, h.c.section_id, h.c.equipment_id, h.c.maintenance_type,
        h.c.minor_inspection_equipment_id, h.c.status, h.c.schedule_family, h.c.schedule_variant,
        h.c.submitted_at, h.c.approved_at, h.c.last_modified_at,
    ).where(h.c.shed_visit_id == visit_id, h.c.superseded_at.is_(None)).order_by(h.c.id)).mappings().all()
    s = bl.minor_inspection_section_signoff
    signoffs = [dict(r) for r in db.execute(select(s.c.id, s.c.section_id, s.c.status, s.c.scope_version, s.c.signed_at)
                          .where(s.c.shed_visit_id == visit_id, s.c.superseded_at.is_(None)).order_by(s.c.id)).mappings().all()]
    # PPIO Phase 2C: the exact checksheets each current sign-off attests (its pins) - a sign-off is carried
    # forward only when ALL of them stay current evidence of an unchanged section scope.
    p = bl.minor_inspection_section_signoff_checksheet
    pins: dict[int, list[int]] = {}
    if signoffs:
        for sid, cid in db.execute(select(p.c.signoff_id, p.c.checksheet_header_id)
                                   .where(p.c.signoff_id.in_([x["id"] for x in signoffs]))
                                   .order_by(p.c.signoff_id, p.c.checksheet_header_id)).all():
            pins.setdefault(sid, []).append(cid)
    for x in signoffs:
        x["pinned_checksheet_ids"] = pins.get(x["id"], [])
    # PPIO Phase 2C: Test After evidence stamps (B3) are evidence too - a finalisation (provisional -> final)
    # or a recheck between preview and confirm must make the preview stale. BL-DCMS columns, read on
    # PostgreSQL only (the SQLite test schema does not carry them).
    stamps: dict[int, list] = {}
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy import text
        for cid, ev, vb, rc in db.execute(text(
                "SELECT id, ta_evidence_basis, ta_values_basis, ta_recheck_confirmed_at FROM checksheet_header "
                "WHERE shed_visit_id = :v AND superseded_at IS NULL AND workflow_stage_type = 'TEST_AFTER'"), {"v": visit_id}).all():
            stamps[cid] = [ev, vb, _iso(rc)]
    stages = (db.query(ShedVisitStage).filter(ShedVisitStage.shed_visit_id == visit_id, ShedVisitStage.retired_at.is_(None))
              .order_by(ShedVisitStage.stage_order).all())
    return {"headers": [dict(r) for r in headers], "signoffs": signoffs, "stages": stages, "ta_stamps": stamps}


def _header_identity(hd: dict) -> tuple:
    return _identity(hd["template_id"], hd["workflow_stage_type"], hd["section_id"], hd["equipment_id"],
                     hd["maintenance_type"], hd["minor_inspection_equipment_id"])


def _label(r) -> dict:
    return {"template_id": r.template_id, "template_name": r.template_name_snapshot, "stage": r.workflow_stage_type,
            "section_id": r.section_id_snapshot, "section_name": r.section_name_snapshot,
            "equipment": r.minor_inspection_equipment_label_snapshot or r.minor_inspection_equipment_name_snapshot
            or r.equipment_name_snapshot, "maintenance_type": r.maintenance_type_snapshot, "is_required": r.is_required}


# ---------------------------------------------------------------------------------- plan ----

def _plan(db: Session, bldcms_client, visit: ShedVisit, family: str, variant: str, effective_from: datetime,
          now: datetime) -> dict:
    eff = _minute(effective_from)
    current = _get_existing_package(db, visit.id)
    if current is None:
        raise error(409, "NO_ACTIVE_PACKAGE",
                    "This visit has no active work package to revise; generate it first (Pending Checksheets).")
    same_schedule = family == visit.schedule_family and variant == visit.schedule_variant
    same_effective = visit.schedule_effective_from is not None and _minute(visit.schedule_effective_from) == eff
    kind = KIND_NO_OP if same_schedule and same_effective else KIND_EFFECTIVE if same_schedule else KIND_SCOPE
    evidence = _evidence(db, visit.id)
    plan = {"kind": kind, "visit_id": visit.id, "from_revision": visit.schedule_revision,
            "from": {"schedule_family": visit.schedule_family, "schedule_variant": visit.schedule_variant},
            "to": {"schedule_family": family, "schedule_variant": variant},
            "effective_from": eff.isoformat(), "from_package_version": current.version,
            "requirements": [], "checksheets": [], "signoffs": [], "stages": [], "visit_effects": {}, "warnings": [],
            "blockers": []}
    fingerprint = {
        "visit": [visit.schedule_revision, visit.schedule_family, visit.schedule_variant, visit.status,
                  _iso(visit.ready_at), _iso(visit.inspection_completed_at), _iso(visit.schedule_started_at),
                  _iso(visit.schedule_effective_from)],
        "proposal": [family, variant, eff.isoformat()],
        "package": [current.id, current.version, current.minor_inspection_configuration_complete,
                    sorted([r.id, [str(x) for x in _requirement_identity(r)]] + [str(getattr(r, c)) for c in _OVERRIDE_COLUMNS]
                           for r in current.requirements)],
        "headers": [[h["id"], h["status"], _iso(h["submitted_at"]), _iso(h["approved_at"]), _iso(h["last_modified_at"])]
                    + ([evidence["ta_stamps"][h["id"]]] if h["id"] in evidence["ta_stamps"] else [])
                    for h in evidence["headers"]],
        "signoffs": [[s["id"], s["status"], s["scope_version"], _iso(s["signed_at"]), s["pinned_checksheet_ids"]]
                     for s in evidence["signoffs"]],
        "stages": [[s.id, s.stage_type, s.status, _iso(s.completed_at), _iso(s.skipped_at)] for s in evidence["stages"]],
    }
    if kind == KIND_SCOPE:
        _plan_scope(db, bldcms_client, visit, family, variant, now, current, evidence, plan, fingerprint)
    _annotate_for_display(db, visit, plan)
    plan["token"] = hashlib.sha256(json.dumps(fingerprint, sort_keys=True, default=str).encode()).hexdigest()
    return plan


def _plan_scope(db, bldcms_client, visit, family, variant, now, current, evidence, plan, fingerprint) -> None:
    target_rows, config_complete = resolve_target_requirements(db, bldcms_client, visit.loco_number, family, variant, now)
    cur = {_requirement_identity(r): r for r in current.requirements}
    tgt = {_requirement_identity(r): r for r in target_rows}
    headers_by_identity: dict[tuple, list[dict]] = {}
    for h in evidence["headers"]:
        headers_by_identity.setdefault(_header_identity(h), []).append(h)

    # BL-DCMS decides Minor Inspection checkpoint coverage between the two variants (definitions it owns).
    needs_coverage = (visit.schedule_family == "MINOR" and family == "MINOR" and visit.schedule_variant != variant)
    templates: set[int] = set()
    if needs_coverage:
        for ident in cur.keys() & tgt.keys():
            if cur[ident].workflow_stage_type == "SCHEDULE_INSPECTION":
                templates |= {cur[ident].template_id, tgt[ident].template_id}
                templates |= {h["template_id"] for h in headers_by_identity.get(ident, [])}
    coverage = {}
    if templates:
        try:
            coverage = bldcms_client.get_revision_coverage(sorted(templates), visit.schedule_variant, variant)
        except Exception:  # noqa: BLE001 - fail closed: compatibility unknown, nothing is revised
            raise error(503, "BLDCMS_UNAVAILABLE", "BL-DCMS could not confirm checkpoint compatibility; nothing was changed.")
    fingerprint["target"] = sorted([[str(x) for x in i], tgt[i].is_required] for i in tgt)
    fingerprint["config_complete"] = config_complete
    fingerprint["coverage"] = sorted([t, c.get("compatible"), c.get("missing_field_ids")] for t, c in coverage.items())

    classes: dict[tuple, tuple[str, str]] = {}
    for ident in cur.keys() | tgt.keys():
        if ident in cur and ident in tgt:
            stage = cur[ident].workflow_stage_type
            if visit.schedule_family != family:
                classes[ident] = (INCOMPATIBLE, "SCHEDULE_FAMILY_CHANGED")
            elif stage == "TEST_AFTER":
                classes[ident] = (INCOMPATIBLE, "FRESH_TEST_AFTER_REQUIRED")
            elif stage == "SCHEDULE_INSPECTION" and needs_coverage:
                used = {cur[ident].template_id, tgt[ident].template_id} | {h["template_id"] for h in headers_by_identity.get(ident, [])}
                bad = [t for t in sorted(used) if not coverage.get(t, {}).get("compatible", False)]
                classes[ident] = (INCOMPATIBLE, "CHECKPOINT_SCOPE_EXPANDED") if bad else (COMMON, "SAME_EQUIPMENT_COVERED_SCOPE")
            else:
                classes[ident] = (COMMON, "SAME_IDENTITY_SAME_DEFINITION")
        elif ident in cur:
            classes[ident] = (RETIRED, "NOT_APPLICABLE_TO_NEW_SCHEDULE")
        else:
            classes[ident] = (NEW, "NEWLY_APPLICABLE")
    for ident, (cls, why) in sorted(classes.items(), key=lambda kv: str(kv[0])):
        src = tgt.get(ident) or cur.get(ident)
        plan["requirements"].append({**_label(src), "classification": cls, "reason": why,
                                     "from_requirement_id": cur[ident].id if ident in cur else None,
                                     "fresh_checksheet_required": cls in (NEW, INCOMPATIBLE)})
    # Evidence: only forms of a COMMON requirement remain current; every other current form is superseded.
    supersede = []
    for h in evidence["headers"]:
        ident = _header_identity(h)
        # Migration 096: TB/TA recorded before planning (no schedule) are Minor-workflow evidence.
        h_family = h["schedule_family"] or ("MINOR" if h["workflow_stage_type"] in ("TEST_BEFORE", "TEST_AFTER") else None)
        keep = classes.get(ident, (None,))[0] == COMMON and h_family == family
        plan["checksheets"].append({"checksheet_id": h["id"], "status": h["status"], "stage": h["workflow_stage_type"],
                                    "action": "KEEP_AS_CARRIED_EVIDENCE" if keep else "SUPERSEDE"})
        if not keep:
            supersede.append(h["id"])
    affected_sections = {r.section_id_snapshot for i, r in list(cur.items()) + list(tgt.items())
                         if classes[i][0] != COMMON and r.workflow_stage_type in ("SCHEDULE_INSPECTION", None)}
    affected_sections |= {h["section_id"] for h in evidence["headers"] if h["id"] in supersede}
    kept_ids = {h["id"] for h in evidence["headers"]} - set(supersede)
    for s in evidence["signoffs"]:
        # Carried forward ONLY when its entire relevant scope is equivalent: same family, no changed
        # requirement in its section, and every checksheet it pinned stays current carried evidence.
        pins_kept = bool(s["pinned_checksheet_ids"]) and set(s["pinned_checksheet_ids"]) <= kept_ids
        hit = visit.schedule_family != family or s["section_id"] in affected_sections or not pins_kept
        plan["signoffs"].append({"signoff_id": s["id"], "section_id": s["section_id"], "status": s["status"],
                                 "pinned_checksheets": len(s["pinned_checksheet_ids"]),
                                 "action": "SUPERSEDE_RESIGN_REQUIRED" if hit else "CARRY_FORWARD"})
    # Stages.
    old = {s.stage_type: s for s in evidence["stages"]}
    tb_ids = [i for i in cur if cur[i].workflow_stage_type == "TEST_BEFORE"]
    tb_carried = (visit.schedule_family == "MINOR" and family == "MINOR" and tb_ids
                  and all(classes[i][0] == COMMON for i in tb_ids)
                  and all(classes[i][0] == COMMON for i in tgt if tgt[i].workflow_stage_type == "TEST_BEFORE"))
    for s in evidence["stages"]:
        plan["stages"].append({"stage_id": s.id, "stage_type": s.stage_type, "status": s.status, "action": "RETIRE"})
    if family == "MINOR":
        for order, st in enumerate(MINOR_STAGES, 1):
            if st == "TEST_BEFORE" and tb_carried and old.get(st) is not None:
                status = old[st].status
            elif st == "SCHEDULE_INSPECTION" and visit.schedule_started_at is not None:
                status = "IN_PROGRESS"
            else:
                status = "PENDING"
            plan["stages"].append({"stage_type": st, "stage_order": order, "status": status, "action": "CREATE"})
    effects = {}
    if visit.status == "READY":
        effects["status"] = "READY -> IN_SHED (D5)"
    if visit.inspection_completed_at is not None:
        effects["inspection_completed_at"] = "cleared - the revised scope must be inspected"
    plan["visit_effects"] = effects
    plan["blockers"] = []
    if family == "MINOR" and not tb_carried:
        if visit.schedule_started_at is not None:
            # Maintenance already began (under the previous scope): a Test Before taken now would not be a
            # pre-maintenance test, and the existing SHIFT skip is refused once the schedule has started
            # (test_before_service SCHEDULE_ALREADY_STARTED). No automatic waiver is invented: the visit
            # stays blocked from Ready / Shed Out until a policy decision provides an authorised path.
            plan["blockers"].append({
                "code": "TEST_BEFORE_POLICY_CONFLICT",
                "message": ("Maintenance already began under the previous schedule. The new Minor scope requires "
                            "Test Before, but a Test Before recorded now would not be pre-maintenance and the SHIFT "
                            "skip is not permitted after Start Schedule. This visit cannot reach Ready or Shed Out "
                            "until that policy conflict is resolved.")
                + (" An engineering-gated exception (SHIFT Supervisor, engineering authorisation reference) is "
                   "enabled for Major-to-Minor conversions." if _conversion_exception_enabled() and
                   visit.schedule_family == "MAJOR" else ""),
                "conversion_exception_enabled": _conversion_exception_enabled()})
        else:
            plan["warnings"].append("Test Before must be completed for the new scope, or skipped by a SHIFT Supervisor "
                                    "with a reason, before Start Schedule.")
    if family == "MINOR":
        plan["warnings"].append("A fresh Test After is required for the new scope; previous Test After forms are history.")
    if any(s["action"] != "CARRY_FORWARD" for s in plan["signoffs"]):
        plan["warnings"].append("Affected sections must be signed off again against the new scope.")
    plan["counts"] = {c: sum(1 for v in classes.values() if v[0] == c) for c in (COMMON, NEW, RETIRED, INCOMPATIBLE)}
    plan["_internal"] = {"target_rows": target_rows, "classes": classes, "cur": cur, "tgt": tgt,
                         "supersede": supersede, "signoffs": [s["signoff_id"] for s in plan["signoffs"]
                                                              if s["action"] != "CARRY_FORWARD"],
                         "config_complete": config_complete, "tb_carried": bool(tb_carried), "old_stages": old}


def _annotate_for_display(db: Session, visit: ShedVisit, plan: dict) -> None:
    """PPIO Phase 2D - read-only context for the planner (NOT part of the token: nothing here is changed by a
    revision). Section names for the sign-off decisions, and the visit's unresolved defects - which a revision
    never resolves, re-routes or hides."""
    from app.db.models import Booking, BookingSectionAssignment, Section

    sections = {s.id: s.name for s in db.query(Section).all()}
    for s in plan.get("signoffs", []):
        s["section_name"] = sections.get(s["section_id"], f"Section {s['section_id']}")
    defects = []
    for b in db.query(Booking).filter(Booking.shed_visit_id == visit.id).order_by(Booking.id).all():
        rows = db.query(BookingSectionAssignment).filter(BookingSectionAssignment.booking_id == b.id).all()
        open_rows = [a for a in rows if a.status != "ATTENDED"]
        if not rows or open_rows:
            defects.append({"booking_id": b.id, "booking_source": b.booking_source, "description": (b.description or "")[:200],
                            "sections": sorted({sections.get(a.section_id, str(a.section_id)) for a in (open_rows or rows)})})
    plan["outstanding_defects"] = defects
    plan["fresh_test_after_required"] = any(
        r["stage"] == "TEST_AFTER" and r["fresh_checksheet_required"] for r in plan.get("requirements", []))


def _conversion_exception_enabled() -> bool:
    from app.services.test_before_service import conversion_skip_enabled
    return conversion_skip_enabled()


def _public(plan: dict) -> dict:
    return {k: v for k, v in plan.items() if k != "_internal"}


# ------------------------------------------------------------------------------ preview -----

def preview(db: Session, bldcms_client, visit_id: int, *, schedule_family: str, schedule_variant: str,
            effective_from: datetime, reason: str | None, expected_revision: int, actor: User) -> dict:
    _authorise(actor)
    visit = get_visit_or_404(db, visit_id)
    now = datetime.now(timezone.utc)
    _validate_request(visit, schedule_family, schedule_variant, effective_from, reason, expected_revision, now)
    return _public(_plan(db, bldcms_client, visit, schedule_family, schedule_variant, effective_from, now))


# ------------------------------------------------------------------------------ confirm -----

def confirm(db: Session, bldcms_client, visit_id: int, *, schedule_family: str, schedule_variant: str,
            effective_from: datetime, reason: str, expected_revision: int, preview_token: str, actor: User) -> dict:
    _authorise(actor)
    get_visit_or_404(db, visit_id)
    now = datetime.now(timezone.utc)
    try:
        try:
            lock_for_replan(db, visit_id, expected_revision)        # EXCLUSIVE; waits for in-flight writers
        except ScheduleRevisedError as exc:
            raise error(409, "STALE_REVISION", "The visit's schedule changed since your preview. Preview again.",
                        current_revision=exc.actual)
        except DBAPIError as exc:                                  # lock_timeout: writers still in flight
            db.rollback()
            raise error(503, "SCOPE_LOCK_UNAVAILABLE", "Maintenance work on this visit is being saved right now; "
                        "nothing was revised. Try again in a moment.") from exc
        visit = db.query(ShedVisit).filter(ShedVisit.id == visit_id).populate_existing().with_for_update().one()
        _validate_request(visit, schedule_family, schedule_variant, effective_from, reason, expected_revision, now)
        plan = _plan(db, bldcms_client, visit, schedule_family, schedule_variant, effective_from, now)
        if plan["token"] != (preview_token or ""):
            raise error(409, "PREVIEW_STALE", "Something changed since the preview (schedule, requirements or "
                        "maintenance evidence). Preview again before confirming.")
        if plan["kind"] == KIND_NO_OP:
            db.rollback()
            return {**_public(plan), "applied": False}
        result = _apply(db, visit, plan, reason.strip(), actor, now)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def _apply(db: Session, visit: ShedVisit, plan: dict, reason: str, actor: User, now: datetime) -> dict:
    current = _get_existing_package(db, visit.id)
    new_revision = visit.schedule_revision + 1
    family, variant = plan["to"]["schedule_family"], plan["to"]["schedule_variant"]
    effective = datetime.fromisoformat(plan["effective_from"])
    section = getattr(actor, "section", None)
    scope = plan["kind"] == KIND_SCOPE
    new_version = None
    if scope:
        new_version = (db.query(func.max(ShedVisitChecksheetPackage.version))
                       .filter(ShedVisitChecksheetPackage.shed_visit_id == visit.id).scalar() or 0) + 1
    event = ShedVisitEvent(
        shed_visit_id=visit.id, event_type="SCHEDULE_CHANGED", event_time=effective, source="DASHBOARD", remarks=reason,
        event_data={"action": "SCHEDULE_REVISED", "kind": plan["kind"], "revision": new_revision,
                    "from": plan["from"], "to": plan["to"], "effective_from": effective.isoformat(),
                    "recorded_at": now.isoformat(), "actor_role": canonical_role(actor),
                    "actor_section_code": getattr(section, "code", None), "counts": plan.get("counts")},
        created_by=actor.id, created_at=now)
    db.add(event)
    db.flush()
    rev = ShedVisitScheduleRevision(
        shed_visit_id=visit.id, revision=new_revision, source="REVISION",
        from_schedule_family=visit.schedule_family, from_schedule_variant=visit.schedule_variant,
        to_schedule_family=family, to_schedule_variant=variant, effective_from=effective, recorded_at=now,
        actor_user_id=actor.id, actor_role=canonical_role(actor), actor_section_code=getattr(section, "code", None),
        reason=reason, from_package_version=current.version, to_package_version=new_version or current.version,
        source_event_id=event.id, impact={k: v for k, v in _public(plan).items() if k != "token"}, created_at=now)
    db.add(rev)
    db.flush()

    if scope:
        internal = plan["_internal"]
        # 1. Previous package -> history; 2. the revised package becomes the ONE active package.
        current.superseded_at, current.superseded_by_revision_id = now, rev.id
        db.flush()
        package = ShedVisitChecksheetPackage(shed_visit_id=visit.id, version=new_version, generated_by=actor.id,
                                             generated_at=now, minor_inspection_configuration_complete=internal["config_complete"])
        db.add(package)
        db.flush()
        for ident, row in internal["tgt"].items():
            cls = internal["classes"][ident][0]
            row.package_id = package.id
            if cls == COMMON:
                old = internal["cur"][ident]
                row.carried_from_requirement_id = old.id
                for col in _OVERRIDE_COLUMNS:          # per-visit decisions travel with the requirement
                    setattr(row, col, getattr(old, col))
            elif cls == INCOMPATIBLE:
                row.evidence_not_before = now           # only evidence recorded after this revision counts
                # PPIO Phase 2C: the SAME requirement (same identity) - the per-visit DECISIONS about it
                # (Optional / Under AMC / Deactivated, with their actors) still apply; only its EVIDENCE
                # must be fresh. No evidence lineage (carried_from stays NULL).
                old = internal["cur"][ident]
                for col in _OVERRIDE_COLUMNS:
                    setattr(row, col, getattr(old, col))
            db.add(row)
        db.flush()
        # 3. Stages: retire the current set, create the revised scope's (Major: none).
        old_stages = internal["old_stages"]
        for s in old_stages.values():
            s.retired_at, s.updated_at = now, now
        db.flush()
        for spec in plan["stages"]:
            if spec["action"] != "CREATE":
                continue
            prev = old_stages.get(spec["stage_type"])
            st = ShedVisitStage(shed_visit_id=visit.id, stage_type=spec["stage_type"], stage_order=spec["stage_order"],
                                status=spec["status"], scope_version=new_version, created_at=now, updated_at=now)
            if spec["stage_type"] == "TEST_BEFORE" and internal["tb_carried"] and prev is not None:
                for col in ("started_at", "started_by", "completed_at", "completed_by", "completion_remarks",
                            "skipped_at", "skipped_by", "skip_reason"):
                    setattr(st, col, getattr(prev, col))
            elif spec["status"] == "IN_PROGRESS":
                st.started_at = (prev.started_at if prev is not None and prev.started_at else visit.schedule_started_at)
                st.started_by = prev.started_by if prev is not None else None
            db.add(st)
        db.flush()
        # 3a. Test Before / Test After bookings accepted before any Minor stage existed (stage_id NULL) join the
        # revised Minor scope's new stages. Bookings already on a (now retired) stage are left exactly as before.
        if family == "MINOR":
            from app.services.schedule_planning_service import _link_pre_planning_stage_bookings
            linked = _link_pre_planning_stage_bookings(db, visit.id)
            if linked:
                event.event_data = {**event.event_data, "pre_planning_bookings_linked": linked}
        # 4. Evidence markers (BL-DCMS rows, same database, same transaction). Nothing else changes.
        if internal["supersede"]:
            h = bl.checksheet_header
            n = db.execute(update(h).where(h.c.id.in_(internal["supersede"]), h.c.superseded_at.is_(None))
                           .values(superseded_at=now, superseded_by_revision_id=rev.id)).rowcount
            if n != len(internal["supersede"]):
                raise error(409, "PREVIEW_STALE", "Checksheets changed while revising; nothing was changed.")
        if internal["signoffs"]:
            s = bl.minor_inspection_section_signoff
            db.execute(update(s).where(s.c.id.in_(internal["signoffs"]), s.c.superseded_at.is_(None)).values(superseded_at=now))
        # 5. The visit itself (D5: Ready returns to In Shed; the revised scope must be inspected again).
        if visit.status == "READY":
            visit.status, visit.ready_at, visit.ready_source = "IN_SHED", None, None
        visit.inspection_completed_at = None
    visit.schedule_family, visit.schedule_variant = family, variant
    visit.schedule_revision = new_revision
    visit.schedule_effective_from, visit.schedule_assigned_at = effective, now
    visit.updated_by, visit.updated_at = actor.id, now
    db.flush()
    return {**_public(plan), "applied": True, "revision": new_revision, "revision_id": rev.id,
            "package_version": new_version or current.version}


# ------------------------------------------------------------------------------ history -----

def list_revisions(db: Session, visit_id: int) -> list[dict]:
    get_visit_or_404(db, visit_id)
    rows = (db.query(ShedVisitScheduleRevision).filter(ShedVisitScheduleRevision.shed_visit_id == visit_id)
            .order_by(ShedVisitScheduleRevision.revision).all())
    names = {u.id: u.name for u in db.query(User).filter(User.id.in_({r.actor_user_id for r in rows if r.actor_user_id} or {-1}))}
    return [{"revision": r.revision, "source": r.source, "from": [r.from_schedule_family, r.from_schedule_variant],
             "to": [r.to_schedule_family, r.to_schedule_variant], "effective_from": r.effective_from,
             "recorded_at": r.recorded_at, "actor_user_id": r.actor_user_id, "actor_name": names.get(r.actor_user_id),
             "actor_section_code": r.actor_section_code, "actor_role": r.actor_role,
             "reason": r.reason, "from_package_version": r.from_package_version,
             "to_package_version": r.to_package_version, "impact": r.impact} for r in rows]


def get_package_version(db: Session, visit_id: int, version: int) -> dict:
    """Historical (or current) package access: a superseded version remains readable in full."""
    get_visit_or_404(db, visit_id)
    p = (db.query(ShedVisitChecksheetPackage)
         .filter(ShedVisitChecksheetPackage.shed_visit_id == visit_id, ShedVisitChecksheetPackage.version == version).one_or_none())
    if p is None:
        raise error(404, "PACKAGE_VERSION_NOT_FOUND", "No such work-package version for this visit.")
    return {"version": p.version, "active": p.superseded_at is None, "superseded_at": p.superseded_at,
            "superseded_by_revision_id": p.superseded_by_revision_id, "generated_at": p.generated_at,
            "requirements": [{**_label(r), "requirement_id": r.id, "carried_from_requirement_id": r.carried_from_requirement_id,
                              "evidence_not_before": r.evidence_not_before, "is_active": r.is_active}
                             for r in sorted(p.requirements, key=lambda r: r.id)]}
