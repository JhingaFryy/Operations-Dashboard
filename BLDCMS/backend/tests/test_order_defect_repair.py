"""The forward-only repair of the two ordering defects the production audit found.

Neither defect is left to be healed by chance the next time an Admin happens to reorder something:
migration 070 repairs exactly the three templates that carry them, and nothing else.

  * template 326 (MINSP-M4HR-3PH-BUFFERS) - template_fields.display_order is clean 1..15 but
    minor_inspection_checkpoint.display_order drifted from it on 11 rows (an earlier reorder moved
    the fields and left the mirror behind). The mirror is brought back to the fields; the fields
    themselves do not move.
  * templates 5 and 162 - 3 and 5 duplicate display_order pairs. Renumbered contiguous 1..N in
    their current order.
"""

from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.base import Base
from app.models.checksheet_template import ChecksheetTemplate
from app.models.minor_inspection import MinorInspectionCheckpoint, MinorInspectionEquipment
from app.models.section import Section
from app.models.template_field import TemplateField
from app.models.user_session import UserSession  # noqa: F401 - mapper registration
from app.services import template_field_ordering as ordering

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "070_repair_template_field_ordering_defects.sql"
DRIFT_TEMPLATE = 326
DUP_TEMPLATES = (5, 162)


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
def drifted(db):
    """Template 326 exactly as production holds it: fields 1..15, mirror a mismatched permutation."""
    db.add(Section(id=10, name="M4-HR"))
    db.add(MinorInspectionEquipment(id=1, section_id=10, technology="3_PHASE", source_code="BUFFERS",
                                    source_code_is_printed=True, name="Buffers", display_order=1,
                                    is_active=True))
    db.add(ChecksheetTemplate(id=DRIFT_TEMPLATE, template_code="MINSP-M4HR-3PH-BUFFERS", version=1,
                              section_id=10, technology="3_PHASE", template_name="Buffers",
                              is_active=True, minor_inspection_equipment_id=1))
    db.commit()
    # (field_id, field_order, mirror_order, serial) - the real production rows.
    rows = [(20405, 1, 1, "1"), (20406, 2, 2, "2"), (20407, 3, 3, "3"), (20408, 4, 4, "4"),
            (22323, 5, 12, None), (22322, 6, 11, None), (22324, 7, 13, None), (22325, 8, 14, None),
            (22326, 9, 15, None), (20410, 10, 6, None), (20411, 11, 7, None), (20412, 12, 8, None),
            (20413, 13, 9, None), (20414, 14, 10, None), (20409, 15, 5, "5")]
    for field_id, field_order, _mirror, _serial in rows:
        db.add(TemplateField(id=field_id, template_id=DRIFT_TEMPLATE, field_key=f"cp_{field_order:02d}",
                             field_label=f"Checkpoint {field_order}", field_type="text",
                             display_order=field_order, required=True,
                             is_active=field_id != 20409, page_number=1))
    db.commit()
    for index, (field_id, _order, mirror_order, serial) in enumerate(rows, start=1):
        db.add(MinorInspectionCheckpoint(id=index, minor_inspection_equipment_id=1,
                                         template_id=DRIFT_TEMPLATE, template_field_id=field_id,
                                         source_serial_no=serial, display_order=mirror_order,
                                         is_active=True))
    db.commit()
    return db


def _drift_count(db):
    return sum(1 for cp in db.query(MinorInspectionCheckpoint).all()
               if cp.display_order != db.get(TemplateField, cp.template_field_id).display_order)


def test_the_drift_defect_is_reproduced(drifted):
    assert _drift_count(drifted) == 11


def test_normalizing_brings_the_mirror_back_without_moving_the_fields(drifted):
    """The canonical reorder logic is what the migration reproduces in SQL."""
    db = drifted
    before_field_order = [(f.id, f.display_order) for f in ordering.ordered_fields(db, DRIFT_TEMPLATE)]
    serials_before = {cp.id: cp.source_serial_no for cp in db.query(MinorInspectionCheckpoint).all()}

    ordering.normalize(db, DRIFT_TEMPLATE)
    db.commit()

    assert _drift_count(db) == 0, "the mirror now agrees with the runtime order"
    assert [(f.id, f.display_order) for f in ordering.ordered_fields(db, DRIFT_TEMPLATE)] == before_field_order
    assert {cp.id: cp.source_serial_no for cp in db.query(MinorInspectionCheckpoint).all()} == serials_before
    orders = sorted(cp.display_order for cp in db.query(MinorInspectionCheckpoint).all())
    assert orders == list(range(1, 16)), "the mirror is contiguous and collision-free"


@pytest.fixture()
def duplicated(db):
    """Templates 5 and 162 with the exact duplicate pairs production holds."""
    db.add(Section(id=8, name="M2-HR"))
    # Production's duplicate orders are 48/49/58 on template 5 and 15/21/27/38/39 on 162. The
    # template here is 10 rows long, so the same NUMBER of distinct duplicate pairs is reproduced on
    # orders that exist - what the repair has to resolve is the pairs, not their values.
    for template_id, duplicates in ((5, (3, 5, 7)), (162, (2, 4, 6, 8, 9))):
        db.add(ChecksheetTemplate(id=template_id, template_code=f"T{template_id}", version=1,
                                  section_id=8, technology="3_PHASE", template_name=f"T{template_id}",
                                  is_active=True))
        db.commit()
        field_id = template_id * 1000
        for order in range(1, 11):
            field_id += 1
            db.add(TemplateField(id=field_id, template_id=template_id, field_key=f"f{order}",
                                 field_label=f"Field {order}", field_type="text",
                                 display_order=order, required=True, is_active=True, page_number=1))
        for order in duplicates:
            field_id += 1
            db.add(TemplateField(id=field_id, template_id=template_id, field_key=f"dup{order}",
                                 field_label=f"Duplicate at {order}", field_type="text",
                                 display_order=order, required=True, is_active=True,
                                 page_number=1))
        db.commit()
    return db


def _duplicate_pairs(db, template_id):
    seen = {}
    for field in db.query(TemplateField).filter(TemplateField.template_id == template_id).all():
        seen.setdefault(field.display_order, []).append(field.id)
    return sum(1 for ids in seen.values() if len(ids) > 1)


def test_the_duplicate_defect_is_reproduced(duplicated):
    assert _duplicate_pairs(duplicated, 5) == 3
    assert _duplicate_pairs(duplicated, 162) == 5


@pytest.mark.parametrize("template_id,expected", [(5, 13), (162, 15)])
def test_normalizing_removes_duplicates_and_keeps_the_order(duplicated, template_id, expected):
    db = duplicated
    before = [f.id for f in ordering.ordered_fields(db, template_id)]

    ordering.normalize(db, template_id)
    db.commit()

    assert _duplicate_pairs(db, template_id) == 0
    fields = ordering.ordered_fields(db, template_id)
    assert [f.display_order for f in fields] == list(range(1, expected + 1))
    assert [f.id for f in fields] == before, "relative order is preserved; only the numbers change"


# ========================================================================== the migration contract ==

def test_the_migration_is_scoped_to_the_audited_templates():
    body = MIGRATION.read_text()
    assert "v_drift_template  CONSTANT int   := 326" in body
    assert "v_dup_templates   CONSTANT int[] := ARRAY[5, 162]" in body
    assert "v_expected_drift  CONSTANT int   := 11" in body
    assert "expected 8 duplicate display_order pairs" in body


def test_the_migration_asserts_its_before_and_after_state():
    body = MIGRATION.read_text()
    assert "this database is not the one that was audited" in body       # before
    assert "duplicate display_order pair(s) remain" in body              # after
    assert "still not contiguous 1..N" in body                           # after


def test_the_migration_leaves_provenance_history_and_metadata_alone():
    body = MIGRATION.read_text()
    assert "a printed source serial changed" in body
    assert "stored checksheet values changed" in body
    assert "a field changed in some column other than display_order" in body
    assert "UPDATE minor_inspection_instance_field" not in body
    assert "UPDATE checksheet_value" not in body
    assert "DELETE" not in body


def test_the_migration_uses_a_positive_staging_range():
    """Both mirrors carry CHECK (display_order > 0): a negative staging value would be refused."""
    body = MIGRATION.read_text()
    assert "v_staging         CONSTANT int   := 1000000" in body
    assert "- v_staging" in body and "v_staging +" in body
