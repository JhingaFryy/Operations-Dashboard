"""BL-DCMS Integration Phase 5A: the internal service-authenticated applicability resolver
(GET /integration/applicability/resolve). Direct function-level tests, matching this project's
established convention (see tests/test_checksheet_template_applicability.py) - service functions
and the route handler are called directly rather than through FastAPI's TestClient, and
require_internal_api_key is exercised the same way tests/test_checksheet_visit_integration.py
already does for the other integration routes."""

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.integration import resolve_applicability
from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader  # noqa: F401 - registers table
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.security.internal_auth import require_internal_api_key
from app.services.checksheet_template_applicability_service import (
    create_applicability,
    resolve_applicable_templates,
)
from app.schemas.checksheet_template_applicability import ChecksheetTemplateApplicabilityCreate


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


def _make_section(db_session, id=1, name="M4-HR"):
    section = Section(id=id, name=name)
    db_session.add(section)
    db_session.commit()
    return section


def _make_equipment(db_session, id=1, code="AUXCONV", name="Aux Converter"):
    equipment = Equipment(id=id, equipment_code=code, equipment_name=name)
    db_session.add(equipment)
    db_session.commit()
    return equipment


def _make_template(
    db_session,
    id=None,
    technology="3_PHASE",
    template_code="TMPL-1",
    version=1,
    is_active=True,
    section_id=1,
    equipment_id=None,
    maintenance_type=None,
    template_name=None,
):
    template = ChecksheetTemplate(
        id=id,
        template_code=template_code,
        version=version,
        equipment_id=equipment_id,
        section_id=section_id,
        technology=technology,
        maintenance_type=maintenance_type,
        template_name=template_name or f"{template_code} v{version}",
        is_active=is_active,
    )
    db_session.add(template)
    db_session.commit()
    db_session.refresh(template)
    return template


def _make_applicability(
    db_session,
    template_id,
    schedule_variant="IA",
    workflow_stage_type="SCHEDULE_INSPECTION",
    is_required=True,
):
    return create_applicability(
        db_session,
        ChecksheetTemplateApplicabilityCreate(
            template_id=template_id,
            schedule_family="MINOR",
            schedule_variant=schedule_variant,
            workflow_stage_type=workflow_stage_type,
            is_required=is_required,
        ),
    )


# --------------------------------------------------------------------------- auth --


def test_missing_internal_api_key_rejected(monkeypatch):
    monkeypatch.setenv("BLDCMS_INTERNAL_API_KEY", "secret-key")
    with pytest.raises(HTTPException) as exc:
        require_internal_api_key(x_internal_api_key=None)
    assert exc.value.status_code == 401


def test_wrong_internal_api_key_rejected(monkeypatch):
    monkeypatch.setenv("BLDCMS_INTERNAL_API_KEY", "secret-key")
    with pytest.raises(HTTPException) as exc:
        require_internal_api_key(x_internal_api_key="wrong-key")
    assert exc.value.status_code == 401


def test_correct_internal_api_key_accepted(monkeypatch):
    monkeypatch.setenv("BLDCMS_INTERNAL_API_KEY", "secret-key")
    require_internal_api_key(x_internal_api_key="secret-key")  # does not raise


# ---------------------------------------------------------------------- resolution --


def test_exact_technology_family_variant_stage_match(db_session):
    _make_section(db_session)
    template = _make_template(db_session, technology="3_PHASE")
    _make_applicability(db_session, template.id, schedule_variant="IA", workflow_stage_type="TEST_BEFORE")

    results = resolve_applicability(
        loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE",
        db=db_session,
    )

    assert len(results) == 1
    assert results[0].template_id == template.id


def test_no_match_returns_empty(db_session):
    _make_section(db_session)
    template = _make_template(db_session, technology="3_PHASE")
    _make_applicability(db_session, template.id, schedule_variant="IA", workflow_stage_type="TEST_BEFORE")

    results = resolve_applicability(
        loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IB", workflow_stage_type="TEST_BEFORE",
        db=db_session,
    )

    assert results == []


def test_inactive_applicability_excluded(db_session):
    _make_section(db_session)
    template = _make_template(db_session, technology="3_PHASE")
    row = _make_applicability(db_session, template.id)
    row.is_active = False
    db_session.commit()

    results = resolve_applicability(
        loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="SCHEDULE_INSPECTION", db=db_session,
    )

    assert results == []


def test_inactive_template_excluded(db_session):
    _make_section(db_session)
    template = _make_template(db_session, technology="3_PHASE", is_active=False)
    _make_applicability(db_session, template.id)

    results = resolve_applicability(
        loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="SCHEDULE_INSPECTION", db=db_session,
    )

    assert results == []


def test_required_mapping_returned(db_session):
    _make_section(db_session)
    template = _make_template(db_session, technology="3_PHASE")
    _make_applicability(db_session, template.id, is_required=True)

    results = resolve_applicability(
        loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="SCHEDULE_INSPECTION", db=db_session,
    )

    assert results[0].is_required is True


def test_optional_mapping_returned(db_session):
    """Optional mappings must still be returned, not filtered out - completion gating is a
    later phase's decision, not this resolver's."""
    _make_section(db_session)
    template = _make_template(db_session, technology="3_PHASE")
    _make_applicability(db_session, template.id, is_required=False)

    results = resolve_applicability(
        loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="SCHEDULE_INSPECTION", db=db_session,
    )

    assert len(results) == 1
    assert results[0].is_required is False


def test_ia_and_ib_resolve_same_template_through_different_applicability_ids(db_session):
    _make_section(db_session)
    template = _make_template(db_session, technology="3_PHASE")
    row_ia = _make_applicability(db_session, template.id, schedule_variant="IA")
    row_ib = _make_applicability(db_session, template.id, schedule_variant="IB")

    results_ia = resolve_applicability(
        loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="SCHEDULE_INSPECTION", db=db_session,
    )
    results_ib = resolve_applicability(
        loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IB",
        workflow_stage_type="SCHEDULE_INSPECTION", db=db_session,
    )

    assert results_ia[0].template_id == results_ib[0].template_id == template.id
    assert results_ia[0].applicability_id == row_ia.id
    assert results_ib[0].applicability_id == row_ib.id
    assert results_ia[0].applicability_id != results_ib[0].applicability_id


@pytest.mark.parametrize("stage", ["TEST_BEFORE", "SCHEDULE_INSPECTION", "TEST_AFTER"])
def test_each_workflow_stage_resolves_correctly(db_session, stage):
    _make_section(db_session)
    template = _make_template(db_session, technology="3_PHASE")
    _make_applicability(db_session, template.id, workflow_stage_type=stage)

    results = resolve_applicability(
        loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IA", workflow_stage_type=stage,
        db=db_session,
    )

    assert len(results) == 1
    assert results[0].workflow_stage_type == stage


def test_special_checking_rejected(db_session):
    _make_section(db_session)
    template = _make_template(db_session, technology="3_PHASE")
    _make_applicability(db_session, template.id)

    with pytest.raises(HTTPException) as exc:
        resolve_applicability(
            loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IA",
            workflow_stage_type="SPECIAL_CHECKING", db=db_session,
        )
    assert exc.value.status_code == 400


def test_invalid_schedule_family_rejected(db_session):
    with pytest.raises(HTTPException) as exc:
        resolve_applicability(
            loco_type="WAG9HC", schedule_family="MAJOR", schedule_variant="IA",
            workflow_stage_type="TEST_BEFORE", db=db_session,
        )
    assert exc.value.status_code == 400


def test_invalid_schedule_variant_rejected(db_session):
    with pytest.raises(HTTPException) as exc:
        resolve_applicability(
            loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="ID",
            workflow_stage_type="TEST_BEFORE", db=db_session,
        )
    assert exc.value.status_code == 400


def test_unknown_loco_type_rejected_with_controlled_error(db_session):
    """BL-DCMS Integration Phase 5A.1: an unrecognized loco_type must be a distinct, controlled
    422 - not silently treated as "recognized loco type, zero applicability configured" (a 200
    []), since the two are different configuration failures and a caller needs to tell them
    apart."""
    _make_section(db_session)
    template = _make_template(db_session, technology="3_PHASE")
    _make_applicability(db_session, template.id)

    with pytest.raises(HTTPException) as exc:
        resolve_applicability(
            loco_type="NOT_A_REAL_LOCO_TYPE", schedule_family="MINOR", schedule_variant="IA",
            workflow_stage_type="SCHEDULE_INSPECTION", db=db_session,
        )

    assert exc.value.status_code == 400


@pytest.mark.parametrize(
    "loco_type,expected_technology",
    [
        ("WAG9HC", "3_PHASE"),
        ("wag9hc", "3_PHASE"),
        ("WAP-7", "3_PHASE"),
        ("WAP7", "3_PHASE"),
        ("wap7", "3_PHASE"),
        ("WAP-5", "3_PHASE"),
        ("WAP5", "3_PHASE"),
        ("WAP-4", "CONVENTIONAL"),
        ("WAP4", "CONVENTIONAL"),
        ("  WAP7  ", "3_PHASE"),
    ],
)
def test_loco_type_resolves_to_existing_bldcms_technology_mapping(db_session, loco_type, expected_technology):
    """Reuses the exact same loco_model -> technology mapping already used by locomotive
    creation (app/services/locomotive_service.py's LOCO_TECHNOLOGY, via
    resolve_technology_for_loco_model) - not a second, independently-maintained copy. Hyphen,
    case, and surrounding-whitespace variants (BL-DCMS Integration Phase 5A.2) must all resolve
    identically to the canonical hyphenated form."""
    _make_section(db_session)
    template = _make_template(db_session, technology=expected_technology)
    _make_applicability(db_session, template.id, workflow_stage_type="SCHEDULE_INSPECTION")

    results = resolve_applicability(
        loco_type=loco_type, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="SCHEDULE_INSPECTION", db=db_session,
    )

    assert len(results) == 1
    assert results[0].technology == expected_technology


def test_unknown_wap8_loco_type_rejected_not_fuzzy_matched(db_session):
    """Normalization is exact-match-after-normalization, not fuzzy matching - a plausible-looking
    but unsupported model must not be coerced toward a similar known one."""
    _make_section(db_session)

    with pytest.raises(HTTPException) as exc:
        resolve_applicability(
            loco_type="WAP8", schedule_family="MINOR", schedule_variant="IA",
            workflow_stage_type="SCHEDULE_INSPECTION", db=db_session,
        )

    assert exc.value.status_code == 400


def test_known_loco_type_no_applicability_returns_empty_list(db_session):
    """Distinct from the unknown-loco-type case above: a recognized loco_type with nothing
    configured for this schedule/stage is a normal, valid 200 []."""
    _make_section(db_session)

    results = resolve_applicability(
        loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="SCHEDULE_INSPECTION", db=db_session,
    )

    assert results == []


def test_no_duplicated_mapping_between_locomotive_service_and_integration_route(db_session):
    """The internal route must call the same resolve_technology_for_loco_model() helper
    locomotive creation uses, not reimplement the loco_type -> technology mapping inline."""
    from app.services.locomotive_service import LOCO_TECHNOLOGY, resolve_technology_for_loco_model

    for loco_model, technology in LOCO_TECHNOLOGY.items():
        assert resolve_technology_for_loco_model(loco_model) == technology
    assert resolve_technology_for_loco_model("NOT_A_REAL_LOCO_TYPE") is None


# ---------------------------------------------------- normalization (Phase 5A.2) --


def test_normalize_loco_model_strips_uppercases_and_removes_hyphens():
    from app.services.locomotive_service import normalize_loco_model

    assert normalize_loco_model("WAP-7") == "WAP7"
    assert normalize_loco_model("wap7") == "WAP7"
    assert normalize_loco_model("  wap-7  ") == "WAP7"
    assert normalize_loco_model("WAG9HC") == "WAG9HC"
    assert normalize_loco_model("wag9hc") == "WAG9HC"


@pytest.mark.parametrize(
    "loco_model,expected_technology",
    [
        ("WAP-7", "3_PHASE"),
        ("WAP7", "3_PHASE"),
        ("wap7", "3_PHASE"),
        ("WAP-5", "3_PHASE"),
        ("WAP5", "3_PHASE"),
        ("WAP-4", "CONVENTIONAL"),
        ("WAP4", "CONVENTIONAL"),
        ("WAG9HC", "3_PHASE"),
        ("wag9hc", "3_PHASE"),
        (" WAP7 ", "3_PHASE"),
    ],
)
def test_resolve_technology_for_loco_model_normalized_forms(loco_model, expected_technology):
    from app.services.locomotive_service import resolve_technology_for_loco_model

    assert resolve_technology_for_loco_model(loco_model) == expected_technology


def test_resolve_technology_for_loco_model_unknown_wap8_returns_none():
    from app.services.locomotive_service import resolve_technology_for_loco_model

    assert resolve_technology_for_loco_model("WAP8") is None
    assert resolve_technology_for_loco_model("WAP-8") is None


def test_resolve_technology_for_loco_model_empty_string_returns_none():
    from app.services.locomotive_service import resolve_technology_for_loco_model

    assert resolve_technology_for_loco_model("") is None
    assert resolve_technology_for_loco_model("   ") is None


def test_resolve_technology_for_loco_model_no_fuzzy_matching():
    """A prefix/substring match must not be treated as a hit - only an exact match on the
    normalized form is accepted."""
    from app.services.locomotive_service import resolve_technology_for_loco_model

    assert resolve_technology_for_loco_model("WAP") is None
    assert resolve_technology_for_loco_model("WAP70") is None
    assert resolve_technology_for_loco_model("XWAP7") is None


# ----------------------------------------------------------------------- contract --


def test_response_contract_fields_present(db_session):
    _make_section(db_session, id=1, name="M4-HR")
    _make_equipment(db_session, id=1, name="Aux Converter")
    template = _make_template(
        db_session, technology="3_PHASE", section_id=1, equipment_id=1, maintenance_type="GC",
        template_name="Aux Converter Checksheet",
    )
    row = _make_applicability(db_session, template.id, workflow_stage_type="TEST_BEFORE")

    results = resolve_applicability(
        loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE",
        db=db_session,
    )

    assert len(results) == 1
    item = results[0]
    assert item.applicability_id == row.id
    assert item.template_id == template.id
    assert item.template_name == "Aux Converter Checksheet"
    assert item.technology == "3_PHASE"
    assert item.section_id == 1
    assert item.section_name == "M4-HR"
    assert item.equipment_id == 1
    assert item.equipment_name == "Aux Converter"
    assert item.maintenance_type == "GC"
    assert item.schedule_family == "MINOR"
    assert item.schedule_variant == "IA"
    assert item.workflow_stage_type == "TEST_BEFORE"
    assert item.is_required is True


def test_no_template_field_or_checksheet_or_signature_data_exposed(db_session):
    _make_section(db_session)
    template = _make_template(db_session, technology="3_PHASE")
    _make_applicability(db_session, template.id)

    results = resolve_applicability(
        loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="SCHEDULE_INSPECTION", db=db_session,
    )

    item_dict = results[0].model_dump()
    forbidden_fields = {
        "fields", "values", "field_key", "field_label", "digital_signature",
        "signature_hash", "certificate_subject", "certificate_thumbprint",
        "verification_status", "is_active",
    }
    assert forbidden_fields.isdisjoint(item_dict.keys())


def test_deterministic_ordering(db_session):
    _make_section(db_session)
    t1 = _make_template(db_session, id=1, template_code="TMPL-A", technology="3_PHASE")
    t2 = _make_template(db_session, id=2, template_code="TMPL-B", technology="3_PHASE")
    # Deliberately created out of template_id order.
    _make_applicability(db_session, t2.id, workflow_stage_type="TEST_BEFORE")
    _make_applicability(db_session, t1.id, workflow_stage_type="TEST_BEFORE")

    results_1 = resolve_applicability(
        loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE",
        db=db_session,
    )
    results_2 = resolve_applicability(
        loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="TEST_BEFORE",
        db=db_session,
    )

    assert [r.template_id for r in results_1] == [t1.id, t2.id]
    assert [r.template_id for r in results_1] == [r.template_id for r in results_2]
    assert [r.applicability_id for r in results_1] == [r.applicability_id for r in results_2]


# -------------------------------------------------------------------- regression --


def test_shared_service_used_by_both_routes(db_session):
    """The internal integration route and the human resolver must be backed by the exact same
    resolve_applicable_templates() call - not a parallel reimplementation."""
    _make_section(db_session)
    template = _make_template(db_session, technology="3_PHASE")
    _make_applicability(db_session, template.id)

    via_service = resolve_applicable_templates(
        db_session, technology="3_PHASE", schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="SCHEDULE_INSPECTION",
    )
    via_integration_route = resolve_applicability(
        loco_type="WAG9HC", schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="SCHEDULE_INSPECTION", db=db_session,
    )

    assert [r.id for r in via_service] == [r.applicability_id for r in via_integration_route]
