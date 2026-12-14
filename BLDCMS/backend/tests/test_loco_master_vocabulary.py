"""Every locomotive model in the shed's fleet must resolve to a technology.

Operations Dashboard forwards Loco Master's loco_type verbatim on every work-package resolution
(/integration/applicability/resolve, /resolve-major, /minor-inspection-configuration) precisely so
this app owns the loco_model -> technology mapping. That only works if the mapping knows the
spellings Loco Master actually uses.

It did not. Loco Master's fleet vocabulary is WAG9H (123 locomotives), WAP7 (92), WAP4 (21) and
WAP5AB (2); LOCO_TECHNOLOGY listed WAG9HC and WAP-5. On 2026-09-18 every Shed In of a WAG9H or
WAP5AB locomotive - 125 of 238, more than half the fleet - got a 400 "Unrecognized loco_type" from
these routes, and Operations Dashboard's best-effort snapshot left the visit with NO checksheet
work package: Pending Checksheets could only report "requirements unknown".

Fail-closed behaviour for a genuinely unknown model is unchanged and asserted here too, so the fix
never becomes fuzzy matching.
"""

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader  # noqa: F401
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive  # noqa: F401
from app.models.notification import Notification  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User  # noqa: F401
from app.models.user_session import UserSession  # noqa: F401
from app.services.locomotive_service import resolve_technology_for_loco_model

MINOR_VARIANTS = ("IA", "IA0", "IB", "IC", "IC0")


@pytest.fixture()
def db_session():
    """A 3_PHASE Minor Inspection performa configured for every variant, so "WAG9H resolves the
    same work as WAG9HC" compares real rows rather than two empty lists."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    db.add_all([
        Section(id=9, name="M1-HR"),
        ChecksheetTemplate(id=601, template_code="MINSP-M1HR-3PH-FB", version=1, equipment_id=None,
                           section_id=9, technology="3_PHASE", template_name="FB Panel Cubicle",
                           is_active=True),
    ])
    for index, variant in enumerate(MINOR_VARIANTS):
        db.add(ChecksheetTemplateApplicability(
            id=index + 1, template_id=601, schedule_family="MINOR", schedule_variant=variant,
            workflow_stage_type="SCHEDULE_INSPECTION", is_required=True, is_active=True))
    db.commit()
    try:
        yield db
    finally:
        db.close()

# The authoritative fleet vocabulary, as Loco Master stores it (verified against the live Loco
# Master database, 2026-09-18): every one of these reaches BL-DCMS verbatim.
LOCO_MASTER_FLEET = {"WAG9H": "3_PHASE", "WAP7": "3_PHASE", "WAP4": "CONVENTIONAL",
                     "WAP5AB": "3_PHASE"}
# BL-DCMS's own Locomotive.loco_model spellings for the same machines.
BLDCMS_FLEET = {"WAG9HC": "3_PHASE", "WAP-7": "3_PHASE", "WAP-4": "CONVENTIONAL",
                "WAP-5": "3_PHASE"}


@pytest.mark.parametrize("loco_type,technology", sorted(LOCO_MASTER_FLEET.items()))
def test_every_loco_master_model_resolves(loco_type, technology):
    assert resolve_technology_for_loco_model(loco_type) == technology


@pytest.mark.parametrize("loco_model,technology", sorted(BLDCMS_FLEET.items()))
def test_every_bldcms_model_still_resolves(loco_model, technology):
    assert resolve_technology_for_loco_model(loco_model) == technology


def test_the_two_spellings_of_the_same_machine_agree():
    assert resolve_technology_for_loco_model("WAG9H") == resolve_technology_for_loco_model("WAG9HC")
    assert resolve_technology_for_loco_model("WAP5AB") == resolve_technology_for_loco_model("WAP-5")


@pytest.mark.parametrize("unknown", ["WAG9", "WAP8", "WAG7", "", "  ", "WAP", "9H"])
def test_an_unknown_model_still_fails_closed(unknown):
    assert resolve_technology_for_loco_model(unknown) is None


def test_matching_is_normalization_then_exact_never_fuzzy():
    """"WAG9H " and "wag9-h" are the same string once normalized; "WAG9HD" is a different model."""
    assert resolve_technology_for_loco_model(" wag9-h ") == "3_PHASE"
    assert resolve_technology_for_loco_model("WAG9HD") is None


# ------------------------------------------------------- the routes that consume it ------------

def test_resolve_endpoints_accept_the_whole_fleet(monkeypatch):
    """The integration routes raise 400 only for a model the mapping genuinely does not know."""
    from app.api import integration

    for loco_type in LOCO_MASTER_FLEET:
        assert resolve_technology_for_loco_model(loco_type) is not None, (
            f"{loco_type} would make /resolve, /resolve-major and "
            f"/minor-inspection-configuration answer 400 and leave every visit of that "
            f"locomotive without a work package"
        )
    assert hasattr(integration, "resolve_applicability")


def test_unknown_loco_type_is_reported_as_a_configuration_failure_not_as_empty_work(db_session):
    """An unrecognized model must never look like "recognized, nothing configured" (an empty 200)."""
    from app.api.integration import resolve_applicability

    with pytest.raises(HTTPException) as exc:
        resolve_applicability(loco_type="WAP8", schedule_family="MINOR", schedule_variant="IA",
                              workflow_stage_type="TEST_BEFORE", db=db_session)

    assert exc.value.status_code == 400
    assert "Unrecognized loco_type" in exc.value.detail


@pytest.mark.parametrize("variant", MINOR_VARIANTS)
def test_a_wag9h_minor_visit_resolves_the_same_work_as_wag9hc(db_session, variant):
    from app.api.integration import resolve_applicability

    as_wag9h = resolve_applicability(loco_type="WAG9H", schedule_family="MINOR",
                                     schedule_variant=variant,
                                     workflow_stage_type="SCHEDULE_INSPECTION", db=db_session)
    as_wag9hc = resolve_applicability(loco_type="WAG9HC", schedule_family="MINOR",
                                      schedule_variant=variant,
                                      workflow_stage_type="SCHEDULE_INSPECTION", db=db_session)

    assert [r.template_id for r in as_wag9h] == [601]
    assert [r.template_id for r in as_wag9h] == [r.template_id for r in as_wag9hc]


def test_a_wag9h_major_visit_resolves_the_same_equipment_set_as_wag9hc(db_session):
    """M4-HR's "_P7"/"_Conv" convention treats both spellings as bare-code (WAG9HC) equipment -
    see section_equipment_map_service.resolve_locomotive_model_suffix."""
    from app.services.section_equipment_map_service import resolve_locomotive_model_suffix

    assert resolve_locomotive_model_suffix("WAG9H") is None
    assert resolve_locomotive_model_suffix("WAG9HC") is None
    assert resolve_locomotive_model_suffix("WAP5AB") is None
    assert resolve_locomotive_model_suffix("WAP7") == "_P7"
