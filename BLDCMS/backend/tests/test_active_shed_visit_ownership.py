"""Production-reset phase: a NEW checksheet must belong to a CURRENT ACTIVE shed visit.

Exercises the real checksheet_service._ensure_active_shed_visit_ownership through the real
create_checksheet (the conftest autouse bypass is opted out of via @pytest.mark.real_visit_ownership),
including every rejection path and the Major (IOH/TOH) blocker.

Same in-memory SQLite pattern as the rest of the suite - no production database is touched.
"""

from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability  # noqa: F401
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.notification import Notification  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import ChecksheetHeaderCreate
from app.schemas.shed_visit import ActiveShedVisitResponse
from app.services import checksheet_service as service_module
from app.services.checksheet_service import create_checksheet, get_checksheet_list

pytestmark = pytest.mark.real_visit_ownership

VISIT_ID = 55
LOCO_NUMBER = "39126"


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


def _visit(shed_visit_id=VISIT_ID, loco_number=LOCO_NUMBER, family="MINOR", variant="IA"):
    return ActiveShedVisitResponse(
        shed_visit_id=shed_visit_id,
        loco_number=loco_number,
        schedule_family=family,
        schedule_variant=variant,
        status="IN_SHED",
        arrival_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        locomotive_type="WAG9HC",
        technology="3_PHASE",
    )


@pytest.fixture()
def active_visits(monkeypatch):
    """The stand-in for Operations Dashboard's active-visit list. Mutate to reshape the world."""
    visits = [_visit()]
    monkeypatch.setattr(
        service_module, "list_active_shed_visits", lambda db, schedule_family=None: list(visits)
    )
    return visits


def _fixtures(db_session):
    user = User(
        employee_id="TEC1", name="Tech", mobile="9000000001", email=None,
        password_hash="x", role="Admin", is_active=True,
    )
    db_session.add(user)
    db_session.add(Locomotive(id=1, loco_number=LOCO_NUMBER, loco_model="WAG9HC",
                              technology="3_PHASE", is_active=True))
    db_session.add(Locomotive(id=2, loco_number="39999", loco_model="WAG9HC",
                              technology="3_PHASE", is_active=True))
    db_session.add(Section(id=1, name="M4-HR"))
    db_session.commit()
    db_session.add(ChecksheetTemplate(
        id=1, template_code="TMPL-1", version=1, equipment_id=None, section_id=1,
        technology="3_PHASE", template_name="Common Page", is_active=True,
    ))
    db_session.commit()
    db_session.refresh(user)
    return user


def _payload(**overrides):
    fields = dict(
        locomotive_id=1, section_id=1, template_id=1, work_type="IA", values=[],
        shed_visit_id=VISIT_ID, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="SCHEDULE_INSPECTION",
    )
    fields.update(overrides)
    return ChecksheetHeaderCreate(**fields)


# ------------------------------------------------------------------- happy path --

def test_checksheet_for_an_active_visit_is_created_and_carries_visit_context(db_session, active_visits):
    user = _fixtures(db_session)
    result = create_checksheet(db_session, _payload(), user)

    assert result["shed_visit_id"] == VISIT_ID
    assert result["schedule_family"] == "MINOR"
    assert result["schedule_variant"] == "IA"
    row = db_session.query(ChecksheetHeader).one()
    assert row.shed_visit_id == VISIT_ID
    assert row.locomotive_id == 1


# ------------------------------------------------------------------- rejections --

def test_legacy_creation_without_a_shed_visit_is_rejected(db_session, active_visits):
    """The core rule of the reset: no more uncorrelated loco/template-only checksheets."""
    user = _fixtures(db_session)
    payload = _payload(shed_visit_id=None, schedule_family=None, schedule_variant=None,
                       workflow_stage_type=None)

    with pytest.raises(HTTPException) as exc:
        create_checksheet(db_session, payload, user)

    assert exc.value.status_code == 400
    assert "must belong to an active shed visit" in exc.value.detail
    assert db_session.query(ChecksheetHeader).count() == 0


def test_unknown_visit_is_rejected(db_session, active_visits):
    user = _fixtures(db_session)
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db_session, _payload(shed_visit_id=999), user)
    assert exc.value.status_code == 400
    assert "not an active shed visit" in exc.value.detail
    assert db_session.query(ChecksheetHeader).count() == 0


def test_visit_that_is_no_longer_active_is_rejected(db_session, active_visits):
    """A departed loco's visit drops out of the active list - checksheets must stop being accepted."""
    user = _fixtures(db_session)
    active_visits.clear()

    with pytest.raises(HTTPException) as exc:
        create_checksheet(db_session, _payload(), user)
    assert exc.value.status_code == 400
    assert "not an active shed visit" in exc.value.detail


def test_locomotive_not_matching_the_visit_is_rejected(db_session, active_visits):
    """Stops a checksheet being filed against visit X while naming a different locomotive."""
    user = _fixtures(db_session)
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db_session, _payload(locomotive_id=2), user)
    assert exc.value.status_code == 400
    assert "Locomotive mismatch" in exc.value.detail
    assert db_session.query(ChecksheetHeader).count() == 0


def test_schedule_variant_not_matching_the_visit_is_rejected(db_session, active_visits):
    """Schedule is owned by the shed visit; a client may not declare a different one."""
    user = _fixtures(db_session)
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db_session, _payload(schedule_variant="IB"), user)
    assert exc.value.status_code == 400
    assert "Schedule mismatch" in exc.value.detail


def test_ownership_gate_runs_before_any_other_validation(db_session, active_visits):
    """A bad template id must not mask the ownership failure - the gate is checked first."""
    user = _fixtures(db_session)
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db_session, _payload(shed_visit_id=None, schedule_family=None,
                                               schedule_variant=None, workflow_stage_type=None,
                                               template_id=424242), user)
    assert "must belong to an active shed visit" in exc.value.detail


# ------------------------------------------------------- MAJOR (IOH/TOH) blocker --

def test_major_visit_cannot_be_declared_on_a_checksheet(db_session, active_visits):
    """Part M: Major has no legal representation on checksheet_header.

    schedule_family is constrained to MINOR (Pydantic VALID_SCHEDULE_FAMILIES and the DB CHECK
    chk_checksheet_schedule_family), so a MAJOR visit cannot even be expressed in the payload.
    Combined with the all-or-none rule, that makes shed_visit_id unreachable for Major - which is
    why Major creation is blocked outright rather than silently persisted uncorrelated.
    """
    with pytest.raises(ValidationError):
        _payload(schedule_family="MAJOR", schedule_variant="IOH")


def test_major_loco_in_shed_cannot_get_a_checksheet_by_any_route(db_session, active_visits):
    """An IOH visit is genuinely active, yet no legal payload exists for it."""
    user = _fixtures(db_session)
    active_visits[:] = [_visit(family="MAJOR", variant="IOH")]

    # The only payload the schema permits declares MINOR/IA, which the visit contradicts.
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db_session, _payload(), user)
    assert "Schedule mismatch" in exc.value.detail
    assert db_session.query(ChecksheetHeader).count() == 0


# ------------------------------------------------ configuration must be untouched --

def test_rejected_creation_never_touches_templates_or_master_data(db_session, active_visits):
    user = _fixtures(db_session)
    before = (
        db_session.query(ChecksheetTemplate).count(),
        db_session.query(Locomotive).count(),
        db_session.query(Section).count(),
        db_session.query(User).count(),
    )
    for payload in (
        _payload(shed_visit_id=None, schedule_family=None, schedule_variant=None, workflow_stage_type=None),
        _payload(shed_visit_id=999),
        _payload(locomotive_id=2),
    ):
        with pytest.raises(HTTPException):
            create_checksheet(db_session, payload, user)

    after = (
        db_session.query(ChecksheetTemplate).count(),
        db_session.query(Locomotive).count(),
        db_session.query(Section).count(),
        db_session.query(User).count(),
    )
    assert before == after
    assert db_session.query(ChecksheetHeader).count() == 0


# ----------------------------------------------------- no cross-visit collision --

def test_two_visits_for_the_same_loco_do_not_collide(db_session, active_visits):
    """Post-reset history starts clean; a later visit's work must never merge into an earlier one."""
    user = _fixtures(db_session)
    active_visits[:] = [_visit(shed_visit_id=55), _visit(shed_visit_id=56)]

    create_checksheet(db_session, _payload(shed_visit_id=55), user)
    create_checksheet(db_session, _payload(shed_visit_id=56), user)

    only_55 = get_checksheet_list(db_session, shed_visit_id=55, current_user=user)
    assert only_55["total"] == 1
    assert only_55["items"][0]["shed_visit_id"] == 55
