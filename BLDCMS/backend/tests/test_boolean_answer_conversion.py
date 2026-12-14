"""Technician-answer booleans become the OK / Not OK list, without rewriting history.

Migration 069 converts every `boolean` ANSWER control to a `select` carrying "OK, Not OK". The
checksheets already submitted against those controls hold the literal 'true' the control wrote;
they are history and are left exactly as stored. Only the READING is normalised, in one place
(app/domain/answer_display.py), so a submitted or signed record keeps the bytes it was signed with.
"""

from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.base import Base
from app.domain.answer_display import display_answer, field_uses_ok_not_ok, is_legacy_boolean_answer
from app.models.template_field import TemplateField
from app.models.user_session import UserSession  # noqa: F401 - mapper registration

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "069_convert_boolean_answer_fields_to_select.sql"


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()


def _field(**kw):
    return TemplateField(id=kw.pop("id", 1), template_id=1, field_key="cp_01", field_label="Check",
                         display_order=1, required=True, is_active=True, page_number=1, **kw)


# ============================================================ reading a legacy answer as OK/Not OK ==

@pytest.mark.parametrize("stored,expected", [
    ("true", "OK"), ("True", "OK"), (" TRUE ", "OK"), ("yes", "OK"), ("1", "OK"),
    ("false", "Not OK"), ("False", "Not OK"), ("no", "Not OK"), ("0", "Not OK"),
])
def test_a_legacy_boolean_answer_reads_as_its_equivalent(stored, expected):
    boolean_field = _field(field_type="boolean")
    converted = _field(field_type="select", options="OK, Not OK")
    assert display_answer(stored, boolean_field) == expected
    assert display_answer(stored, converted) == expected


@pytest.mark.parametrize("stored", ["OK", "Not OK"])
def test_a_canonical_answer_is_returned_unchanged(stored):
    assert display_answer(stored, _field(field_type="select", options="OK, Not OK")) == stored


@pytest.mark.parametrize("stored", ["1", "0", "3.5", "0.15 kg/cm2", "", "Checked OK"])
def test_a_reading_is_never_rewritten(stored):
    """"1" and "0" are perfectly good answers to a measurement - the mapping must not touch them."""
    assert display_answer(stored, _field(field_type="number")) == stored
    assert display_answer(stored, _field(field_type="text")) == stored
    assert display_answer(stored) == stored or stored in ("1", "0")


def test_none_stays_none():
    assert display_answer(None, _field(field_type="boolean")) is None


def test_which_fields_use_the_ok_not_ok_reading():
    assert field_uses_ok_not_ok(_field(field_type="boolean")) is True
    assert field_uses_ok_not_ok(_field(field_type="select", options="OK, Not OK")) is True
    assert field_uses_ok_not_ok(_field(field_type="select", options="Ensured, Not Ensured")) is False
    assert field_uses_ok_not_ok(_field(field_type="text")) is False
    assert field_uses_ok_not_ok(None) is False


def test_a_legacy_answer_is_recognisable_for_audit():
    assert is_legacy_boolean_answer("true") is True
    assert is_legacy_boolean_answer("OK") is False


# ========================================================================== the migration contract ==

def test_the_migration_targets_answer_fields_only_and_states_its_count():
    body = MIGRATION.read_text()
    assert "WHERE field_type = 'boolean'" in body
    assert "SET field_type = 'select', options = 'OK, Not OK'" in body
    assert "v_expected  CONSTANT int := 155" in body
    # Configuration booleans are columns, not answers, and must not appear as targets.
    for column in ("is_active =", "required =", "is_deleted ="):
        assert f"SET {column}" not in body
    assert "UPDATE checksheet_value" not in body, "stored answers are never rewritten"
    assert "DELETE" not in body


def test_the_migration_refuses_a_second_application():
    body = MIGRATION.read_text()
    assert "migration 069 has already been applied" in body
    assert "the database is not the one that was audited" in body


def test_the_migration_asserts_nothing_else_moved():
    body = MIGRATION.read_text()
    assert "a converted field changed in some other column" in body
    assert "stored answers changed" in body
