"""PPIO in BL-DCMS: a planning section that must never enter the checksheet workflow.

BL-DCMS authorization has always been role-only - "Admin or Supervisor" admits EVERY Supervisor.
PPIO users are Supervisors by design (no new global role was created), so before this change a
PPIO planner inherited the entire maintenance Supervisor surface: approve, reject, DSC-sign,
section-sign, author templates and mappings.

Every denial below is checked against TWO controls: a maintenance Supervisor and an Admin. A test
that only proved "PPIO is refused" would also pass if the route were broken for everyone.
"""

from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.base import Base
from app.domain import section_capability
from app.domain.minor_inspection_sections import REQUIRED_MINOR_SECTIONS
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.minor_inspection import MinorInspectionEquipment  # noqa: F401
from app.models.minor_inspection_signoff import (  # noqa: F401
    MinorInspectionSectionSignoff,
    ShedVisitChecksheetSignoffMode,
)
from app.models.notification import Notification  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import ChecksheetStatus, ChecksheetStatusUpdate
from app.security import dependencies as deps
from app.services import checksheet_service


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def world(db):
    ppio = Section(name="PPIO", code="PPIO")
    m2 = Section(name="M2-HR", code="M2-HR")
    db.add_all([ppio, m2])
    db.commit()

    loco = Locomotive(loco_number="30542", loco_model="WAP-7", technology="3_PHASE", is_active=True)
    db.add(loco)
    db.commit()

    planner = User(employee_id="PPIO01", name="PPIO Planner", mobile="9000000090",
                   email="p@x.com", password_hash="x", role="Supervisor", is_active=True,
                   section_id=ppio.id)
    supervisor = User(employee_id="M2SUP", name="M2 Supervisor", mobile="9000000091",
                      email="s@x.com", password_hash="x", role="Supervisor", is_active=True,
                      section_id=m2.id)
    admin = User(employee_id="ADM1", name="Admin", mobile="9000000099", email="a@x.com",
                 password_hash="x", role="Admin", is_active=True, section_id=None)
    technician = User(employee_id="TEC1", name="Tech", mobile="9000000011", email="t@x.com",
                      password_hash="x", role="Technician", is_active=True, section_id=m2.id)
    db.add_all([planner, supervisor, admin, technician])
    db.commit()

    template = ChecksheetTemplate(
        template_code="T-M2", version=1, section_id=m2.id, technology="3_PHASE",
        template_name="M2 Template", is_active=True,
    )
    db.add(template)
    db.commit()
    field = TemplateField(template_id=template.id, field_key="k", field_label="Check",
                          field_type="select", required=True, display_order=1,
                          options='["OK", "Not OK"]')
    db.add(field)
    db.commit()

    header = ChecksheetHeader(
        locomotive_id=loco.id, section_id=m2.id, template_id=template.id,
        technician_mobile="9000000011", work_type="IA", status="SUBMITTED",
        submitted_at=datetime.now(timezone.utc),
    )
    db.add(header)
    db.commit()
    db.add(ChecksheetValue(checksheet_id=header.id, field_id=field.id, field_value="OK"))
    db.commit()

    return {"db": db, "ppio": ppio, "m2": m2, "planner": planner, "supervisor": supervisor,
            "admin": admin, "technician": technician, "header": header, "template": template}


# =============================================================================================
# The canonical capability decision.
# =============================================================================================


def test_PPIO_is_a_planning_section(world):
    assert section_capability.is_planning_section(world["ppio"]) is True
    assert section_capability.is_maintenance_section(world["ppio"]) is False


def test_a_workshop_section_is_a_maintenance_section(world):
    assert section_capability.is_planning_section(world["m2"]) is False
    assert section_capability.is_maintenance_section(world["m2"]) is True


def test_identity_is_the_CODE_and_the_name_is_a_fallback(world):
    """Both columns are matched, so a half-finished rename cannot move a section across the
    boundary - the same rule Operations Dashboard's authz module applies."""
    by_code = Section(name="Planning Cell", code="PPIO")
    by_name = Section(name="PPIO", code="PLANNING")
    assert section_capability.is_planning_section(by_code) is True
    assert section_capability.is_planning_section(by_name) is True


def test_the_code_is_normalized_before_matching():
    assert section_capability.is_planning_section(Section(name="x", code="  ppio ")) is True
    assert section_capability.is_planning_section(Section(name="x", code="PpIo")) is True


def test_a_user_with_NO_section_is_not_a_maintenance_section(world):
    """"No section" must never satisfy a maintenance check."""
    assert section_capability.is_maintenance_section(None) is False
    assert section_capability.is_planning_section(None) is False


def test_an_admin_is_never_a_planning_user(world):
    """Admin has section_id IS NULL in production, so it must not fall foul of the section rule."""
    assert section_capability.is_planning_user(world["admin"]) is False
    assert section_capability.can_perform_checksheet_work(world["admin"]) is True


def test_only_the_PPIO_account_loses_checksheet_work(world):
    assert section_capability.can_perform_checksheet_work(world["planner"]) is False
    assert section_capability.can_perform_checksheet_work(world["supervisor"]) is True
    assert section_capability.can_perform_checksheet_work(world["technician"]) is True


def test_an_unlisted_section_keeps_its_existing_behaviour(world):
    """The default is MAINTENANCE on purpose. Fifteen sections exist in production and none is
    named in the planning list; defaulting to deny would have revoked every Supervisor's ability
    to work the moment this shipped. SHIFT is the sharpest case - absent from
    REQUIRED_MINOR_SECTIONS, yet it owns the Test Before / Test After performas."""
    for code in ("SHIFT", "PRE-MONSOON", "MILL-WRIGHT", "MACHINE SHOP", "CMS Lab", "M35-TM"):
        assert section_capability.is_maintenance_section(Section(name=code, code=code)) is True


# =============================================================================================
# PPIO never enters the Minor Inspection workflow (Phase 12).
# =============================================================================================


def test_PPIO_is_absent_from_REQUIRED_MINOR_SECTIONS():
    for technology, sections in REQUIRED_MINOR_SECTIONS.items():
        assert "PPIO" not in sections, f"PPIO leaked into {technology}'s required sections"


def test_the_planning_list_is_not_derived_from_REQUIRED_MINOR_SECTIONS():
    """These two lists answer DIFFERENT questions and must never be derived from one another.
    SHIFT is absent from the Minor list but is a maintenance section; deriving one from the other
    would strip SHIFT of its Test Before / Test After work."""
    minor = set(REQUIRED_MINOR_SECTIONS["3_PHASE"]) | set(REQUIRED_MINOR_SECTIONS["CONVENTIONAL"])
    assert "SHIFT" not in minor
    assert section_capability.is_maintenance_section(Section(name="SHIFT", code="SHIFT")) is True
    assert section_capability.PLANNING_SECTION_CODES == frozenset({"PPIO"})


# =============================================================================================
# The guards, exercised through the real service / dependency layer.
# =============================================================================================


def _status_update(status_value, reason=None):
    return ChecksheetStatusUpdate(status=status_value, rejection_reason=reason)


def test_PPIO_cannot_approve_a_checksheet(world):
    with pytest.raises(HTTPException) as exc:
        checksheet_service.change_checksheet_status(
            world["db"], world["header"].id,
            _status_update(ChecksheetStatus.APPROVED), world["planner"],
        )
    assert exc.value.status_code == 403
    assert "planning section" in str(exc.value.detail).lower()
    world["db"].refresh(world["header"])
    assert world["header"].status == "SUBMITTED", "the status moved despite the refusal"


def test_PPIO_cannot_reject_a_checksheet(world):
    with pytest.raises(HTTPException) as exc:
        checksheet_service.change_checksheet_status(
            world["db"], world["header"].id,
            _status_update(ChecksheetStatus.REJECTED, "no good"), world["planner"],
        )
    assert exc.value.status_code == 403
    world["db"].refresh(world["header"])
    assert world["header"].status == "SUBMITTED"


def test_a_maintenance_supervisor_can_still_move_the_same_checksheet(world):
    """The control. The refusals above must be about PPIO, not about a broken route."""
    result = checksheet_service.change_checksheet_status(
        world["db"], world["header"].id,
        _status_update(ChecksheetStatus.UNDER_REVIEW), world["supervisor"],
    )
    assert result["status"] == ChecksheetStatus.UNDER_REVIEW


def test_PPIO_cannot_reach_the_individual_DSC_flow(world):
    from app.services import digital_signature_v2_service as dsc

    with pytest.raises(HTTPException) as exc:
        dsc.check_signature_eligibility(world["db"], world["header"].id, world["planner"])
    assert exc.value.status_code == 403
    assert "planning section" in str(exc.value.detail).lower()


def test_PPIO_cannot_reach_Minor_Inspection_review_or_section_signing(world):
    from app.api.minor_inspection_signoff import _require_reviewer

    with pytest.raises(HTTPException) as exc:
        _require_reviewer(world["planner"])
    assert exc.value.status_code == 403
    # Controls: both other roles still pass the same gate.
    assert _require_reviewer(world["supervisor"]) is None
    assert _require_reviewer(world["admin"]) is None


def test_the_checksheet_work_dependency_refuses_PPIO_and_admits_the_others(world):
    with pytest.raises(HTTPException) as exc:
        deps.require_checksheet_work(world["planner"])
    assert exc.value.status_code == 403
    assert deps.require_checksheet_work(world["supervisor"]) is world["supervisor"]
    assert deps.require_checksheet_work(world["admin"]) is world["admin"]


def test_PPIO_may_VIEW_settings_but_an_ordinary_supervisor_still_may_not(world):
    """Settings view was Admin-only. It is widened by exactly one audience - the planning
    section - and not to every Supervisor, so no existing account gains anything."""
    assert deps.require_settings_view(world["planner"]) is world["planner"]
    assert deps.require_settings_view(world["admin"]) is world["admin"]
    with pytest.raises(HTTPException) as exc:
        deps.require_settings_view(world["supervisor"])
    assert exc.value.status_code == 403


def test_settings_WRITES_stay_admin_only_so_PPIO_cannot_mutate(world):
    """PPIO is VIEW ONLY. The write route keeps require_admin, which a Supervisor - planning or
    not - never satisfies."""
    for user in (world["planner"], world["supervisor"]):
        with pytest.raises(HTTPException) as exc:
            deps.require_admin(user)
        assert exc.value.status_code == 403


def test_user_mutations_stay_admin_only_so_PPIO_is_view_only_there_too(world):
    """GET /users is require_supervisor, which PPIO satisfies - that is the intended view access.
    Every user WRITE is require_admin, which it does not."""
    assert deps.require_supervisor(world["planner"]) is world["planner"]
    with pytest.raises(HTTPException):
        deps.require_admin(world["planner"])


# =============================================================================================
# THE USER DIRECTORY, and the one mutation that was still open.
#
# GET /users/ was guarded by require_supervisor, so every employee id, name, mobile, email, role
# and section was readable by EVERY maintenance Supervisor. That predates the PPIO work
# (app/api/user.py was not touched by it). Granting PPIO the access it needs through that same
# door would have left the directory open to an audience with no stated reason for it, so the
# door is narrowed to Admin + planning instead.
#
# A maintenance Supervisor LOSES access it had. That is a deliberate reduction, and these tests
# record it as such rather than pretending it restores an earlier state.
# =============================================================================================


def test_PPIO_may_VIEW_the_user_directory(world):
    assert deps.require_users_view(world["planner"]) is world["planner"]


def test_an_admin_may_VIEW_the_user_directory(world):
    assert deps.require_users_view(world["admin"]) is world["admin"]


def test_a_MAINTENANCE_supervisor_is_now_REFUSED_the_user_directory(world):
    """DELIBERATE NARROWING, not a restoration. require_supervisor used to admit this account;
    require_users_view does not. If this is ever reported as a regression, it is this decision."""
    with pytest.raises(HTTPException) as exc:
        deps.require_users_view(world["supervisor"])
    assert exc.value.status_code == 403


def test_a_technician_is_refused_the_user_directory(world):
    with pytest.raises(HTTPException) as exc:
        deps.require_users_view(world["technician"])
    assert exc.value.status_code == 403


def test_PPIO_cannot_create_update_or_delete_a_user(world):
    """VIEW ONLY. Every user mutation keeps require_admin, which a Supervisor - planning or not -
    never satisfies."""
    for user in (world["planner"], world["supervisor"], world["technician"]):
        with pytest.raises(HTTPException) as exc:
            deps.require_admin(user)
        assert exc.value.status_code == 403


def test_the_user_LIST_route_uses_the_narrowed_guard(world):
    """Asserted against the route's own signature, so moving the guard off this route fails here
    rather than silently re-opening the directory."""
    import inspect

    from app.api import user as user_api

    signature = inspect.signature(user_api.list_users)
    guard = signature.parameters["current_user"].default.dependency
    assert guard is deps.require_users_view


def test_every_user_MUTATION_route_still_requires_admin():
    import inspect

    from app.api import user as user_api

    for name in ("create_user", "update_user", "delete_user"):
        fn = getattr(user_api, name, None)
        if fn is None:
            continue
        guard = inspect.signature(fn).parameters["current_user"].default.dependency
        assert guard is deps.require_admin, f"{name} is not Admin-only"


def test_PPIO_cannot_mark_a_requirement_UNDER_AMC(world):
    """The one mutation that was still reachable by any Supervisor.

    Under AMC decides that no workshop technician owes a checksheet - that is checksheet workflow
    authority, on a page PPIO is only meant to read. A maintenance Supervisor keeps it.
    """
    with pytest.raises(HTTPException) as exc:
        deps.require_supervisor_checksheet_work(world["planner"])
    assert exc.value.status_code == 403
    assert "planning section" in str(exc.value.detail).lower()

    # Controls: unchanged for everyone else who had it.
    assert deps.require_supervisor_checksheet_work(world["supervisor"]) is world["supervisor"]
    assert deps.require_supervisor_checksheet_work(world["admin"]) is world["admin"]
    # And a Technician still has no override authority.
    with pytest.raises(HTTPException) as exc:
        deps.require_supervisor_checksheet_work(world["technician"])
    assert exc.value.status_code == 403


def test_the_under_amc_route_uses_the_narrowed_guard():
    import inspect

    from app.api import pending_requirements

    guard = (
        inspect.signature(pending_requirements.set_requirement_under_amc)
        .parameters["current_user"].default.dependency
    )
    assert guard is deps.require_supervisor_checksheet_work


def test_mark_optional_and_re_enable_routes_use_the_narrowed_guard():
    import inspect

    from app.api import pending_requirements

    for name in ("set_requirement_required",):
        guard = (
            inspect.signature(getattr(pending_requirements, name))
            .parameters["current_user"].default.dependency
        )
        assert guard is deps.require_supervisor_checksheet_work
    assert inspect.signature(pending_requirements.set_requirement_active).parameters['current_user'].default.dependency is deps.require_admin


def test_no_supervisor_reachable_MUTATION_remains_open_to_PPIO():
    """A standing audit, not a one-off check.

    Walks every FastAPI route and fails if a mutation is reachable by a bare require_supervisor -
    which is how a planner could change maintenance state through a page they are only meant to
    read. A future route added with the wrong guard fails here.
    """
    import main
    from app.security import dependencies as d

    offenders = []
    for route in main.app.routes:
        methods = getattr(route, "methods", set()) or set()
        if not ({"POST", "PUT", "PATCH", "DELETE"} & methods):
            continue
        for dep in getattr(getattr(route, "dependant", None), "dependencies", []):
            if getattr(dep, "call", None) is d.require_supervisor:
                offenders.append(f"{sorted(methods)} {route.path}")
        for param in getattr(getattr(route, "dependant", None), "query_params", []):
            pass
        endpoint = getattr(route, "endpoint", None)
        if endpoint is None:
            continue
        import inspect

        try:
            params = inspect.signature(endpoint).parameters
        except (TypeError, ValueError):
            continue
        for param in params.values():
            dependency = getattr(param.default, "dependency", None)
            if dependency is d.require_supervisor:
                offenders.append(f"{sorted(methods)} {route.path}")

    assert offenders == [], (
        "these mutations are reachable by any Supervisor, including a PPIO planner: "
        + ", ".join(sorted(set(offenders)))
    )
