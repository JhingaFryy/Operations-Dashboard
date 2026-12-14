"""Values for checking points the visit's schedule does not include.

THE PRODUCTION DEFECT
A Minor Inspection checkpoint scheduled for IA0/IC/IC0 only is not part of an IA or IB visit's
checksheet. The template endpoint omits it when the client names the visit's variant; a client that
does not name it renders the checkpoint anyway and sends a value back. The backend refused the whole
request - "Values supplied for checkpoints that do not apply to schedule IB" - so creating or
submitting that checksheet was impossible from such a device, which reached the shed floor as
"Unable to submit the checksheet".

It looked equipment-specific because it only bites where a template HAS a variant-specific
checkpoint AND the visit's variant excludes it (97 of 189 active Minor templates, 12 sections);
the same device worked normally on every template whose checkpoints all apply.

The fix: such a value is DROPPED, never stored and never fatal, and the drop is logged with the
identity so it stays auditable. What is NOT relaxed: the frozen work package still decides which
equipment may be worked, the schedule still decides which checkpoints are required, and a value for
another template's field is still refused.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.base import Base
from app.models.checksheet_template import ChecksheetTemplate
from app.models.minor_inspection import (
    MinorInspectionCheckpoint,
    MinorInspectionCheckpointSchedule,
    MinorInspectionEquipment,
)
from app.models.section import Section
from app.models.template_field import TemplateField
from app.models.user_session import UserSession  # noqa: F401 - mapper registration
from app.services import minor_inspection_service

TEMPLATE = 243
SLOT = 24
ALL_VARIANTS = ("IA", "IA0", "IB", "IC", "IC0")
LATE_VARIANTS = ("IA0", "IC", "IC0")


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def world(db):
    """The real M2-HR "D - Meter panel" shape: cp_01 every variant, cp_02 IA0/IC/IC0 only."""
    db.add(Section(id=8, name="M2-HR"))
    db.add(MinorInspectionEquipment(id=SLOT, section_id=8, technology="3_PHASE", source_code="D",
                                    source_code_is_printed=True, name="Meter panel", display_order=4,
                                    is_active=True))
    db.add(ChecksheetTemplate(id=TEMPLATE, template_code="MINSP-M2HR-3PH-D", version=1,
                              section_id=8, technology="3_PHASE", template_name="D - Meter panel",
                              is_active=True, minor_inspection_equipment_id=SLOT))
    db.commit()
    db.add_all([
        TemplateField(id=19642, template_id=TEMPLATE, field_key="cp_01", field_label="Checkpoint 1",
                      field_type="select", options="Ensured, Not Ensured", display_order=1,
                      required=True, is_active=True, page_number=1),
        TemplateField(id=19643, template_id=TEMPLATE, field_key="cp_02", field_label="Checkpoint 2",
                      field_type="select", options="Ensured, Not Ensured", display_order=2,
                      required=True, is_active=True, page_number=1),
    ])
    db.commit()
    db.add_all([
        MinorInspectionCheckpoint(id=75, minor_inspection_equipment_id=SLOT, template_id=TEMPLATE,
                                  template_field_id=19642, source_serial_no="1", display_order=1),
        MinorInspectionCheckpoint(id=76, minor_inspection_equipment_id=SLOT, template_id=TEMPLATE,
                                  template_field_id=19643, source_serial_no="2", display_order=2),
    ])
    db.commit()
    for variant in ALL_VARIANTS:
        db.add(MinorInspectionCheckpointSchedule(checkpoint_id=75, schedule_variant=variant))
    for variant in LATE_VARIANTS:
        db.add(MinorInspectionCheckpointSchedule(checkpoint_id=76, schedule_variant=variant))
    db.commit()
    return db


class Value:
    """The shape the create/update payloads carry."""
    def __init__(self, field_id, value):
        self.field_id, self.value = field_id, value


# ================================================================= the failing case, now tolerated ==

@pytest.mark.parametrize("variant", ["IA", "IB"])
def test_an_out_of_schedule_checkpoint_is_dropped_not_refused(world, variant):
    """The M2-HR case: an IB visit, a client that rendered the IA0/IC/IC0-only checkpoint."""
    dropped = minor_inspection_service.ensure_values_within_scope(
        world, TEMPLATE, variant, [Value(19642, "Ensured"), Value(19643, "Ensured")])

    assert dropped == {19643}, "only the checkpoint outside this schedule is dropped"


@pytest.mark.parametrize("variant", ["IA", "IB"])
def test_an_empty_out_of_schedule_value_is_dropped_too(world, variant):
    """An older client seeds every rendered checkpoint with an empty string."""
    assert minor_inspection_service.ensure_values_within_scope(
        world, TEMPLATE, variant, [Value(19642, "Ensured"), Value(19643, "")]) == {19643}


@pytest.mark.parametrize("variant", LATE_VARIANTS)
def test_nothing_is_dropped_when_every_checkpoint_applies(world, variant):
    """IA0/IC/IC0 visits include both checkpoints - the same device always worked here."""
    assert minor_inspection_service.ensure_values_within_scope(
        world, TEMPLATE, variant, [Value(19642, "Ensured"), Value(19643, "Ensured")]) == set()


def test_a_correctly_scoped_client_drops_nothing(world):
    assert minor_inspection_service.ensure_values_within_scope(
        world, TEMPLATE, "IB", [Value(19642, "Ensured")]) == set()


def test_the_required_set_never_includes_the_dropped_checkpoint(world):
    """A dropped checkpoint must not then be demanded at submit time - that would just move the
    failure. applicable_field_ids is the single source both rules read."""
    applicable = minor_inspection_service.applicable_field_ids(world, TEMPLATE, "IB")
    assert applicable == {19642}
    assert 19643 not in applicable


def test_bare_field_ids_are_still_accepted(world):
    """Callers that pass ids rather than values keep working."""
    assert minor_inspection_service.ensure_values_within_scope(world, TEMPLATE, "IB", [19642, 19643]) == {19643}


def test_a_non_minor_template_is_untouched(world, db):
    """No restriction exists for a template that is not Minor Inspection equipment."""
    db.add(ChecksheetTemplate(id=900, template_code="3PH-TBTA", version=1, section_id=8,
                              technology="3_PHASE", template_name="TB/TA", is_active=True))
    db.commit()
    assert minor_inspection_service.ensure_values_within_scope(db, 900, "IB", [Value(1, "x")]) == set()


def test_an_inactive_field_that_is_still_scheduled_is_not_dropped(world, db):
    """Pre-existing tolerance, unchanged: a checkpoint an Admin deactivated after a draft was
    opened is a deactivation, not a schedule violation."""
    field = db.get(TemplateField, 19642)
    field.is_active = False
    db.commit()
    assert minor_inspection_service.ensure_values_within_scope(
        db, TEMPLATE, "IB", [Value(19642, "Ensured")]) == set()


def test_the_schedule_boundary_still_holds_for_every_variant(world):
    """The checkpoint is dropped for exactly the variants it is not scheduled for - no wider."""
    for variant in ALL_VARIANTS:
        dropped = minor_inspection_service.ensure_values_within_scope(
            world, TEMPLATE, variant, [Value(19642, "x"), Value(19643, "x")])
        assert dropped == (set() if variant in LATE_VARIANTS else {19643}), variant


# ========================================================= end to end: create, persist, resubmit ==

@pytest.fixture()
def visit_world(world, monkeypatch):
    """The world plus everything create_checksheet needs: a locomotive, a technician, an active
    visit and a frozen work package that pins this slot."""
    from datetime import datetime, timezone

    from app.models.locomotive import Locomotive
    from app.models.user import User
    from app.schemas.shed_visit import ActiveShedVisitResponse
    from app.services import checksheet_service, frozen_work_package, shed_visit_service

    db = world
    db.add(Locomotive(id=1, loco_number="39028", loco_model="WAG9HC", technology="3_PHASE", is_active=True))
    db.add(User(id=1, employee_id="T1", name="Tech", mobile="9000000001", email=None,
                password_hash="x", role="Technician", is_active=True, section_id=8))
    db.commit()

    visit = ActiveShedVisitResponse(
        shed_visit_id=36, loco_number="39028", schedule_family="MINOR", schedule_variant="IB",
        status="IN_SHED", arrival_at=datetime.now(timezone.utc),
        locomotive_type="WAG9HC", technology="3_PHASE",
    )
    monkeypatch.setattr(checksheet_service, "list_active_shed_visits", lambda db_, schedule_family=None: [visit])
    monkeypatch.setattr(shed_visit_service, "list_active_shed_visits", lambda db_, schedule_family=None: [visit])
    monkeypatch.setattr(checksheet_service, "record_stage_started", lambda *a, **k: None)
    monkeypatch.setattr(checksheet_service, "reconcile_shed_visit", lambda *a, **k: None)
    package = frozen_work_package.FrozenPackage(
        frozen=True, configuration_complete=True,
        requirements=(frozen_work_package.FrozenRequirement(
            1, "SCHEDULE_INSPECTION", TEMPLATE, None, True, True, SLOT),),
    )
    monkeypatch.setattr(frozen_work_package, "fetch", lambda visit_id: package)
    return db, db.get(User, 1)


def _payload(status, values):
    from app.schemas.checksheet_header import ChecksheetHeaderCreate

    return ChecksheetHeaderCreate(
        locomotive_id=1, section_id=8, equipment_id=None, template_id=TEMPLATE, work_type="IB",
        status=status, shed_visit_id=36, schedule_family="MINOR", schedule_variant="IB",
        workflow_stage_type="SCHEDULE_INSPECTION", values=values,
    )


@pytest.mark.parametrize("status", ["DRAFT", "SUBMITTED"])
def test_an_old_client_payload_is_accepted_end_to_end(visit_world, status):
    """Before the fix this was HTTP 400 and the technician could not file the checksheet at all."""
    from app.models.checksheet_value import ChecksheetValue
    from app.services import checksheet_service

    db, user = visit_world
    result = checksheet_service.create_checksheet(
        db, _payload(status, [{"field_id": 19642, "value": "Ensured"},
                              {"field_id": 19643, "value": "Ensured"}]), user)

    assert result["status"] == status
    stored = db.query(ChecksheetValue).filter(ChecksheetValue.checksheet_id == result["id"]).all()
    assert {v.field_id for v in stored} == {19642}, "the out-of-schedule checkpoint is not stored"
    assert db.query(ChecksheetValue).filter(ChecksheetValue.field_id == 19643).count() == 0


def test_a_correctly_scoped_client_is_unaffected(visit_world):
    from app.models.checksheet_value import ChecksheetValue
    from app.services import checksheet_service

    db, user = visit_world
    result = checksheet_service.create_checksheet(
        db, _payload("SUBMITTED", [{"field_id": 19642, "value": "Ensured"}]), user)

    stored = db.query(ChecksheetValue).filter(ChecksheetValue.checksheet_id == result["id"]).all()
    assert {v.field_id for v in stored} == {19642}


def test_the_drop_is_logged_with_the_identity(visit_world, caplog):
    import logging

    from app.services import checksheet_service

    db, user = visit_world
    with caplog.at_level(logging.WARNING, logger="app.checksheet"):
        checksheet_service.create_checksheet(
            db, _payload("DRAFT", [{"field_id": 19642, "value": "Ensured"},
                                   {"field_id": 19643, "value": ""}]), user)

    line = next(r.getMessage() for r in caplog.records
                if "CHECKSHEET_VALUES_OUT_OF_SCHEDULE_DROPPED" in r.getMessage())
    for fragment in ("visit=36", "template=243", "slot=24", "section=8", "variant=IB", "field_ids=[19643]"):
        assert fragment in line, fragment
    assert "Ensured" not in line, "values are never logged"


def test_a_second_checksheet_for_the_same_slot_is_still_refused(visit_world):
    """The slot identity is untouched by this fix."""
    from fastapi import HTTPException

    from app.services import checksheet_service

    db, user = visit_world
    checksheet_service.create_checksheet(
        db, _payload("SUBMITTED", [{"field_id": 19642, "value": "Ensured"}]), user)

    with pytest.raises(HTTPException) as exc:
        checksheet_service.create_checksheet(
            db, _payload("DRAFT", [{"field_id": 19642, "value": "Ensured"}]), user)
    assert exc.value.status_code == 409


def test_work_outside_the_frozen_package_is_still_refused(visit_world, monkeypatch):
    """The frozen-package boundary is not weakened."""
    from fastapi import HTTPException

    from app.services import checksheet_service, frozen_work_package

    db, user = visit_world
    monkeypatch.setattr(frozen_work_package, "fetch",
                        lambda visit_id: frozen_work_package.FrozenPackage(
                            frozen=True, configuration_complete=True, requirements=()))

    with pytest.raises(HTTPException) as exc:
        checksheet_service.create_checksheet(
            db, _payload("DRAFT", [{"field_id": 19642, "value": "Ensured"}]), user)
    assert exc.value.status_code == 400
    assert exc.value.detail["code"] == "NOT_IN_FROZEN_WORK_PACKAGE"


def test_a_value_for_another_templates_field_is_still_refused(visit_world, db):
    """FIELD_NOT_IN_TEMPLATE is an integrity violation and stays fatal."""
    from fastapi import HTTPException

    from app.services import checksheet_service

    db_, user = visit_world
    db_.add(ChecksheetTemplate(id=901, template_code="OTHER", version=1, section_id=8,
                               technology="3_PHASE", template_name="Other", is_active=True))
    db_.commit()
    db_.add(TemplateField(id=99999, template_id=901, field_key="x", field_label="X",
                          field_type="text", display_order=1, required=False, is_active=True,
                          page_number=1))
    db_.commit()

    with pytest.raises(HTTPException) as exc:
        checksheet_service.create_checksheet(
            db_, _payload("DRAFT", [{"field_id": 19642, "value": "Ensured"},
                                    {"field_id": 99999, "value": "Ensured"}]), user)
    assert exc.value.status_code == 400
    assert exc.value.detail["code"] == "FIELD_NOT_IN_TEMPLATE"
