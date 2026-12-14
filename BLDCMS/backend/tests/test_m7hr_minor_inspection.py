"""M7-HR Minor Inspection: four checksheets per technology, and the WAP-5 "N/A" rule.

The N/A rule is the new part. M7-HR 3_PHASE prints points 18-18.3 (brake cylinder actuator,
parking brake) for every 3_PHASE locomotive, but they are real work only on a WAP-5. The rows stay
VISIBLE to every model and carry OK / Not OK / N/A; a WAP-5 may not answer "N/A", because for it
those are the only rows that exist. The rule lives entirely in
template_fields.required_for_loco_models - no section, template id or model appears in any
validator.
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
from app.models.user_session import UserSession  # noqa: F401 - mapper registration
from app.services import checksheet_service

BACKEND = Path(__file__).resolve().parents[1]
SOURCES = BACKEND / "scripts" / "data" / "minor_inspection"
MIGRATIONS = BACKEND / "migrations"
WAG_FAMILY = ("WAP-7", "WAP7", "WAG9", "WAG9H", "WAG9HC")

TEMPLATE = 970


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
    """One unrestricted row and one restricted row, the exact shape migration 066 seeds."""
    db.add(Section(id=12, name="M7-HR"))
    db.add_all([
        Locomotive(id=1, loco_number="30001", loco_model="WAP-5", technology="3_PHASE", is_active=True),
        Locomotive(id=2, loco_number="39018", loco_model="WAP-7", technology="3_PHASE", is_active=True),
    ])
    db.add(ChecksheetTemplate(id=TEMPLATE, template_code="MINSP-M7HR-3PH-PNEUMATIC", version=1,
                              section_id=12, technology="3_PHASE", template_name="Pneumatic", is_active=True))
    db.commit()
    db.add_all([
        TemplateField(id=1, template_id=TEMPLATE, field_key="cp_01", field_label="Air dryer",
                      field_type="text", display_order=1, required=True, is_active=True, page_number=1),
        TemplateField(id=61, template_id=TEMPLATE, field_key="cp_61",
                      field_label="Ensure the brake cylinder actuator is functioning properly",
                      field_type="select", options="OK, Not OK, N/A", display_order=61, required=True,
                      is_active=True, page_number=1, required_for_loco_models=["WAP5"]),
    ])
    db.commit()
    return db


def _values(cp61):
    return [{"field_id": 1, "value": "Checked"}, {"field_id": 61, "value": cp61}]


# ===================================================================== the model rule, end to end ==

@pytest.mark.parametrize("answer", ["OK", "Not OK"])
def test_a_wap5_may_answer_the_row_properly(world, answer):
    checksheet_service._validate_na_answers(world, TEMPLATE, _values(answer), "WAP-5")


@pytest.mark.parametrize("model", ["WAP-5", "WAP5", "wap-5"])
def test_a_wap5_may_not_answer_n_a(world, model):
    with pytest.raises(HTTPException) as exc:
        checksheet_service._validate_na_answers(world, TEMPLATE, _values("N/A"), model)
    assert exc.value.status_code == 400
    assert exc.value.detail["code"] == "N_A_NOT_ALLOWED_FOR_LOCO_MODEL"
    assert exc.value.detail["field_ids"] == [61]


@pytest.mark.parametrize("model", WAG_FAMILY)
def test_every_other_3phase_model_may_answer_n_a(world, model):
    checksheet_service._validate_na_answers(world, TEMPLATE, _values("N/A"), model)
    checksheet_service._validate_na_answers(world, TEMPLATE, _values("OK"), model)


@pytest.mark.parametrize("model", [None, "", "   "])
def test_an_unresolvable_model_fails_closed(world, model):
    """It must not slip through the permissive path; the row is still visible and answerable."""
    with pytest.raises(HTTPException) as exc:
        checksheet_service._validate_na_answers(world, TEMPLATE, _values("N/A"), model)
    assert exc.value.detail["code"] == "N_A_NOT_ALLOWED_FOR_LOCO_MODEL"
    checksheet_service._validate_na_answers(world, TEMPLATE, _values("OK"), model)


def test_the_restricted_row_is_never_hidden(world):
    """required_for_loco_models must not behave like loco_models."""
    field = world.get(TemplateField, 61)
    assert field.loco_models is None
    for model in ("WAP-5", "WAP-7", "WAG9HC", None, "WAG12"):
        assert field.applies_to_loco_model(model) is True, model


def test_an_unrestricted_field_accepts_n_a_from_anyone(world):
    """"N/A" is just a value to every field that carries no restriction."""
    world.add(TemplateField(id=2, template_id=TEMPLATE, field_key="cp_02", field_label="Other",
                            field_type="select", options="OK, N/A", display_order=2, required=True,
                            is_active=True, page_number=1))
    world.commit()
    checksheet_service._validate_na_answers(
        world, TEMPLATE, [{"field_id": 2, "value": "N/A"}], "WAP-5")


def test_the_validator_names_no_section_template_or_model():
    """The rule is generic: it lives in the column, never in a branch."""
    import inspect

    source = inspect.getsource(checksheet_service._validate_na_answers)
    for forbidden in ("M7", "WAP5", "WAP-5", "MINSP", "cp_61"):
        assert forbidden not in source, forbidden
    assert "required_for_loco_models" in source


# ============================================================================ the two source files ==

def test_the_conventional_source_has_four_checksheets():
    d = json.loads((SOURCES / "m7hr_conventional_v1.json").read_text())
    codes = [e["code"] for e in d["equipment"]]
    assert codes == ["PNEUMATIC", "STRAINER", "FIRE_EXTINGUISHER", "SANDER"]
    counts = {e["code"]: sum(1 for c in e["checkpoints"] if c.get("kind") != "group") for e in d["equipment"]}
    assert counts == {"PNEUMATIC": 25, "STRAINER": 2, "FIRE_EXTINGUISHER": 3, "SANDER": 2}
    assert sum(counts.values()) == 32
    # 1.4 and 1.6 are reading tables, one child per printed blank.
    pneumatic = d["equipment"][0]["checkpoints"]
    assert [c["activity"] for c in pneumatic if c.get("parent") == "BC_PRESSURE"] == ["SA-9", "A-9"]
    assert [c["activity"] for c in pneumatic if c.get("parent") == "BRAKING_TIMES"] == [
        "SA-9", "A-9 (P)", "A-9 (G)", "BPSW"]
    # Readings stay text with the printed target - no numeric field is introduced anywhere.
    assert all("field_type" not in c for e in d["equipment"] for c in e["checkpoints"])
    standards = {c["activity"]: c["standard"] for c in pneumatic if c.get("parent") == "BC_PRESSURE"}
    assert standards == {"SA-9": "3.5 kg/cm²", "A-9": "1.8 kg/cm²"}
    # Inline (IC) rows only.
    assert sorted(c["sr"] for e in d["equipment"] for c in e["checkpoints"] if c["sch"] == "IC") == [
        "1.18", "1.2", "2.1"]


def test_the_3phase_source_has_four_checksheets():
    d = json.loads((SOURCES / "m7hr_3phase_v1.json").read_text())
    codes = [e["code"] for e in d["equipment"]]
    assert codes == ["PNEUMATIC", "FIRE_EXTINGUISHER", "DPWCS", "SAND_INJECTORS"]
    counts = {e["code"]: sum(1 for c in e["checkpoints"] if c.get("kind") != "group") for e in d["equipment"]}
    assert counts == {"PNEUMATIC": 51, "FIRE_EXTINGUISHER": 14, "DPWCS": 5, "SAND_INJECTORS": 2}
    assert sum(counts.values()) == 72

    pneumatic = d["equipment"][0]["checkpoints"]
    assert [c["activity"] for c in pneumatic if c.get("parent") == "G9_4"] == ["BP Drop", "FP Drop", "RS Drop"]
    assert sorted(c["sr"] for e in d["equipment"] for c in e["checkpoints"] if c["sch"] == "IC") == ["13", "15"]

    fire = d["equipment"][1]["checkpoints"]
    grid = [c["activity"] for c in fire if c.get("parent") == "G19_7"]
    assert len(grid) == 8
    assert grid[:4] == ["Cab 1 - 22.5kg CO2 pressure", "Cab 1 - 22.5kg CO2 date",
                        "Cab 1 - 2kg CO2 weight", "Cab 1 - 2kg CO2 date"]
    assert all(c.startswith("Cab 2") for c in grid[4:])

    sand = d["equipment"][3]["checkpoints"]
    twenty_one_two = [c for c in sand if c["sr"] == "21.2"]
    assert len(twenty_one_two) == 1, "21.2 prints two lines in one cell and stays ONE field"
    assert "Pre testing existing sander" in twenty_one_two[0]["activity"]
    assert "Outgoing working sander" in twenty_one_two[0]["activity"]


def test_only_points_18_carry_the_model_rule():
    d = json.loads((SOURCES / "m7hr_3phase_v1.json").read_text())
    ruled = [c for e in d["equipment"] for c in e["checkpoints"] if c.get("required_for_loco_models")]
    assert [c["sr"] for c in ruled] == ["18", "18.1", "18.2", "18.3"]
    for c in ruled:
        assert c["required_for_loco_models"] == ["WAP5"]
        assert c["ui"]["options"] == ["OK", "Not OK", "N/A"]
        assert "loco_models" not in c, "the rows are never hidden"


# =================================================================================== the migrations ==

def test_the_seeds_are_inert_and_carry_no_control():
    """A seed writes printed content only: no applicability, and no dropdown (the invariant
    tests/test_minor_inspection_ui_controls.py enforces for every seed)."""
    for name in ("065_seed_m7hr_conventional_minor_inspection.sql", "066_seed_m7hr_3phase_minor_inspection.sql"):
        body = (MIGRATIONS / name).read_text()
        assert "INSERT INTO checksheet_template_applicability" not in body
        assert "NO STAGE APPLICABILITY IS WRITTEN HERE" in body
        assert "'select'" not in body
        assert "required_for_loco_models" not in body


def test_the_control_and_the_model_rule_are_their_own_migration():
    body = (MIGRATIONS / "067_m7hr_ui_controls_and_model_rule.sql").read_text()
    assert "field_type = 'select'" in body
    assert "options = 'OK, Not OK, N/A'" in body
    assert "required_for_loco_models = ARRAY['WAP5']::text[]" in body
    # Scoped to the four printed rows, and nothing may be hidden by it.
    assert "'18', '18.1', '18.2', '18.3'" in body
    assert "a model-ruled row must not also be model-scoped" in body
    assert "has already been applied" in body


def test_only_068_activates():
    activation = (MIGRATIONS / "068_activate_m7hr_minor_inspection_applicability.sql").read_text()
    assert "INSERT INTO checksheet_template_applicability" in activation
    assert "expected 40 applicability rows" in activation


def test_the_activation_never_writes_to_a_visit():
    body = (MIGRATIONS / "068_activate_m7hr_minor_inspection_applicability.sql").read_text()
    for table in ("shed_visits", "shed_visit_checksheet_packages", "shed_visit_checksheet_requirements"):
        for verb in ("INSERT INTO", "UPDATE", "DELETE FROM"):
            assert f"{verb} {table}" not in body
    assert "frozen work packages changed during activation" in body
    assert "frozen visit requirements changed during activation" in body


def test_064_is_additive_and_leaves_every_existing_field_alone():
    body = (MIGRATIONS / "064_template_field_required_for_loco_model.sql").read_text()
    assert "ADD COLUMN required_for_loco_models TEXT[]" in body
    assert "UPDATE template_fields" not in body
    assert "expected every existing field to keep NULL" in body
