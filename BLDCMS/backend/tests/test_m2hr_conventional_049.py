"""Migration 049: M2-HR CONVENTIONAL 'I - Air Flow Relays' applies only where it has work.

Slot I has one checkpoint, printed IC -> runtime IA0 / IC / IC0. Migration 045 was generated before
variant-aware applicability existed and gave every slot all five variants, so a WAP-4 visit on IA or IB got
an Air Flow Relays requirement with nothing to fill. 049 deactivates exactly those two applicability rows;
045 is not modified. The source now declares applicability_mode 'variant_aware', so generating from it
yields the corrected state, while --all-variant-applicability still reproduces 045 byte-identically.

CONVENTIONAL after 046-049: IA 36, IA0 37, IB 30, IC 37, IC0 37.
"""

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.integration import resolve_applicability
from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader  # noqa: F401
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User  # noqa: F401
from app.models.user_session import UserSession  # noqa: F401
from app.services import minor_inspection_service
from tests.minor_inspection_fixtures import DATA, generator, seed_section
from tests.pantograph_fixtures import apply_revision

BACKEND = Path(__file__).resolve().parents[1]
MIGRATION = BACKEND / "migrations" / "049_m2hr_conventional_air_flow_relays_variant_aware.sql"
M045 = BACKEND / "migrations" / "045_seed_m2hr_conventional_minor_inspection.sql"
SOURCE = DATA / "m2hr_conventional_v1.json"
MINOR = ("IA", "IA0", "IB", "IC", "IC0")
# Pinned: 045 is applied in production and is never edited.
M045_SHA256 = "00017312ce5c9b21810d37959488ca13c97c527f06509761c80212472cb69332"
M35 = {"M35-Aux": ("m35aux_conventional", "MINSP-M35AUX-CONV", True),
       "M35-CP": ("m35cp_conventional", "MINSP-M35CP-CONV", False),
       "M35-TM": ("m35tm_conventional", "MINSP-M35TM-CONV", True)}


def _generate(tmp_path, *flags):
    out, audit = tmp_path / M045.name, tmp_path / "a.json"
    subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"), str(SOURCE),
                    "--section-code", "M2-HR", "--template-prefix", "MINSP-M2HR-CONV", "--verify-technology-scoped",
                    "--no-stage-configuration-row", *flags, "--migration", str(out), "--audit", str(audit)],
                   check=True, cwd=BACKEND)
    return out.read_text(), json.loads(audit.read_text())


def _variant_rows(sql):
    block = sql[sql.index("INSERT INTO _mi_template_variants VALUES"):]
    return re.findall(r"\('(MINSP-M2HR-CONV-[A-P])', '(IA0|IA|IB|IC0|IC)'\)", block[:block.index(";")])


# ============================================================ history and source of truth ==

def test_migration_045_history_is_untouched(tmp_path):
    assert hashlib.sha256(M045.read_bytes()).hexdigest() == M045_SHA256
    sql, _ = _generate(tmp_path, "--all-variant-applicability")
    assert sql == M045.read_text()
    assert "CROSS JOIN (VALUES ('IA'), ('IA0'), ('IB'), ('IC'), ('IC0'))" in sql


def test_the_source_declares_variant_aware_and_generates_the_corrected_state(tmp_path):
    source = json.loads(SOURCE.read_text())["source"]
    assert source["applicability_mode"] == "variant_aware"
    assert "049" in source["applicability_history"]

    sql, audit = _generate(tmp_path)                                  # no flag: the source's own behaviour
    rows = _variant_rows(sql)
    assert sorted(v for code, v in rows if code.endswith("-I")) == ["IA0", "IC", "IC0"]
    others = {}
    for code, v in rows:
        if not code.endswith("-I"):
            others.setdefault(code, set()).add(v)
    assert len(others) == 15 and all(v == set(MINOR) for v in others.values())
    by_slot = {e["source_code"]: e["performas"][0]["applicable_variants"] for e in audit["equipment"]}
    assert by_slot["I"] == ["IA0", "IC", "IC0"]
    assert all(v == list(MINOR) for code, v in by_slot.items() if code != "I")


def test_the_two_flags_cannot_be_combined(tmp_path):
    result = subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"), str(SOURCE),
                             "--section-code", "M2-HR", "--template-prefix", "X", "--all-variant-applicability",
                             "--variant-aware-applicability", "--migration", str(tmp_path / "x.sql"),
                             "--audit", str(tmp_path / "x.json")], cwd=BACKEND, capture_output=True, text=True)
    assert result.returncode != 0 and "mutually exclusive" in result.stderr


# ======================================================================= the migration ==

def test_049_changes_only_the_ia_and_ib_applicability_of_slot_i():
    body = MIGRATION.read_text()
    updates = [line.strip() for line in body.splitlines() if re.match(r"\s*UPDATE\b", line)]

    assert updates == ["UPDATE checksheet_template_applicability a SET is_active = FALSE"]
    stmt = body[body.index("UPDATE checksheet_template_applicability"):]
    stmt = stmt[:stmt.index(";")]
    assert "t.template_code = 'MINSP-M2HR-CONV-I' AND t.version = 1" in stmt
    assert "a.schedule_variant IN ('IA', 'IB')" in stmt and "a.workflow_stage_type = 'SCHEDULE_INSPECTION'" in stmt
    assert not re.search(r"\b(DELETE\s+FROM|TRUNCATE|INSERT\s+INTO)\b", body.replace("CREATE TEMP TABLE", ""))
    assert "045_seed" not in body.replace("(M2-HR CONVENTIONAL, applied", "")


def test_049_is_guarded_on_every_approved_precondition():
    body = MIGRATION.read_text()
    for guard in ("expected exactly one section M2-HR",
                  "expected exactly one active M2-HR/CONVENTIONAL slot I - Air Flow Relays",
                  "expected exactly one active template MINSP-M2HR-CONV-I v1 on slot I",
                  "has % fields, expected 1",
                  "does not carry its one printed IC checkpoint",
                  "is not scheduled IA0 / IC / IC0",
                  "has % applicability rows, expected 5",
                  "IA0 / IC / IC0 applicability is not all active and required",
                  "shed visits exist (%)", "checksheets exist (%)",
                  # after the change
                  "active applicability did not fall by exactly two", "another applicability row changed",
                  "a template field changed", "empty Minor requirements remain"):
        assert guard in body, guard


def test_049_refuses_a_second_run():
    assert ("049 already applied or state changed: % of the IA / IB applicability rows of slot I are active, "
            "expected 2") in MIGRATION.read_text()


# ============================================================================ database ==

@pytest.fixture()
def w():
    """CONVENTIONAL as production is after 046-048 (M1-HR 042 + 044, M2-HR 045 with all five variants, the three
    M35 sections) plus the live 3_PHASE M2-HR - then 049's effect: slot I loses IA and IB."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    sections = {n: Section(name=n) for n in ("M1-HR", "M2-HR", "M35-Aux", "M35-CP", "M35-TM")}
    db.add_all(sections.values())
    db.add_all([Locomotive(loco_number="22324", loco_model="WAP-4", technology="CONVENTIONAL", is_active=True),
                Locomotive(loco_number="30476", loco_model="WAP-7", technology="3_PHASE", is_active=True)])
    db.commit()
    seed_section(db, DATA / "m2hr_3phase_v1.json", sections["M2-HR"].id, "M2-HR", "MINSP-M2HR-3PH")
    seed_section(db, DATA / "m1hr_conventional_v1.json", sections["M1-HR"].id, "M1-HR", "MINSP-M1HR-CONV",
                 technology="CONVENTIONAL", stage_configuration_row=False)
    apply_revision(db, sections["M1-HR"].id, technologies=("CONVENTIONAL",))
    m2 = seed_section(db, SOURCE, sections["M2-HR"].id, "M2-HR", "MINSP-M2HR-CONV",
                      technology="CONVENTIONAL", stage_configuration_row=False)       # 045 as applied
    for name, (stem, prefix, aware) in M35.items():
        seed_section(db, DATA / f"{stem}_v1.json", sections[name].id, name, prefix, technology="CONVENTIONAL",
                     stage_configuration_row=False, variant_aware_applicability=aware)

    def applicability():
        return {(t.template_code, a.schedule_variant): (a.is_active, a.is_required)
                for t in db.query(ChecksheetTemplate).all()
                for a in db.query(ChecksheetTemplateApplicability).filter_by(template_id=t.id)}

    before = applicability()
    totals_before = {v: len(_requirements(db, "WAP-4", v)) for v in MINOR}
    three_before = {v: sorted(_requirements(db, "WAP-7", v)) for v in MINOR}
    # 049, row for row: deactivate slot I's IA and IB SCHEDULE_INSPECTION applicability.
    tpl_i = m2["templates"]["I"]
    for row in db.query(ChecksheetTemplateApplicability).filter_by(template_id=tpl_i.id):
        if row.schedule_variant in ("IA", "IB"):
            row.is_active = False
    db.commit()
    yield {"db": db, "m2": m2, "tpl_i": tpl_i, "before": before, "after": applicability(),
           "totals_before": totals_before, "three_before": three_before}
    db.close()


def _requirements(db, loco_type, variant):
    items = resolve_applicability(loco_type=loco_type, schedule_family="MINOR", schedule_variant=variant,
                                  workflow_stage_type="SCHEDULE_INSPECTION", db=db)
    return {i.minor_inspection_equipment_id: i for i in items if i.minor_inspection_equipment_id}


def _m2hr_codes(w, variant):
    return {i.minor_inspection_equipment_code for i in _requirements(w["db"], "WAP-4", variant).values()
            if i.section_name == "M2-HR"}


@pytest.mark.parametrize("variant,present", [("IA", False), ("IA0", True), ("IB", False), ("IC", True), ("IC0", True)])
def test_air_flow_relays_appears_only_where_it_has_work(w, variant, present):
    assert ("I" in _m2hr_codes(w, variant)) is present
    count = minor_inspection_service.result_checkpoint_count(w["db"], w["tpl_i"].id, variant)
    assert count == (1 if present else 0)


def test_no_empty_requirement_remains_anywhere(w):
    db = w["db"]
    for t in db.query(ChecksheetTemplate).filter(ChecksheetTemplate.minor_inspection_equipment_id.isnot(None),
                                                 ChecksheetTemplate.is_active.is_(True)):
        for a in db.query(ChecksheetTemplateApplicability).filter_by(template_id=t.id, is_active=True):
            assert minor_inspection_service.result_checkpoint_count(db, t.id, a.schedule_variant) > 0, \
                (t.template_code, a.schedule_variant)


def test_exactly_the_two_rows_changed_and_the_other_15_slots_are_unchanged(w):
    changed = {k: (w["before"][k], v) for k, v in w["after"].items() if w["before"][k] != v}
    assert changed == {("MINSP-M2HR-CONV-I", "IA"): ((True, True), (False, True)),
                       ("MINSP-M2HR-CONV-I", "IB"): ((True, True), (False, True))}
    for variant in MINOR:
        assert _m2hr_codes(w, variant) - {"I"} == {chr(ord("A") + n) for n in range(16)} - {"I"}


def test_045_plus_049_equals_what_the_source_now_generates(w):
    """The reconciled production state and the source's declared state are one and the same."""
    desired = {}
    for e in generator.load(SOURCE)["equipment"]:
        for v in generator.template_variants(e["performas"][0]):
            desired[(f"MINSP-M2HR-CONV-{e['code']}", v)] = True
    live = {k for k, (active, _req) in w["after"].items() if k[0].startswith("MINSP-M2HR-CONV-") and active}
    assert live == set(desired)


@pytest.mark.parametrize("variant,before,after", [("IA", 37, 36), ("IA0", 37, 37), ("IB", 31, 30),
                                                  ("IC", 37, 37), ("IC0", 37, 37)])
def test_conventional_package_totals(w, variant, before, after):
    assert w["totals_before"][variant] == before
    assert len(_requirements(w["db"], "WAP-4", variant)) == after
    for stage in ("TEST_BEFORE", "TEST_AFTER"):
        assert resolve_applicability(loco_type="WAP-4", schedule_family="MINOR", schedule_variant=variant,
                                     workflow_stage_type=stage, db=w["db"]) == []


def test_3_phase_m2hr_is_unchanged(w):
    for variant in MINOR:
        assert sorted(_requirements(w["db"], "WAP-7", variant)) == w["three_before"][variant]
    assert all(v == w["before"][k] for k, v in w["after"].items() if k[0].startswith("MINSP-M2HR-3PH-"))
