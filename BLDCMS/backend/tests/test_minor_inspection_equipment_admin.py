"""Minor Inspection equipment administration: the directory CRUD, and its blast radius.

Isolated SQLite schema built from Base.metadata, so BOTH real unique constraints are present and
enforced:

    uq_minor_inspection_equipment_code  (section_id, technology, source_code)
    uq_minor_inspection_equipment_order (section_id, technology, display_order)

That is not incidental. Migration 077 failed in production precisely because its proof schema had
been built by hand WITHOUT the constraints, which removed the only thing that could have caught a
display_order collision before deployment. These tests build the schema from the models so the
collision cases below are decided by the same indexes production has.

Service functions are called directly rather than through HTTP, like the other Minor suites.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from fastapi import HTTPException

from app.database.base import Base
from app.models.activity_log import ActivityLog
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.minor_inspection import MinorInspectionEquipment
from app.models.notification import Notification  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.services import minor_inspection_equipment_service as service
from app.services.activity_log_service import Action


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def world(db):
    """Two sections. M6-HR holds three 3-PHASE equipment at orders 1-3 and one CONVENTIONAL item
    also at order 1 - the technology scoping of both unique constraints is only testable if
    something actually reuses an order under a different technology."""
    m6, m1 = Section(name="M6-HR"), Section(name="M1-HR")
    db.add_all([m6, m1])
    db.commit()

    admin = User(employee_id="ADM1", name="Admin", mobile="9000000099", email="a@x.com",
                 password_hash="x", role="Admin", is_active=True, section_id=None)
    db.add(admin)
    db.commit()

    equipment = {}
    for key, section, technology, name, order in (
        ("hb", m6, "3_PHASE", "HB CUBICLE", 1),
        ("sb", m6, "3_PHASE", "SB CUBICLE", 2),
        ("vcd", m6, "3_PHASE", "VCD", 3),
        ("conv", m6, "CONVENTIONAL", "ARNO CONVERTER", 1),
        ("fb", m1, "3_PHASE", "FB PANEL", 1),
    ):
        eq = MinorInspectionEquipment(
            section_id=section.id, technology=technology, source_code=key.upper(),
            source_code_is_printed=False, name=name, display_order=order, is_active=True,
        )
        db.add(eq)
        db.commit()
        equipment[key] = eq

    return {"db": db, "m6": m6, "m1": m1, "admin": admin, "equipment": equipment}


def _template_for(db, equipment, *, code, active=True):
    template = ChecksheetTemplate(
        template_code=code, version=1, section_id=equipment.section_id, equipment_id=None,
        technology=equipment.technology, template_name=equipment.name, is_active=active,
        minor_inspection_equipment_id=equipment.id, minor_inspection_performa_variant="STANDARD",
    )
    db.add(template)
    db.commit()
    return template


def _actions(db):
    return [row.action for row in db.query(ActivityLog).order_by(ActivityLog.id).all()]


def _detail_code(excinfo):
    detail = excinfo.value.detail
    return detail["code"] if isinstance(detail, dict) else detail


@pytest.mark.parametrize("key", ["hb", "conv", "fb"])
def test_template_picker_follows_directory_rename_and_activation_without_mutation(world, key):
    from app.services.checksheet_template_service import get_templates
    from app.schemas.checksheet_template import ChecksheetTemplateResponse

    db, admin = world["db"], world["admin"]
    equipment = world["equipment"][key]
    template = _template_for(db, equipment, code="PICKER")
    original_name = template.template_name
    field = TemplateField(template_id=template.id, field_key="combined", field_label="Combined work",
                          field_type="text", display_order=1, page_number=1, is_active=True, required=False)
    db.add(field)
    db.commit()
    service.update_equipment(db, equipment.id, name="Combined inspection", is_active=False,
                             loco_models=None, loco_models_provided=False, current_user=admin)
    listed = next(t for t in get_templates(db, admin) if t.id == template.id)
    response = ChecksheetTemplateResponse.model_validate(listed)
    assert "Combined inspection" in response.display_name
    assert response.equipment_name == "Combined inspection"
    assert response.minor_inspection_equipment_id == equipment.id
    assert response.effective_is_active is False
    assert response.is_active is True
    assert listed.template_name == original_name
    assert not db.is_modified(listed)
    db.commit()
    db.expire_all()
    assert db.get(ChecksheetTemplate, template.id).template_name == original_name
    assert db.get(TemplateField, field.id).field_label == "Combined work"
    service.update_equipment(db, equipment.id, name=None, is_active=True,
                             loco_models=None, loco_models_provided=False, current_user=admin)
    assert next(t for t in get_templates(db, admin) if t.id == template.id).effective_is_active
    template.is_active = False
    db.commit()
    assert not next(t for t in get_templates(db, admin) if t.id == template.id).effective_is_active


def test_template_picker_keeps_performa_variants_distinct_and_printed_codes(world):
    from app.services.checksheet_template_service import get_templates

    db = world["db"]
    equipment = world["equipment"]["hb"]
    equipment.source_code_is_printed = True
    first = _template_for(db, equipment, code="FIRST")
    second = ChecksheetTemplate(template_code="SECOND", version=1, section_id=equipment.section_id,
        technology=equipment.technology, template_name="Old alternate", is_active=True,
        minor_inspection_equipment_id=equipment.id, minor_inspection_performa_variant="ALTERNATE")
    db.add(second)
    db.commit()
    rows = {t.id: t for t in get_templates(db, world["admin"])}
    assert f"{equipment.source_code} - {equipment.name}" in rows[first.id].display_name
    assert rows[first.id].display_name != rows[second.id].display_name
    assert rows[second.id].display_name.endswith("ALTERNATE")


# ======================================================================= the constraints ==


def test_schema_enforces_order_uniqueness_within_section_and_technology(world):
    """The guard that makes every other test in this file meaningful.

    If this passes vacuously - because create_all did not build the index - then the collision
    tests below prove nothing. Assert the constraint exists by making it fire.
    """
    db = world["db"]
    db.add(MinorInspectionEquipment(
        section_id=world["m6"].id, technology="3_PHASE", source_code="DUP",
        source_code_is_printed=False, name="Collides with HB CUBICLE", display_order=1,
    ))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_schema_enforces_code_uniqueness_within_section_and_technology(world):
    db = world["db"]
    db.add(MinorInspectionEquipment(
        section_id=world["m6"].id, technology="3_PHASE", source_code="HB",
        source_code_is_printed=False, name="Duplicate code", display_order=99,
    ))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


# ============================================================================== creation ==


def test_create_appends_to_end_when_display_order_omitted(world):
    created = service.create_equipment(
        world["db"], section_id=world["m6"].id, technology="3_PHASE", source_code="NEW",
        name="New Cubicle", display_order=None, source_code_is_printed=False,
        loco_models=None, current_user=world["admin"],
    )
    # M6-HR 3_PHASE already holds 1, 2, 3 - and the CONVENTIONAL row at 1 must not influence this.
    assert created["display_order"] == 4
    assert created["is_active"] is True
    assert created["section_name"] == "M6-HR"


def test_create_in_empty_section_and_technology_starts_at_one(world):
    created = service.create_equipment(
        world["db"], section_id=world["m1"].id, technology="CONVENTIONAL", source_code="ARNO",
        name="Arno Converter", display_order=None, source_code_is_printed=True,
        loco_models=None, current_user=world["admin"],
    )
    assert created["display_order"] == 1


def test_create_rejects_blank_name(world):
    with pytest.raises(HTTPException) as excinfo:
        service.create_equipment(
            world["db"], section_id=world["m6"].id, technology="3_PHASE", source_code="BLANK",
            name="   ", display_order=None, source_code_is_printed=False,
            loco_models=None, current_user=world["admin"],
        )
    assert _detail_code(excinfo) == "NAME_REQUIRED"


def test_create_rejects_duplicate_code_in_same_section_and_technology(world):
    with pytest.raises(HTTPException) as excinfo:
        service.create_equipment(
            world["db"], section_id=world["m6"].id, technology="3_PHASE", source_code="hb",
            name="Another HB", display_order=None, source_code_is_printed=False,
            loco_models=None, current_user=world["admin"],
        )
    # Lower case in, duplicate out: codes are compared case-insensitively, so "hb" must not slip
    # past a check that only the database would then reject.
    assert _detail_code(excinfo) == "DUPLICATE_CODE"
    assert excinfo.value.status_code == 409


def test_same_code_is_allowed_in_a_different_section(world):
    """Codes are section-local by design - every section's performa may print its own "A"."""
    created = service.create_equipment(
        world["db"], section_id=world["m1"].id, technology="3_PHASE", source_code="HB",
        name="M1 HB", display_order=None, source_code_is_printed=True,
        loco_models=None, current_user=world["admin"],
    )
    assert created["source_code"] == "HB"
    assert created["section_name"] == "M1-HR"


def test_same_code_is_allowed_under_a_different_technology(world):
    created = service.create_equipment(
        world["db"], section_id=world["m6"].id, technology="CONVENTIONAL", source_code="HB",
        name="Conventional HB", display_order=None, source_code_is_printed=False,
        loco_models=None, current_user=world["admin"],
    )
    assert created["technology"] == "CONVENTIONAL"
    assert created["display_order"] == 2


def test_create_rejects_unknown_section(world):
    with pytest.raises(HTTPException) as excinfo:
        service.create_equipment(
            world["db"], section_id=99999, technology="3_PHASE", source_code="X",
            name="Nowhere", display_order=None, source_code_is_printed=False,
            loco_models=None, current_user=world["admin"],
        )
    assert _detail_code(excinfo) == "SECTION_NOT_FOUND"


def test_create_rejects_unknown_technology(world):
    with pytest.raises(HTTPException) as excinfo:
        service.create_equipment(
            world["db"], section_id=world["m6"].id, technology="2_PHASE", source_code="X",
            name="Bad tech", display_order=None, source_code_is_printed=False,
            loco_models=None, current_user=world["admin"],
        )
    assert _detail_code(excinfo) == "INVALID_TECHNOLOGY"


def test_create_rejects_malformed_code(world):
    with pytest.raises(HTTPException) as excinfo:
        service.create_equipment(
            world["db"], section_id=world["m6"].id, technology="3_PHASE", source_code="1BAD-CODE",
            name="Bad code", display_order=None, source_code_is_printed=False,
            loco_models=None, current_user=world["admin"],
        )
    assert _detail_code(excinfo) == "INVALID_CODE"


def test_create_rejects_taken_display_order_rather_than_silently_appending(world):
    """Refused, not quietly relocated. An administrator who asked for position 2 and got 4 would
    have no way to know the directory does not look the way they just set it."""
    with pytest.raises(HTTPException) as excinfo:
        service.create_equipment(
            world["db"], section_id=world["m6"].id, technology="3_PHASE", source_code="MID",
            name="Middle", display_order=2, source_code_is_printed=False,
            loco_models=None, current_user=world["admin"],
        )
    assert _detail_code(excinfo) == "DISPLAY_ORDER_TAKEN"


def test_create_rejects_non_positive_display_order(world):
    with pytest.raises(HTTPException) as excinfo:
        service.create_equipment(
            world["db"], section_id=world["m6"].id, technology="3_PHASE", source_code="ZERO",
            name="Zero", display_order=0, source_code_is_printed=False,
            loco_models=None, current_user=world["admin"],
        )
    assert _detail_code(excinfo) == "INVALID_DISPLAY_ORDER"


def test_create_canonicalizes_loco_models(world):
    """"WAP-7" must be stored as "WAP7" or the equipment matches no locomotive at all, because
    applies_to_loco_model canonicalizes the locomotive's model before comparing."""
    created = service.create_equipment(
        world["db"], section_id=world["m6"].id, technology="3_PHASE", source_code="HLC",
        name="Hotel Load Converter", display_order=None, source_code_is_printed=False,
        loco_models=["WAP-7", "wap7", "WAG9"], current_user=world["admin"],
    )
    assert created["loco_models"] == ["WAP7", "WAG9"]

    stored = world["db"].get(MinorInspectionEquipment, created["id"])
    assert stored.applies_to_loco_model("WAP-7") is True
    assert stored.applies_to_loco_model("WAP5") is False


def test_create_writes_one_audit_entry(world):
    service.create_equipment(
        world["db"], section_id=world["m6"].id, technology="3_PHASE", source_code="NEW",
        name="New Cubicle", display_order=None, source_code_is_printed=False,
        loco_models=None, current_user=world["admin"],
    )
    assert _actions(world["db"]) == [Action.MINOR_EQUIPMENT_CREATED]


def test_create_does_not_create_a_template(world):
    created = service.create_equipment(
        world["db"], section_id=world["m6"].id, technology="3_PHASE", source_code="NEW",
        name="New Cubicle", display_order=None, source_code_is_printed=False,
        loco_models=None, current_user=world["admin"],
    )
    assert created["template_count"] == 0
    assert world["db"].query(ChecksheetTemplate).count() == 0


# ================================================================================ updates ==


def test_rename_keeps_identity(world):
    """A rename is not a re-identification. Checksheets and templates reference the id, and the
    code - the thing migrations resolve by - is untouched."""
    db, hb = world["db"], world["equipment"]["hb"]
    _template_for(db, hb, code="MINSP-HB")

    updated = service.update_equipment(
        db, hb.id, name="  HB Cubicle (renamed)  ", is_active=None, loco_models=None,
        loco_models_provided=False, current_user=world["admin"],
    )
    assert updated["name"] == "HB Cubicle (renamed)"
    assert updated["source_code"] == "HB"
    assert updated["id"] == hb.id
    assert updated["template_count"] == 1
    assert _actions(db) == [Action.MINOR_EQUIPMENT_UPDATED]


def test_update_cannot_change_source_code(world):
    """Not "is rejected" - there is no parameter for it. The immutability is in the signature, so
    no caller, route or future refactor can pass one by accident."""
    import inspect

    assert "source_code" not in inspect.signature(service.update_equipment).parameters
    assert "technology" not in inspect.signature(service.update_equipment).parameters
    assert "section_id" not in inspect.signature(service.update_equipment).parameters


def test_update_rejects_blank_name(world):
    with pytest.raises(HTTPException) as excinfo:
        service.update_equipment(
            world["db"], world["equipment"]["hb"].id, name="  ", is_active=None,
            loco_models=None, loco_models_provided=False, current_user=world["admin"],
        )
    assert _detail_code(excinfo) == "NAME_REQUIRED"


def test_no_op_update_writes_no_audit_entry(world):
    db, hb = world["db"], world["equipment"]["hb"]
    service.update_equipment(
        db, hb.id, name="HB CUBICLE", is_active=True, loco_models=None,
        loco_models_provided=False, current_user=world["admin"],
    )
    assert _actions(db) == []


def test_omitted_loco_models_leaves_the_restriction_alone(world):
    db, hb = world["db"], world["equipment"]["hb"]
    hb.loco_models = ["WAP7"]
    db.commit()

    updated = service.update_equipment(
        db, hb.id, name="Renamed", is_active=None, loco_models=None,
        loco_models_provided=False, current_user=world["admin"],
    )
    assert updated["loco_models"] == ["WAP7"]


def test_explicit_null_loco_models_clears_the_restriction(world):
    db, hb = world["db"], world["equipment"]["hb"]
    hb.loco_models = ["WAP7"]
    db.commit()

    updated = service.update_equipment(
        db, hb.id, name=None, is_active=None, loco_models=None,
        loco_models_provided=True, current_user=world["admin"],
    )
    assert updated["loco_models"] is None


def test_deactivate_and_reactivate_use_distinct_audit_actions(world):
    db, hb = world["db"], world["equipment"]["hb"]
    service.update_equipment(db, hb.id, name=None, is_active=False, loco_models=None,
                            loco_models_provided=False, current_user=world["admin"])
    service.update_equipment(db, hb.id, name=None, is_active=True, loco_models=None,
                            loco_models_provided=False, current_user=world["admin"])
    assert _actions(db) == [Action.MINOR_EQUIPMENT_DEACTIVATED, Action.MINOR_EQUIPMENT_ACTIVATED]


def test_deactivation_keeps_the_row_and_its_position(world):
    """Deactivation is not deletion: the row keeps its display_order, so its slot is still taken
    and reactivating it cannot collide with something created in the meantime."""
    db, sb = world["db"], world["equipment"]["sb"]
    service.update_equipment(db, sb.id, name=None, is_active=False, loco_models=None,
                             loco_models_provided=False, current_user=world["admin"])

    stored = db.get(MinorInspectionEquipment, sb.id)
    assert stored is not None and stored.display_order == 2

    with pytest.raises(HTTPException) as excinfo:
        service.create_equipment(
            db, section_id=world["m6"].id, technology="3_PHASE", source_code="TAKE",
            name="Takes the slot", display_order=2, source_code_is_printed=False,
            loco_models=None, current_user=world["admin"],
        )
    assert _detail_code(excinfo) == "DISPLAY_ORDER_TAKEN"


def test_update_rejects_unknown_equipment(world):
    with pytest.raises(HTTPException) as excinfo:
        service.update_equipment(world["db"], 99999, name="X", is_active=None, loco_models=None,
                                 loco_models_provided=False, current_user=world["admin"])
    assert excinfo.value.status_code == 404


# ========================================================================= section change ==


def test_change_section_rehomes_display_order(world):
    """THE COLLISION CASE. FB PANEL already sits at order 1 in M1-HR, and HB CUBICLE arrives from
    M6-HR also holding order 1. Carrying the old position across would violate
    uq_minor_inspection_equipment_order - this is the mistake migration 077 made in production.
    """
    db, hb = world["db"], world["equipment"]["hb"]
    assert hb.display_order == 1 and world["equipment"]["fb"].display_order == 1

    moved = service.change_section(db, hb.id, section_id=world["m1"].id, current_user=world["admin"])

    assert moved["section_id"] == world["m1"].id
    assert moved["section_name"] == "M1-HR"
    assert moved["display_order"] == 2
    # And the destination's existing occupant was NOT disturbed to make room.
    assert db.get(MinorInspectionEquipment, world["equipment"]["fb"].id).display_order == 1


def test_change_section_is_a_no_op_when_already_there(world):
    db, hb = world["db"], world["equipment"]["hb"]
    result = service.change_section(db, hb.id, section_id=world["m6"].id, current_user=world["admin"])
    assert result["display_order"] == 1
    assert _actions(db) == []


def test_change_section_refuses_when_the_code_is_taken_at_the_destination(world):
    """Both unique constraints are section-scoped, so a code that was free in the origin may be
    taken in the destination. Caught before the move, with a message naming the clash."""
    db = world["db"]
    service.create_equipment(
        db, section_id=world["m1"].id, technology="3_PHASE", source_code="HB",
        name="M1's own HB", display_order=None, source_code_is_printed=False,
        loco_models=None, current_user=world["admin"],
    )
    with pytest.raises(HTTPException) as excinfo:
        service.change_section(db, world["equipment"]["hb"].id, section_id=world["m1"].id,
                               current_user=world["admin"])
    assert _detail_code(excinfo) == "DUPLICATE_CODE"
    # Nothing moved.
    assert db.get(MinorInspectionEquipment, world["equipment"]["hb"].id).section_id == world["m6"].id


def test_change_section_rejects_unknown_section(world):
    with pytest.raises(HTTPException) as excinfo:
        service.change_section(world["db"], world["equipment"]["hb"].id, section_id=99999,
                               current_user=world["admin"])
    assert _detail_code(excinfo) == "SECTION_NOT_FOUND"


def test_change_section_audit_records_both_sides_and_says_history_is_safe(world):
    db = world["db"]
    service.change_section(db, world["equipment"]["hb"].id, section_id=world["m1"].id,
                           current_user=world["admin"])

    entry = db.query(ActivityLog).filter(
        ActivityLog.action == Action.MINOR_EQUIPMENT_SECTION_CHANGED
    ).one()
    assert entry.old_value["section_name"] == "M6-HR"
    assert entry.new_value["section_name"] == "M1-HR"
    # The audit trail must say what the move did NOT do, because that is the question an auditor
    # looking at a moved equipment will actually be asking.
    assert "frozen" in entry.description.lower()


def test_change_section_does_not_touch_existing_checksheets(world):
    """Historical ownership lives on checksheet_header.section_id, which is written when the
    checksheet is created. Moving the equipment must not rewrite it - that snapshot is what
    minor_inspection_signoff_service reads in preference to this row."""
    db, hb = world["db"], world["equipment"]["hb"]
    loco = Locomotive(loco_number="30542", loco_model="WAP-7", technology="3_PHASE", is_active=True)
    db.add(loco)
    db.commit()
    template = _template_for(db, hb, code="MINSP-HB")
    header = ChecksheetHeader(
        template_id=template.id, locomotive_id=loco.id, section_id=world["m6"].id,
        equipment_id=None, minor_inspection_equipment_id=hb.id, technician_mobile="9000000011",
        work_type="IA", schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="SCHEDULE_INSPECTION", status="APPROVED", shed_visit_id=4242,
    )
    db.add(header)
    db.commit()

    service.change_section(db, hb.id, section_id=world["m1"].id, current_user=world["admin"])

    db.refresh(header)
    assert header.section_id == world["m6"].id
    assert header.minor_inspection_equipment_id == hb.id


# =============================================================================== reorder ==


def test_reorder_reverses_a_group_without_colliding(world):
    """TWO-PHASE, for the same reason migration 077 needed it: assigning final positions one row
    at a time walks straight into rows that have not moved yet, and the unique index is not
    deferrable. A full reversal is the worst case - every row's target is occupied."""
    db = world["db"]
    hb, sb, vcd = (world["equipment"][k] for k in ("hb", "sb", "vcd"))

    result = service.reorder_equipment(
        db, section_id=world["m6"].id, technology="3_PHASE",
        ordered_ids=[vcd.id, sb.id, hb.id], current_user=world["admin"],
    )

    assert [row["id"] for row in result] == [vcd.id, sb.id, hb.id]
    assert [row["display_order"] for row in result] == [1, 2, 3]
    assert db.get(MinorInspectionEquipment, hb.id).display_order == 3
    assert db.get(MinorInspectionEquipment, vcd.id).display_order == 1


def test_reorder_leaves_no_staged_values_behind(world):
    """If phase 2 were skipped or partial, rows would be left past the staging offset and the
    directory would render in a nonsense order. Nothing may survive above it."""
    db = world["db"]
    hb, sb, vcd = (world["equipment"][k] for k in ("hb", "sb", "vcd"))
    service.reorder_equipment(db, section_id=world["m6"].id, technology="3_PHASE",
                              ordered_ids=[sb.id, vcd.id, hb.id], current_user=world["admin"])

    orders = [e.display_order for e in db.query(MinorInspectionEquipment).all()]
    assert max(orders) < service._STAGING_OFFSET
    assert sorted(orders) == [1, 1, 1, 2, 3]  # three in M6 3-PHASE, plus the two singletons


def test_reorder_does_not_touch_another_technology_in_the_same_section(world):
    db = world["db"]
    hb, sb, vcd = (world["equipment"][k] for k in ("hb", "sb", "vcd"))
    service.reorder_equipment(db, section_id=world["m6"].id, technology="3_PHASE",
                              ordered_ids=[vcd.id, hb.id, sb.id], current_user=world["admin"])
    # The CONVENTIONAL row also sits at order 1 in this very section and must be untouched.
    assert db.get(MinorInspectionEquipment, world["equipment"]["conv"].id).display_order == 1


def test_reorder_rejects_a_partial_list(world):
    """Renumbering half a group would silently reposition the rest. Refused outright."""
    db = world["db"]
    with pytest.raises(HTTPException) as excinfo:
        service.reorder_equipment(
            db, section_id=world["m6"].id, technology="3_PHASE",
            ordered_ids=[world["equipment"]["hb"].id], current_user=world["admin"],
        )
    assert _detail_code(excinfo) == "INCOMPLETE_ORDER"
    assert db.get(MinorInspectionEquipment, world["equipment"]["hb"].id).display_order == 1


def test_reorder_rejects_a_foreign_id(world):
    db = world["db"]
    hb, sb, vcd = (world["equipment"][k] for k in ("hb", "sb", "vcd"))
    with pytest.raises(HTTPException) as excinfo:
        service.reorder_equipment(
            db, section_id=world["m6"].id, technology="3_PHASE",
            # FB PANEL belongs to M1-HR.
            ordered_ids=[hb.id, sb.id, vcd.id, world["equipment"]["fb"].id],
            current_user=world["admin"],
        )
    assert _detail_code(excinfo) == "INCOMPLETE_ORDER"


def test_reorder_rejects_a_duplicated_id(world):
    db = world["db"]
    hb, sb = world["equipment"]["hb"], world["equipment"]["sb"]
    with pytest.raises(HTTPException) as excinfo:
        service.reorder_equipment(
            db, section_id=world["m6"].id, technology="3_PHASE",
            ordered_ids=[hb.id, hb.id, sb.id], current_user=world["admin"],
        )
    assert _detail_code(excinfo) == "INCOMPLETE_ORDER"


def test_reorder_includes_inactive_equipment(world):
    """Inactive rows still hold their positions, so they must take part in the renumbering or the
    reorder would collide with them."""
    db = world["db"]
    hb, sb, vcd = (world["equipment"][k] for k in ("hb", "sb", "vcd"))
    sb.is_active = False
    db.commit()

    result = service.reorder_equipment(db, section_id=world["m6"].id, technology="3_PHASE",
                                       ordered_ids=[vcd.id, sb.id, hb.id],
                                       current_user=world["admin"])
    assert [row["display_order"] for row in result] == [1, 2, 3]


def test_reorder_writes_one_audit_entry(world):
    db = world["db"]
    hb, sb, vcd = (world["equipment"][k] for k in ("hb", "sb", "vcd"))
    service.reorder_equipment(db, section_id=world["m6"].id, technology="3_PHASE",
                              ordered_ids=[vcd.id, sb.id, hb.id], current_user=world["admin"])
    assert _actions(db) == [Action.MINOR_EQUIPMENT_REORDERED]


# ================================================================== listing and references ==


def test_list_orders_by_section_then_technology_then_display_order(world):
    rows = service.list_equipment(world["db"])
    assert [(r["section_name"], r["technology"], r["display_order"]) for r in rows] == [
        ("M1-HR", "3_PHASE", 1),
        ("M6-HR", "3_PHASE", 1),
        ("M6-HR", "3_PHASE", 2),
        ("M6-HR", "3_PHASE", 3),
        ("M6-HR", "CONVENTIONAL", 1),
    ]


def test_list_includes_inactive_equipment_by_default(world):
    db = world["db"]
    world["equipment"]["sb"].is_active = False
    db.commit()
    ids = [r["id"] for r in service.list_equipment(db)]
    assert world["equipment"]["sb"].id in ids


def test_list_filters(world):
    db = world["db"]
    world["equipment"]["sb"].is_active = False
    db.commit()

    assert len(service.list_equipment(db, section_id=world["m6"].id)) == 4
    assert len(service.list_equipment(db, technology="CONVENTIONAL")) == 1
    assert len(service.list_equipment(db, is_active=False)) == 1
    assert [r["name"] for r in service.list_equipment(db, search="cubicle")] == [
        "HB CUBICLE", "SB CUBICLE"
    ]
    assert [r["name"] for r in service.list_equipment(db, search="vcd")] == ["VCD"]


def test_list_counts_templates_and_active_templates(world):
    db, hb = world["db"], world["equipment"]["hb"]
    _template_for(db, hb, code="MINSP-HB-A")
    _template_for(db, hb, code="MINSP-HB-B", active=False)

    row = next(r for r in service.list_equipment(db) if r["id"] == hb.id)
    assert row["template_count"] == 2
    assert row["active_template_count"] == 1
    # And an equipment with no templates reports zero, not null - the UI arithmetics on it.
    assert next(r for r in service.list_equipment(db) if r["id"] == world["equipment"]["sb"].id)[
        "template_count"
    ] == 0


def test_display_label_hides_a_synthetic_code_and_shows_a_printed_one(world):
    db = world["db"]
    printed = service.create_equipment(
        db, section_id=world["m1"].id, technology="3_PHASE", source_code="A",
        name="VCD", display_order=None, source_code_is_printed=True,
        loco_models=None, current_user=world["admin"],
    )
    assert printed["display_label"] == "A - VCD"
    assert service.get_equipment(db, world["equipment"]["hb"].id)["display_label"] == "HB CUBICLE"


def test_templates_for_equipment_lists_both_active_and_inactive(world):
    db, hb = world["db"], world["equipment"]["hb"]
    _template_for(db, hb, code="MINSP-HB-A")
    _template_for(db, hb, code="MINSP-HB-B", active=False)

    rows = service.list_templates_for_equipment(db, hb.id)
    assert [(r["template_code"], r["is_active"]) for r in rows] == [
        ("MINSP-HB-A", True), ("MINSP-HB-B", False)
    ]


def test_reference_counts_report_what_a_delete_would_destroy(world):
    db, hb = world["db"], world["equipment"]["hb"]
    loco = Locomotive(loco_number="30542", loco_model="WAP-7", technology="3_PHASE", is_active=True)
    db.add(loco)
    db.commit()
    template = _template_for(db, hb, code="MINSP-HB")
    db.add(ChecksheetHeader(
        template_id=template.id, locomotive_id=loco.id, section_id=world["m6"].id,
        equipment_id=None, minor_inspection_equipment_id=hb.id, technician_mobile="9000000011",
        work_type="IA", schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="SCHEDULE_INSPECTION", status="APPROVED", shed_visit_id=4242,
    ))
    db.commit()

    assert service.reference_counts(db, hb.id) == {"templates": 1, "checksheets": 1}


def test_there_is_no_delete_function(world):
    """Not an oversight. Deactivation is the operation; a hard delete would have to either fail on
    a foreign key or orphan the historical record."""
    assert not [name for name in dir(service) if "delete" in name.lower()]
