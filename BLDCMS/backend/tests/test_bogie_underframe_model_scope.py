"""Per-field locomotive-model scope (migrations/060) and the Bogie & Underframe sources.

The 3_PHASE Bogie & Underframe performa is ONE checklist whose printed source carries a subsection
headed "WAP7 / WAG9 / WAG9H LOCOS". Those rows must reach a WAP-7 and a WAG9HC and must never reach
a WAP-5 or a locomotive whose model cannot be resolved. Everything else in the same performa
applies to every 3_PHASE locomotive.

A hidden field must not be required at submit time (it was never rendered, so it could never be
filled), and a value for a hidden field is DROPPED - never stored, never allowed to block the rest
of the checksheet (production incident 2026-11-06: refusing it blocked every Conventional TB/TA).
"""

import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.base import Base
from app.models.checksheet_template import ChecksheetTemplate
from app.models.locomotive import Locomotive
from app.models.section import Section
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401 - mapper registration
from app.services import checksheet_service, checksheet_template_service

BACKEND = Path(__file__).resolve().parents[1]
CONVENTIONAL_SOURCE = BACKEND / "scripts" / "data" / "bogie_underframe_conventional_v1.json"
THREE_PHASE_SOURCE = BACKEND / "scripts" / "data" / "bogie_underframe_3phase_v1.json"
WAG_FAMILY = ["WAP7", "WAG9", "WAG9H", "WAG9HC"]

TEMPLATE = 950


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
    """One template with two common fields and two model-scoped ones, plus four locomotives."""
    db.add(Section(id=18, name="SHIFT"))
    db.add_all([
        Locomotive(id=1, loco_number="39018", loco_model="WAP-7", technology="3_PHASE", is_active=True),
        Locomotive(id=2, loco_number="44432", loco_model="WAG9HC", technology="3_PHASE", is_active=True),
        Locomotive(id=3, loco_number="30001", loco_model="WAP-5", technology="3_PHASE", is_active=True),
        Locomotive(id=4, loco_number="99999", loco_model="WAG12", technology="3_PHASE", is_active=True),
    ])
    db.add(ChecksheetTemplate(id=TEMPLATE, template_code="3PH-BOGIE-TBTA", version=1, equipment_id=None,
                              section_id=18, technology="3_PHASE", template_name="Bogie & Under Frame",
                              is_active=True))
    db.commit()
    db.add_all([
        TemplateField(id=1, template_id=TEMPLATE, field_key="grp_a_cell_01", field_label="Cattle guard",
                      field_type="select", options="OK, Attended", display_order=1, required=True,
                      is_active=True, page_number=1, loco_models=None),
        TemplateField(id=2, template_id=TEMPLATE, field_key="grp_c_cell_01", field_label="RFID reader",
                      field_type="select", options="OK, Attended", display_order=2, required=True,
                      is_active=True, page_number=1, loco_models=None),
        TemplateField(id=3, template_id=TEMPLATE, field_key="grp_d_cell_01a", field_label="Spheriblock collars",
                      field_type="select", options="OK, Attended", display_order=3, required=True,
                      is_active=True, page_number=1, loco_models=list(WAG_FAMILY)),
        TemplateField(id=4, template_id=TEMPLATE, field_key="grp_d_cell_02a", field_label="TM support plate",
                      field_type="select", options="OK, Attended", display_order=4, required=True,
                      is_active=True, page_number=1, loco_models=list(WAG_FAMILY)),
    ])
    db.commit()
    return db


# ================================================================= which locomotives see the rows ==

@pytest.mark.parametrize("loco_model,expects_detailed", [
    ("WAP-7", True), ("WAP7", True),
    ("WAG9HC", True), ("WAG9", True), ("WAG9H", True),
    ("WAP-5", False), ("WAP5", False),
    ("WAG12", False), ("", False),
])
def test_only_the_named_models_get_the_detailed_subsection(world, loco_model, expects_detailed):
    db = world
    detail = checksheet_template_service.get_template_detail(db, TEMPLATE, loco_model=loco_model)
    keys = {f["field_key"] for f in detail["fields"]}

    assert {"grp_a_cell_01", "grp_c_cell_01"} <= keys, "common rows reach every 3_PHASE locomotive"
    detailed = {"grp_d_cell_01a", "grp_d_cell_02a"}
    assert (detailed <= keys) is expects_detailed, loco_model
    if not expects_detailed:
        assert not (detailed & keys), f"{loco_model} must not be shown the model-specific rows"


def test_the_admin_view_hides_nothing_and_shows_the_scope(world):
    """No loco_model named (the template admin view): every field, each carrying its own scope.

    This is the ONE place a missing model means "show everything" rather than "fail closed", and
    it is deliberate: an administrator looking at the template itself is not working on any
    locomotive. Every path that IS tied to a locomotive - rendering a checksheet, validating a
    submission, accepting values, printing a report - fails closed instead, which the rest of this
    module pins.
    """
    db = world
    detail = checksheet_template_service.get_template_detail(db, TEMPLATE)
    by_key = {f["field_key"]: f for f in detail["fields"]}

    assert len(by_key) == 4
    assert by_key["grp_a_cell_01"]["loco_models"] is None
    assert by_key["grp_d_cell_01a"]["loco_models"] == WAG_FAMILY


def test_an_unscoped_field_behaves_exactly_as_before(world):
    db = world
    for loco_model in ("WAP-7", "WAP-5", "", "ANYTHING"):
        detail = checksheet_template_service.get_template_detail(db, TEMPLATE, loco_model=loco_model)
        assert "grp_a_cell_01" in {f["field_key"] for f in detail["fields"]}, loco_model


# ============================================================ hidden fields never block submission ==

def test_a_hidden_required_field_does_not_block_submit(world):
    """The WAP-5 was never shown the detailed rows, so requiring them would make the checksheet
    permanently unsubmittable."""
    db = world
    provided = [{"field_id": 1, "value": "OK"}, {"field_id": 2, "value": "OK"}]

    missing_wap5 = checksheet_service._validate_required_values_for_template(
        db, TEMPLATE, provided, None, loco_model="WAP-5")
    assert missing_wap5 == [], f"nothing should be missing for a WAP-5, got {missing_wap5}"

    missing_wag9hc = checksheet_service._validate_required_values_for_template(
        db, TEMPLATE, provided, None, loco_model="WAG9HC")
    assert len(missing_wag9hc) == 2, "the WAG9HC really is missing the two detailed rows"


@pytest.mark.parametrize("loco_model", [None, "", "WAG12"])
def test_an_unknown_model_is_failed_closed_not_opened(world, loco_model):
    """Validation never opens up on a model it cannot resolve: the scoped rows are simply not
    part of that locomotive's performa, so they are neither required nor accepted."""
    db = world
    provided = [{"field_id": 1, "value": "OK"}, {"field_id": 2, "value": "OK"}]
    assert checksheet_service._validate_required_values_for_template(
        db, TEMPLATE, provided, None, loco_model=loco_model) == []

    # Still fail-CLOSED. A model that is present but not in the scope list (WAG12) gets the scoped
    # row back for dropping; a MISSING model is never guessed at - the value is refused.
    if loco_model == "WAG12":
        assert checksheet_service._ensure_values_belong_to_template(
            db, TEMPLATE, [1, 3], loco_model=loco_model, strict_scope=True) == {3}
    else:
        with pytest.raises(HTTPException) as exc:
            checksheet_service._ensure_values_belong_to_template(
                db, TEMPLATE, [1, 3], loco_model=loco_model, strict_scope=True)
        assert exc.value.status_code == 400
        assert exc.value.detail["code"] == "FIELD_NOT_IN_LOCO_MODEL_SCOPE"
        assert exc.value.detail["field_ids"] == [3]


def test_a_value_for_an_out_of_scope_field_is_returned_for_dropping_not_refused(world):
    """A WAP-5 that sends a detailed row (every deployed Android build does, seeded with "") gets
    exactly that row back for dropping - and the in-scope row is not affected."""
    db = world
    assert checksheet_service._ensure_values_belong_to_template(
        db, TEMPLATE, [1, 3], loco_model="WAP-5", strict_scope=True) == {3}


def test_in_scope_values_are_accepted(world):
    db = world
    assert checksheet_service._ensure_values_belong_to_template(
        db, TEMPLATE, [1, 3], loco_model="WAG9HC", strict_scope=True) == set()
    assert checksheet_service._ensure_values_belong_to_template(
        db, TEMPLATE, [1, 2], loco_model="WAP-5", strict_scope=True) == set()


# ========================================================================== the transcribed sources ==

def test_the_conventional_source_matches_the_printed_form():
    source = json.loads(CONVENTIONAL_SOURCE.read_text())
    fields = source["fields"]

    assert source["technology"] == "CONVENTIONAL"
    assert source["section_id"] == 18
    assert source["printed_result_cells"] == 18
    # 18 printed cells; section 1's single cell carries two independent readings and is split.
    assert len(fields) == 19
    assert [f["field_type"] for f in fields].count("number") == 2
    assert [f["field_type"] for f in fields].count("text") == 17
    assert all(f.get("loco_models") is None for f in fields), "Conventional has no model-scoped rows"
    # Nothing invented for the two readings.
    for numeric in [f for f in fields if f["field_type"] == "number"]:
        assert "unit" not in numeric and "min_value" not in numeric and "max_value" not in numeric
    # The four sub-row sections keep one field per printed sub-row.
    for group, expected in (("sec_05", 4), ("sec_06", 4), ("sec_07", 3), ("sec_01", 2)):
        assert sum(1 for f in fields if f.get("group_key") == group) == expected, group
    assert all(f.get("label_hi") and f.get("label_en") for f in fields), "bilingual text preserved"


def test_the_3phase_source_matches_the_printed_form():
    source = json.loads(THREE_PHASE_SOURCE.read_text())
    fields = source["fields"]

    assert source["technology"] == "3_PHASE"
    assert source["printed_result_cells"] == 48
    assert len(fields) == 48, "one runtime field per printed Observation cell"
    counts = {}
    for f in fields:
        counts[f["group_key"]] = counts.get(f["group_key"], 0) + 1
    assert counts == {"grp_a": 10, "grp_b": 4, "grp_c": 2, "grp_d": 32}
    assert all(f["field_type"] == "select" for f in fields)
    # Printed vocabularies, verbatim - never converted.
    assert sorted({tuple(f["options"]) for f in fields}) == [
        ("OK", "Adjusted"), ("OK", "Attended"), ("OK", "Attended", "Replaced")]
    assert all(f.get("label_hi") and f.get("label_en") for f in fields)


def test_the_3phase_model_scope_is_the_approved_set():
    source = json.loads(THREE_PHASE_SOURCE.read_text())
    scoped = [f for f in source["fields"] if f.get("loco_models")]
    unscoped = [f for f in source["fields"] if not f.get("loco_models")]

    assert len(scoped) == 32 and len(unscoped) == 16
    assert all(f["group_key"] == "grp_d" for f in scoped)
    assert {tuple(f["loco_models"]) for f in scoped} == {tuple(WAG_FAMILY)}
    assert "WAP5" not in WAG_FAMILY
    assert source["model_scope"]["excluded"] == ["WAP5"]


def test_table1_section1_uses_ten_printed_cells_for_eleven_instructions():
    """The physical cells are authoritative: (i), (j) and (k) share one printed cell, and that
    shared cell is the one whose printed vocabulary is 'OK / Attended / Replaced'."""
    source = json.loads(THREE_PHASE_SOURCE.read_text())
    group_a = [f for f in source["fields"] if f["group_key"] == "grp_a"]

    assert len(group_a) == 10, "no 11th result field is invented"
    shared = [f for f in group_a if f["options"] == ["OK", "Attended", "Replaced"]]
    assert len(shared) == 1
    provenance = shared[0]["source_provenance"]
    for letter in ("1(i)", "1(j)", "1(k)"):
        assert letter in provenance, f"{letter} must stay documented in the shared cell's provenance"
    # Every other cell maps to exactly one lettered instruction.
    assert sum("printed Observation cell" in f["source_provenance"] for f in group_a) == 10
