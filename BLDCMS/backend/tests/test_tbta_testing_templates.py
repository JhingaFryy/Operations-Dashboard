"""The TB/TA Testing performa change: retire the combined 3PH-TBTA, add Pneumatic + Electric.

Two layers, deliberately separated:

  * PURE  - the JSON transcriptions and the generator that turns them into SQL. These need no
            database and assert the exact counts the migrations claim, so a JSON edit that
            changes the shape of a performa fails here rather than in production.
  * ORM   - the applicability END STATE that migration 082 produces, rebuilt with the ORM and
            exercised through the REAL resolver (resolve_applicable_templates). The migrations
            themselves are PostgreSQL (DO $$ blocks, set_config) and cannot run on the SQLite
            test engine; they were rehearsed against a production-copy PostgreSQL cluster
            instead, and what is asserted here is the behaviour that rehearsal produced.
"""

import json
import re
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue
from app.models.equipment import Equipment  # noqa: F401 - registers table
from app.models.locomotive import Locomotive
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField
from app.models.user import User  # noqa: F401
from app.models.user_session import UserSession  # noqa: F401 - User relationship target
from app.services.checksheet_template_applicability_service import resolve_applicable_templates

BACKEND = Path(__file__).resolve().parent.parent
DATA = BACKEND / "scripts" / "data"
MIGRATIONS = BACKEND / "migrations"

PNEUMATIC = DATA / "tbta_pneumatic_3phase_v1.json"
ELECTRIC = DATA / "tbta_electric_3phase_v1.json"

#: The counts the migration headers and the production rehearsal both state. Asserted, not assumed.
EXPECTED = {
    "3PH-PNEU-TBTA": {"name": "Pneumatic Testing", "total": 99, "headings": 23, "answers": 76},
    "3PH-ELEC-TBTA": {"name": "Electric Testing", "total": 160, "headings": 38, "answers": 122},
}

VARIANTS = ("IA", "IA0", "IB", "IC", "IC0")
TBTA_STAGES = ("TEST_BEFORE", "TEST_AFTER")


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# =============================================================================================
# 1-4. The transcriptions themselves.
# =============================================================================================


@pytest.mark.parametrize("path", [PNEUMATIC, ELECTRIC])
def test_transcription_is_structurally_valid(path):
    """Runs the generator's OWN validator, so the test and the migration build agree on what
    'valid' means. A JSON that fails here cannot produce SQL at all."""
    import sys

    sys.path.insert(0, str(BACKEND))
    from scripts.build_tbta_testing_seed import validate

    validate(load(path))  # raises on any structural defect


@pytest.mark.parametrize("path", [PNEUMATIC, ELECTRIC])
def test_field_counts_match_the_declared_totals(path):
    source = load(path)
    expected = EXPECTED[source["template_code"]]
    fields = source["fields"]
    headings = [f for f in fields if f["field_type"] == "group"]
    answers = [f for f in fields if f["field_type"] != "group"]

    assert len(fields) == expected["total"]
    assert len(headings) == expected["headings"]
    assert len(answers) == expected["answers"]


@pytest.mark.parametrize("path", [PNEUMATIC, ELECTRIC])
def test_template_name_and_code_are_exact(path):
    source = load(path)
    code = source["template_code"]
    assert code in EXPECTED, f"unexpected template_code {code}"
    # Exact strings, as approved. Spelling is corrected relative to the source FILENAMES
    # ('Pneumatic tesing.pdf' / 'ELECTRIC TESING.pdf') and the Electric page heading
    # ('Elecrtic Testing') - the template names must not inherit those typos.
    assert source["template_name"] == EXPECTED[code]["name"]
    assert source["technology"] == "3_PHASE"
    assert source["workflow_stage_types"] == ["TEST_BEFORE", "TEST_AFTER"]
    assert sorted(source["schedule_variants"]) == sorted(VARIANTS)


@pytest.mark.parametrize("path", [PNEUMATIC, ELECTRIC])
def test_every_parent_is_emitted_before_its_children(path):
    """The generated SQL publishes each row's id under its field_key and looks a parent up by
    key, so a forward reference would silently resolve to nothing at runtime."""
    fields = load(path)["fields"]
    seen = set()
    for f in fields:
        if f.get("parent_key"):
            assert f["parent_key"] in seen, f"{f['field_key']} precedes its parent"
        seen.add(f["field_key"])


@pytest.mark.parametrize("path", [PNEUMATIC, ELECTRIC])
def test_no_hindi_labels_are_fabricated(path):
    """Both source documents are English-only. An invented Hindi label would be worse than none."""
    assert all(f["label_hi"] is None for f in load(path)["fields"])


def test_the_two_performas_do_not_share_a_field_key():
    """field_key is only unique per template in the database, but a collision across the two
    would mean a copy-paste error in one of the transcriptions."""
    pneu = {f["field_key"] for f in load(PNEUMATIC)["fields"]}
    elec = {f["field_key"] for f in load(ELECTRIC)["fields"]}
    assert pneu & elec == set()


# =============================================================================================
# 5 + 15. The generated seed migrations: inert, and safe to re-run.
# =============================================================================================


@pytest.mark.parametrize(
    "migration,code",
    [("080_seed_tbta_pneumatic_3phase.sql", "3PH-PNEU-TBTA"),
     ("081_seed_tbta_electric_3phase.sql", "3PH-ELEC-TBTA")],
)
def test_seed_migration_is_inert(migration, code):
    """080 and 081 must create a template and its fields and NOTHING ELSE. A template with no
    applicability row is invisible to resolve_applicable_templates, which is what makes the
    seeds safe to apply ahead of the behaviour change."""
    sql = (MIGRATIONS / migration).read_text(encoding="utf-8")

    assert f"'{code}'" in sql
    assert "INSERT INTO checksheet_templates" in sql
    assert "INSERT INTO template_fields" in sql
    # The only mention of the applicability table is the guard that forbids writing to it.
    assert "INSERT INTO checksheet_template_applicability" not in sql
    assert "stays inert until activation" in sql


@pytest.mark.parametrize(
    "migration", ["080_seed_tbta_pneumatic_3phase.sql", "081_seed_tbta_electric_3phase.sql"]
)
def test_seed_migration_refuses_a_second_run(migration):
    sql = (MIGRATIONS / migration).read_text(encoding="utf-8")
    assert "already exists - this seed has already run" in sql
    # The file opens with its generated header comment, so assert on statements, not position.
    statements = [ln.strip() for ln in sql.splitlines() if ln.strip() and not ln.strip().startswith("--")]
    assert statements[0] == "BEGIN;" and statements[-1] == "COMMIT;"


@pytest.mark.parametrize(
    "migration,code", [("080_seed_tbta_pneumatic_3phase.sql", "3PH-PNEU-TBTA"),
                       ("081_seed_tbta_electric_3phase.sql", "3PH-ELEC-TBTA")],
)
def test_generated_sql_asserts_the_same_counts_as_the_json(migration, code):
    """The migration's own post-conditions must match the transcription. If someone edits the
    JSON and forgets to regenerate, these two numbers drift apart and this test catches it."""
    sql = (MIGRATIONS / migration).read_text(encoding="utf-8")
    e = EXPECTED[code]
    assert f"expected {e['total']} template_fields rows" in sql
    assert f"expected {e['answers']} answer cells" in sql
    assert f"expected {e['headings']} group headings" in sql
    # One INSERT per transcribed row.
    assert sql.count("INSERT INTO template_fields") == e["total"]


def test_activation_migration_retires_without_deleting():
    sql = (MIGRATIONS / "082_activate_tbta_testing_and_retire_combined.sql").read_text(encoding="utf-8")

    # Retirement is a flag flip on BOTH axes the resolver checks.
    assert "UPDATE checksheet_template_applicability" in sql and "is_active = FALSE" in sql
    assert "UPDATE checksheet_templates SET is_active = FALSE" in sql
    # NOTHING is deleted. This is the whole data-safety promise of the change.
    assert not re.search(r"\bDELETE\s+FROM\b", sql, re.IGNORECASE)
    assert not re.search(r"\bDROP\s+TABLE\b", sql, re.IGNORECASE)
    assert not re.search(r"\bTRUNCATE\b", sql, re.IGNORECASE)
    # 20 new applicability rows, and a refusal to run twice.
    assert "expected to insert 20 applicability rows" in sql
    assert "activation has already happened" in sql
    # History is compared against a baseline captured before any write.
    assert "historical checksheet count changed" in sql
    assert "historical answer count changed" in sql


def test_activation_migration_leaves_the_other_two_performas_alone():
    sql = (MIGRATIONS / "082_activate_tbta_testing_and_retire_combined.sql").read_text(encoding="utf-8")
    assert "CONVENTIONAL Bogie applicability changed" in sql
    assert "3_PHASE Bogie applicability changed" in sql
    assert "the number of templates changed - this migration creates none" in sql


# =============================================================================================
# 6-14. The END STATE, exercised through the real resolver.
# =============================================================================================


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield db
    finally:
        db.close()


def _template(db, code, name, technology, section_id, is_active=True):
    t = ChecksheetTemplate(template_code=code, version=1, equipment_id=None,
                           section_id=section_id, technology=technology,
                           template_name=name, is_active=is_active)
    db.add(t)
    db.flush()
    return t


def _applicability(db, template, *, active=True):
    for variant in VARIANTS:
        for stage in TBTA_STAGES:
            db.add(ChecksheetTemplateApplicability(
                template_id=template.id, schedule_family="MINOR", schedule_variant=variant,
                workflow_stage_type=stage, is_required=True, is_active=active))
    db.flush()


@pytest.fixture()
def world(db_session):
    """The state migration 082 leaves behind, rebuilt with the ORM.

    The combined performa is RETIRED - inactive template, inactive applicability - but its rows,
    its fields and its history are all still present, exactly as 082 leaves them.
    """
    db = db_session
    shift = Section(id=18, name="SHIFT", code="SHIFT")
    db.add(shift)
    db.add(Locomotive(id=9001, loco_number="SCRATCH1", loco_model="WAG9", technology="3_PHASE"))
    db.flush()

    old = _template(db, "3PH-TBTA", "3 Phase Loco Test Before / Test After", "3_PHASE", 18,
                    is_active=False)
    bogie3 = _template(db, "3PH-BOGIE-TBTA",
                       "3 Phase Loco Bogie & Under Frame Test Before / Test After", "3_PHASE", 18)
    conv = _template(db, "CONV-BOGIE-TBTA",
                     "Conventional Loco Bogie & Under Frame Test Before / Test After",
                     "CONVENTIONAL", 18)
    pneu = _template(db, "3PH-PNEU-TBTA", "Pneumatic Testing", "3_PHASE", 18)
    elec = _template(db, "3PH-ELEC-TBTA", "Electric Testing", "3_PHASE", 18)

    _applicability(db, old, active=False)   # retired, rows retained
    _applicability(db, bogie3)
    _applicability(db, conv)
    _applicability(db, pneu)
    _applicability(db, elec)

    # History on the retired performa: a field, an APPROVED checksheet, and an answer.
    field = TemplateField(template_id=old.id, field_key="legacy_f1", field_label="Legacy checkpoint",
                          field_type="text", display_order=1, required=True, is_active=True,
                          is_deleted=False, page_number=1)
    db.add(field)
    db.flush()
    header = ChecksheetHeader(locomotive_id=9001, section_id=18, template_id=old.id,
                              technician_mobile="9999999999", status="APPROVED", shed_visit_id=7001,
                              schedule_family="MINOR", schedule_variant="IA",
                              workflow_stage_type="TEST_BEFORE")
    db.add(header)
    db.flush()
    db.add(ChecksheetValue(checksheet_id=header.id, field_id=field.id, field_value="historical"))
    db.commit()
    return {"db": db, "old": old, "bogie3": bogie3, "conv": conv, "pneu": pneu, "elec": elec,
            "header": header, "field": field}


def _names(db, technology, variant, stage):
    rows = resolve_applicable_templates(db, technology=technology, schedule_family="MINOR",
                                        schedule_variant=variant, workflow_stage_type=stage)
    return sorted(r.template.template_name for r in rows)


@pytest.mark.parametrize("stage", TBTA_STAGES)
@pytest.mark.parametrize("variant", VARIANTS)
def test_three_phase_resolves_to_exactly_the_three_expected_performas(world, variant, stage):
    assert _names(world["db"], "3_PHASE", variant, stage) == [
        "3 Phase Loco Bogie & Under Frame Test Before / Test After",
        "Electric Testing",
        "Pneumatic Testing",
    ]


@pytest.mark.parametrize("stage", TBTA_STAGES)
@pytest.mark.parametrize("variant", VARIANTS)
def test_the_retired_performa_never_resolves_again(world, variant, stage):
    rows = resolve_applicable_templates(world["db"], technology="3_PHASE", schedule_family="MINOR",
                                        schedule_variant=variant, workflow_stage_type=stage)
    assert all(r.template.template_code != "3PH-TBTA" for r in rows)


@pytest.mark.parametrize("stage", TBTA_STAGES)
@pytest.mark.parametrize("variant", VARIANTS)
def test_conventional_is_unchanged(world, variant, stage):
    """CONVENTIONAL keeps Bogie & Underframe alone - this change is 3_PHASE only."""
    assert _names(world["db"], "CONVENTIONAL", variant, stage) == [
        "Conventional Loco Bogie & Under Frame Test Before / Test After"
    ]


def test_the_retirement_is_double_locked(world):
    """The resolver filters on applicability.is_active AND template.is_active. 082 flips both, so
    re-activating one by hand is not enough to bring the old performa back by accident."""
    db, old = world["db"], world["old"]
    assert old.is_active is False
    rows = db.query(ChecksheetTemplateApplicability).filter_by(template_id=old.id).all()
    assert len(rows) == 10, "retired rows must be RETAINED, not deleted"
    assert all(r.is_active is False for r in rows)


def test_history_on_the_retired_performa_survives_and_stays_readable(world):
    """Viewing and reporting read header -> template_id -> template_fields and never consult
    applicability, so retiring a template cannot hide a checksheet already filled under it."""
    db = world["db"]
    header = db.query(ChecksheetHeader).filter_by(template_id=world["old"].id).one()
    assert header.status == "APPROVED"
    assert header.template is not None
    assert header.template.template_code == "3PH-TBTA"
    assert db.query(ChecksheetValue).filter_by(checksheet_id=header.id).count() == 1
    assert db.query(TemplateField).filter_by(template_id=world["old"].id).count() == 1


def test_a_pinned_requirement_on_the_retired_performa_is_still_identifiable(world):
    """A visit frozen before the change pins template_id. The template row and its fields must
    still be loadable by that id - which is exactly what the pinned-fallback path in
    frozen_work_package.py needs to keep such a visit workable."""
    db = world["db"]
    pinned_id = world["old"].id
    template = db.get(ChecksheetTemplate, pinned_id)
    assert template is not None
    assert template.fields != []


def test_the_new_performas_are_section_wide_and_equipment_less(world):
    """Same shape as the performas they join: section-owned, no equipment, not Minor-Inspection
    source-controlled. A stray equipment_id would make them resolve down a different path."""
    for key in ("pneu", "elec"):
        t = world[key]
        assert t.equipment_id is None
        assert t.minor_inspection_equipment_id is None
        assert t.section_id == 18
        assert t.technology == "3_PHASE"
        assert t.is_active is True


def test_no_schedule_inspection_row_was_created(world):
    db = world["db"]
    for key in ("pneu", "elec"):
        assert db.query(ChecksheetTemplateApplicability).filter_by(
            template_id=world[key].id, workflow_stage_type="SCHEDULE_INSPECTION").count() == 0
