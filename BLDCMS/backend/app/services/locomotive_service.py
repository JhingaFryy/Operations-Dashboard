import re
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy import inspect as sa_inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.checksheet_header import ChecksheetHeader
from app.models.locomotive import Locomotive
from app.models.user import User
from app.schemas.locomotive import LocomotiveCreate, LocomotiveUpdate
from app.domain import section_capability
from app.security.section_scope import supervisor_section_id

# Every locomotive model this shed works on, in BOTH vocabularies that reach this map:
# BL-DCMS's own (Locomotive.loco_model, e.g. "WAG9HC") and Loco Master's authoritative fleet
# vocabulary, which Operations Dashboard forwards verbatim as loco_type on every work-package
# resolution (app/api/integration.py's /resolve, /resolve-major and
# /minor-inspection-configuration). Those differ in spelling for the same machines:
#
#   Loco Master   BL-DCMS      count in the fleet
#   WAG9H         WAG9HC       123 locomotives - the same 3-phase freight loco
#   WAP5AB        WAP-5          2 locomotives - the WAP-5 (AB) variant
#   WAP7          WAP-7         92
#   WAP4          WAP-4         21
#
# Until the two Loco Master spellings were listed here, resolve_technology_for_loco_model()
# returned None for them, the integration routes answered 400 "Unrecognized loco_type", and every
# Shed In of one of those 125 locomotives (more than half the fleet) silently produced a visit
# with no checksheet work package at all. Adding the spelling here - rather than translating in
# Operations Dashboard - keeps this the single authoritative mapping, exactly as those routes'
# docstrings require.
#
# Spelling only: a WAG9H resolves to the same technology AND the same equipment set as a WAG9HC,
# because neither carries a model suffix under M4-HR's "_P7"/"_Conv" convention
# (section_equipment_map_service.resolve_locomotive_model_suffix returns None for both, so both
# get the bare-coded equipment). Same for WAP5AB and WAP-5.
LOCO_TECHNOLOGY = {
	"WAP-4": "CONVENTIONAL",
	"WAP-5": "3_PHASE",
	"WAP5AB": "3_PHASE",
	"WAP-7": "3_PHASE",
	"WAG9HC": "3_PHASE",
	"WAG9H": "3_PHASE",
}


def normalize_loco_model(value: str) -> str:
	"""Collapses harmless formatting differences (surrounding whitespace, case, hyphens) into one
	canonical lookup key - BL-DCMS Integration Phase 5A.2. Deliberately narrow: this is exact
	matching against a normalized form, not fuzzy matching, so "WAP8" stays unrecognized rather
	than being coerced toward "WAP-7" or similar. Lookup-only - never used to mutate a stored
	Locomotive.loco_model value."""
	return value.strip().upper().replace("-", "")


_NORMALIZED_LOCO_TECHNOLOGY = {normalize_loco_model(k): v for k, v in LOCO_TECHNOLOGY.items()}


def resolve_technology_for_loco_model(loco_model: str) -> Optional[str]:
	"""The single authoritative loco_model -> technology lookup (BL-DCMS Integration Phases
	5A.1/5A.2). Returns None for an unrecognized loco_model rather than raising, so both HTTP
	callers (locomotive creation, which wants a 400) and the internal applicability resolver
	(which wants a 400 worded for a service caller) can each raise their own appropriately-worded
	error without this helper knowing which one it's being called from. Matching is
	normalization-then-exact against the single LOCO_TECHNOLOGY map - no second copy of the
	mapping, no fuzzy matching."""
	if not loco_model:
		return None
	return _NORMALIZED_LOCO_TECHNOLOGY.get(normalize_loco_model(loco_model))


# ------------------------------------------------------------------ locomotive master rules ----
# 2026-11-19: rdcms.locomotives is the authoritative locomotive source for BL-DCMS AND Operations
# Dashboard, and SHIFT/PPIO Supervisors may now create and correct records (see
# section_capability.can_manage_locomotives). These rules therefore guard every write:
#   * the number is normalized (trimmed, digits only) and unique (DB constraint + pre-check);
#   * the model must be one of the canonical models below, and technology - if sent - must be the
#     one BL-DCMS's own LOCO_TECHNOLOGY map gives that model (never an arbitrary combination);
#   * a number that is already referenced anywhere (BL checksheets / Minor sign-offs by id, OD shed
#     visits and the OD deletion ledger by number) can never be changed - history would silently
#     point at a different locomotive - and such a locomotive can never be deleted;
#   * the model cannot change while the locomotive has an OPEN shed visit (its work package was
#     resolved for the old model);
#   * active/inactive changes are Admin-only and a locomotive with an open visit is not deactivated.

#: Models a NEW record may use, in BL-DCMS's stored spelling. Input is matched after
#: normalize_loco_model, so "WAP7"/"wap-7" become "WAP-7". Loco Master's alternative spellings
#: (WAG9H, WAP5AB) stay resolvable for integration, but are not stored for new records.
CREATABLE_LOCO_MODELS = ("WAG9HC", "WAP-7", "WAP-5", "WAP-4")
_CREATABLE_BY_KEY = {normalize_loco_model(m): m for m in CREATABLE_LOCO_MODELS}
_LOCO_NUMBER_RE = re.compile(r"^[0-9]{4,10}$")
OPEN_SHED_VISIT_STATUSES = ("IN_SHED", "READY")


def creatable_models() -> list[dict]:
	"""[{loco_model, technology}] - the only combinations a record may be created or edited with."""
	return [{"loco_model": m, "technology": LOCO_TECHNOLOGY[m]} for m in CREATABLE_LOCO_MODELS]


def normalize_loco_number(value: Optional[str]) -> str:
	number = (value or "").strip()
	if not _LOCO_NUMBER_RE.match(number):
		raise HTTPException(
			status_code=status.HTTP_400_BAD_REQUEST,
			detail="Locomotive number must be 4 to 10 digits.",
		)
	return number


def canonical_model_and_technology(loco_model: Optional[str], technology: Optional[str] = None) -> tuple[str, str]:
	model = _CREATABLE_BY_KEY.get(normalize_loco_model(loco_model or ""))
	if model is None:
		raise HTTPException(
			status_code=status.HTTP_400_BAD_REQUEST,
			detail=f"Unsupported locomotive model. Choose one of: {', '.join(CREATABLE_LOCO_MODELS)}.",
		)
	expected = LOCO_TECHNOLOGY[model]
	if technology is not None and technology.strip().upper().replace("-", "_").replace(" ", "_") != expected:
		raise HTTPException(
			status_code=status.HTTP_400_BAD_REQUEST,
			detail=f"Technology does not match model {model}: {model} is {expected}.",
		)
	return model, expected


def _validate_locomotive_model(loco_model: str):
	if resolve_technology_for_loco_model(loco_model) is None:
		raise HTTPException(
			status_code=status.HTTP_400_BAD_REQUEST,
			detail="Invaild Locomotive Model"
		)


def _count(db: Session, sql: str, **params) -> int:
	return int(db.execute(text(sql), params).scalar() or 0)


def _has_table(db: Session, name: str) -> bool:
	return sa_inspect(db.get_bind()).has_table(name)


def locomotive_usage(db: Session, loco: Locomotive) -> dict:
	"""Every reference to this locomotive, by id (BL) and by number (Operations Dashboard). The OD
	tables live in the same rdcms database but are not BL models, so they are read with plain SQL and
	skipped where they do not exist (e.g. BL's own test database)."""
	usage = {
		"checksheets": db.query(ChecksheetHeader).filter(ChecksheetHeader.locomotive_id == loco.id).count(),
		"minor_section_signoffs": _count(db, "SELECT count(*) FROM minor_inspection_section_signoff WHERE locomotive_id = :i", i=loco.id)
		if _has_table(db, "minor_inspection_section_signoff") else 0,
		"shed_visits": 0,
		"open_shed_visits": 0,
		"deleted_visit_records": 0,
	}
	if _has_table(db, "shed_visits"):
		usage["shed_visits"] = _count(db, "SELECT count(*) FROM shed_visits WHERE loco_number = :n", n=loco.loco_number)
		usage["open_shed_visits"] = _count(
			db, "SELECT count(*) FROM shed_visits WHERE loco_number = :n AND status IN ('IN_SHED', 'READY')", n=loco.loco_number)
	if _has_table(db, "admin_deletion_event"):
		usage["deleted_visit_records"] = _count(db, "SELECT count(*) FROM admin_deletion_event WHERE loco_number = :n", n=loco.loco_number)
	return usage


def _is_referenced(usage: dict) -> bool:
	return any(usage[k] for k in ("checksheets", "minor_section_signoffs", "shed_visits", "deleted_visit_records"))


def snapshot(loco: Locomotive) -> dict:
	return {"loco_number": loco.loco_number, "loco_model": loco.loco_model, "technology": loco.technology, "is_active": loco.is_active}


def _commit_or_conflict(db: Session) -> None:
	try:
		db.commit()
	except IntegrityError:
		db.rollback()
		raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Locomotive already exists")


def create_locomotive(db: Session, loco: LocomotiveCreate):
	number = normalize_loco_number(loco.loco_number)
	model, technology = canonical_model_and_technology(loco.loco_model, getattr(loco, "technology", None))
	if db.query(Locomotive).filter(Locomotive.loco_number == number).first():
		raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Locomotive already exists")
	new_loco = Locomotive(loco_number=number, loco_model=model, technology=technology, is_active=True)
	db.add(new_loco)
	_commit_or_conflict(db)
	db.refresh(new_loco)
	return new_loco


def get_all_locomotives(db: Session, search: Optional[str] = None, current_user: Optional[User] = None):
	query = db.query(Locomotive)
	if search:
		query = query.filter(Locomotive.loco_number.startswith(search))

	# Locomotive managers (Admin, SHIFT/PPIO Supervisors) maintain the whole master, so they see all
	# of it; every other Supervisor keeps the section-scoped view below.
	if current_user is not None and section_capability.can_manage_locomotives(current_user):
		return query.order_by(Locomotive.loco_number).all()

	scoped_section_id = supervisor_section_id(current_user) if current_user else None
	if scoped_section_id is not None:
		# Locomotive has no section_id of its own - "belongs to a section" means it has at least
		# one checksheet against that section (see Module 27.5).
		query = (
			query.join(ChecksheetHeader, ChecksheetHeader.locomotive_id == Locomotive.id)
			.filter(ChecksheetHeader.section_id == scoped_section_id)
			.distinct()
		)

	return query.all()


def get_locomotive(db: Session, loco_number: str, current_user: Optional[User] = None):
	loco = db.query(Locomotive).filter(
		Locomotive.loco_number == loco_number
	).first()

	if not loco:
		raise HTTPException(
			status_code=status.HTTP_404_NOT_FOUND,
			detail="Locomotive not found"
		)

	if current_user is not None and section_capability.can_manage_locomotives(current_user):
		return loco

	scoped_section_id = supervisor_section_id(current_user) if current_user else None
	if scoped_section_id is not None:
		belongs = (
			db.query(ChecksheetHeader)
			.filter(
				ChecksheetHeader.locomotive_id == loco.id,
				ChecksheetHeader.section_id == scoped_section_id
			)
			.first()
		)
		if belongs is None:
			raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

	return loco


def _get_or_404(db: Session, loco_id: int) -> Locomotive:
	loco = db.query(Locomotive).filter(Locomotive.id == loco_id).first()
	if not loco:
		raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Locomotive not found")
	return loco


def update_locomotive(db: Session, loco_id: int, loco_update: LocomotiveUpdate, current_user: Optional[User] = None):
	"""Correct a locomotive's number / model. Returns (locomotive, before_snapshot)."""
	loco = _get_or_404(db, loco_id)
	before = snapshot(loco)

	number = normalize_loco_number(loco_update.loco_number)
	model_changes = normalize_loco_model(loco_update.loco_model or "") != normalize_loco_model(loco.loco_model)
	model, technology = (
		canonical_model_and_technology(loco_update.loco_model, loco_update.technology)
		if (model_changes or loco_update.technology is not None or number != loco.loco_number)
		else (loco.loco_model, loco.technology)
	)

	active_change = loco_update.is_active is not None and bool(loco_update.is_active) != bool(loco.is_active)
	if active_change and not section_capability.can_administer_locomotives(current_user):
		raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an Admin can deactivate or reactivate a locomotive.")

	usage = None
	if number != loco.loco_number:
		usage = locomotive_usage(db, loco)
		if _is_referenced(usage):
			raise HTTPException(
				status_code=status.HTTP_409_CONFLICT,
				detail=f"Locomotive {loco.loco_number} already has shed visits or checksheets, so its number cannot be changed.",
			)
		if db.query(Locomotive).filter(Locomotive.loco_number == number, Locomotive.id != loco_id).first():
			raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Locomotive already exists")

	if model != loco.loco_model or technology != loco.technology:
		usage = usage or locomotive_usage(db, loco)
		if usage["open_shed_visits"]:
			raise HTTPException(
				status_code=status.HTTP_409_CONFLICT,
				detail=f"Locomotive {loco.loco_number} is in shed; its model cannot change until the visit is closed.",
			)

	if active_change and not loco_update.is_active:
		usage = usage or locomotive_usage(db, loco)
		if usage["open_shed_visits"]:
			raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Locomotive {loco.loco_number} is in shed and cannot be deactivated.")

	loco.loco_number = number
	loco.loco_model = model
	loco.technology = technology
	if active_change:
		loco.is_active = bool(loco_update.is_active)
	_commit_or_conflict(db)
	db.refresh(loco)
	return loco, before


def set_locomotive_active(db: Session, loco_id: int, active: bool):
	"""Admin-only deactivate / reactivate. Returns (locomotive, before_snapshot)."""
	loco = _get_or_404(db, loco_id)
	before = snapshot(loco)
	if not active and locomotive_usage(db, loco)["open_shed_visits"]:
		raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Locomotive {loco.loco_number} is in shed and cannot be deactivated.")
	loco.is_active = active
	db.commit()
	db.refresh(loco)
	return loco, before


def delete_locomotive(db: Session, loco_id: int):
	"""Admin-only. Only a locomotive nothing refers to may be deleted - otherwise deactivate it."""
	loco = _get_or_404(db, loco_id)
	if _is_referenced(locomotive_usage(db, loco)):
		raise HTTPException(
			status_code=status.HTTP_409_CONFLICT,
			detail=f"Locomotive {loco.loco_number} has shed visits or checksheets and cannot be deleted; deactivate it instead.",
		)
	before = snapshot(loco)
	db.delete(loco)
	db.commit()
	return {"message": "Locomotive deleted successfully"}, before
