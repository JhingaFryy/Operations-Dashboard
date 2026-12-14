"""The Minor Inspection tab, exercised against the PRODUCTION SHAPE of visits 58 and 60.

WHY THIS FILE EXISTS. The production SQL audit proved the database state for loco 39065 (visit 58,
IA0) and loco 43570 (visit 60, IC) is valid: both IN_SHED, MINOR, frozen, SECTION_SIGNOFF, with
M2-HR (section 8) requirements that resolve and that have matching SUBMITTED / UNDER_REVIEW
checksheets. So the state is not the fault, and reasoning from the schema cannot settle where the
work disappears. These tests run the REAL build_review over fixtures built to that exact shape -
many sections, M2-HR at section id 8, more requirements than checksheets, a mixture of statuses -
and assert the serialized response actually carries section 8.

The only thing stubbed is the Operations Dashboard HTTP boundary (the active-visit list and the
frozen package), because that is the boundary, not the logic under test.
"""

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.minor_inspection import (  # noqa: F401
    MinorInspectionCheckpoint,
    MinorInspectionCheckpointSchedule,
    MinorInspectionEquipment,
    MinorInspectionStageConfiguration,
)
from app.models.minor_inspection_signoff import (  # noqa: F401
    MinorInspectionSectionSignoff,
    MinorInspectionSectionSignoffChecksheet,
    ShedVisitChecksheetSignoffMode,
)
from app.models.notification import Notification  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.services import minor_inspection_review_service as review_service
from app.services import minor_inspection_signoff_service as signoff_service
from app.services import operations_dashboard_client as client_module

@pytest.fixture()
def db():
    # StaticPool + check_same_thread=False because the endpoint tests below drive the app through
    # FastAPI's TestClient, which runs it on another thread; the default in-memory SQLite setup
    # refuses a connection created on a different thread.
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


VISIT_58 = 58
VISIT_60 = 60

# The nine Minor sections in the order production created them, so M2-HR genuinely lands on id 8 -
# the integer the Supervisor's user row carries and the one _visible_section_ids compares against.
SECTION_NAMES = [
    "M1-HR", "M3-5", "M4-HR", "M6-HR", "M7-HR", "M8-HR", "M9-HR", "M2-HR", "M10-HR",
]


@pytest.fixture()
def prod(db):
    sections = {}
    for name in SECTION_NAMES:
        row = Section(name=name)
        db.add(row)
        db.commit()
        sections[name] = row

    m2 = sections["M2-HR"]
    assert m2.id == 8, f"fixture must place M2-HR at section id 8, got {m2.id}"

    locos = {}
    for number, variant in (("39065", "IA0"), ("43570", "IC")):
        loco = Locomotive(
            loco_number=number, loco_model="WAG-9", technology="3_PHASE", is_active=True
        )
        db.add(loco)
        db.commit()
        locos[number] = loco

    m2_supervisor = User(
        employee_id="SUP2", name="M2 Supervisor", mobile="9000000002", email="s2@x.com",
        password_hash="x", role="Supervisor", is_active=True, section_id=m2.id,
    )
    other_supervisor = User(
        employee_id="SUP1", name="M1 Supervisor", mobile="9000000001", email="s1@x.com",
        password_hash="x", role="Supervisor", is_active=True, section_id=sections["M1-HR"].id,
    )
    admin = User(
        employee_id="ADM1", name="Admin", mobile="9000000099", email="a@x.com",
        password_hash="x", role="Admin", is_active=True, section_id=None,
    )
    technician = User(
        employee_id="TEC2", name="Tech", mobile="9000000011", email="t@x.com",
        password_hash="x", role="Technician", is_active=True, section_id=m2.id,
    )
    db.add_all([m2_supervisor, other_supervisor, admin, technician])
    db.commit()

    # Equipment across SEVERAL sections, as a real visit owes - M2-HR is one of nine, not the
    # only one, so the section filter has something to get wrong.
    equipment, templates = {}, {}
    plan = [("M2-HR", f"M2E{i}", i) for i in range(1, 7)]
    plan += [("M1-HR", "M1E1", 1), ("M6-HR", "M6E1", 1), ("M4-HR", "M4E1", 1)]
    for section_name, code, order in plan:
        section = sections[section_name]
        eq = MinorInspectionEquipment(
            section_id=section.id, technology="3_PHASE", source_code=code,
            source_code_is_printed=False, name=f"{section_name} {code}",
            display_order=order, is_active=True,
        )
        db.add(eq)
        db.commit()
        template = ChecksheetTemplate(
            template_code=f"MINSP-{code}", version=1, section_id=section.id, equipment_id=None,
            technology="3_PHASE", template_name=f"{section_name} {code}", is_active=True,
            minor_inspection_equipment_id=eq.id, minor_inspection_performa_variant="STANDARD",
        )
        db.add(template)
        db.commit()
        db.add(TemplateField(
            template_id=template.id, field_key=f"{code}_check", field_label=f"Check {code}",
            field_type="select", required=True, display_order=1,
            standard_value="As per standard", options='["OK", "Not OK"]',
        ))
        db.commit()
        equipment[code] = eq
        templates[code] = template

    return {
        "db": db, "sections": sections, "m2": m2, "locos": locos,
        "equipment": equipment, "templates": templates,
        "m2_supervisor": m2_supervisor, "other_supervisor": other_supervisor,
        "admin": admin, "technician": technician,
    }


def _stub_active(monkeypatch, *, visits=((VISIT_58, "39065", "IA0"), (VISIT_60, "43570", "IC")),
                 status="IN_SHED", family="MINOR"):
    """Exactly the shape Operations Dashboard's /api/internal/shed-visits/active returns."""
    monkeypatch.setattr(
        client_module, "fetch_active_shed_visits",
        lambda schedule_family=None: [
            {
                "shed_visit_id": visit_id, "loco_number": loco, "schedule_family": family,
                "schedule_variant": variant, "status": status,
                "arrival_at": "2026-10-01T07:30:00+05:30",
                "test_before_status": "COMPLETED", "inspection_completed": False,
            }
            for visit_id, loco, variant in visits
        ],
    )


def _stub_frozen(monkeypatch, prod, *, frozen=True, codes=None):
    """A frozen package holding MORE requirements than there are checksheets, as production's 103
    requirements vs 85 checksheets do."""
    codes = codes or list(prod["equipment"].keys())
    payload = {
        "frozen": frozen,
        "minor_inspection_configuration_complete": True,
        "requirements": [
            {
                "requirement_id": index + 1,
                "workflow_stage_type": "SCHEDULE_INSPECTION",
                "template_id": prod["templates"][code].id,
                "applicability_id": None,
                "is_required": True,
                "is_active": True,
                "under_amc": False,
                "minor_inspection_equipment_id": prod["equipment"][code].id,
            }
            for index, code in enumerate(codes)
        ] if frozen else [],
    }
    monkeypatch.setattr(
        client_module, "fetch_frozen_work_package", lambda shed_visit_id: payload,
    )


def _checksheet(prod, code, visit_id, loco_number, variant, status):
    db = prod["db"]
    template = prod["templates"][code]
    header = ChecksheetHeader(
        locomotive_id=prod["locos"][loco_number].id, section_id=template.section_id,
        template_id=template.id, technician_mobile="9000000011", work_type=variant,
        status=status, shed_visit_id=visit_id, schedule_family="MINOR",
        schedule_variant=variant, workflow_stage_type="SCHEDULE_INSPECTION",
        minor_inspection_equipment_id=prod["equipment"][code].id,
        submitted_at=datetime.now(timezone.utc),
    )
    db.add(header)
    db.commit()
    field = db.query(TemplateField).filter(TemplateField.template_id == template.id).first()
    db.add(ChecksheetValue(checksheet_id=header.id, field_id=field.id, field_value="OK"))
    db.commit()
    return header


def _adopt(db, visit_id):
    mode = signoff_service.assign_signoff_mode(db, visit_id)
    db.commit()
    assert mode == "SECTION_SIGNOFF", mode


def _build(prod, visit_id, loco_number, variant, monkeypatch, statuses=("SUBMITTED",)):
    """The production shape for one visit: adopted SECTION_SIGNOFF, frozen, and M2-HR holding
    checksheets in the given statuses while some requirements have none at all."""
    db = prod["db"]
    _adopt(db, visit_id)
    _stub_frozen(monkeypatch, prod)
    for index, status in enumerate(statuses):
        _checksheet(prod, f"M2E{index + 1}", visit_id, loco_number, variant, status)
    # Another section's work on the same visit, so cross-section leakage would be visible.
    _checksheet(prod, "M1E1", visit_id, loco_number, variant, "SUBMITTED")


def _m2_section(review, visit_id):
    visit = next((v for v in review.visits if v.shed_visit_id == visit_id), None)
    assert visit is not None, f"visit {visit_id} is missing from the review entirely"
    section = next((s for s in visit.sections if s.section_id == 8), None)
    assert section is not None, (
        f"visit {visit_id} returned sections {[s.section_id for s in visit.sections]} - "
        "section 8 (M2-HR) was dropped"
    )
    return visit, section


# =============================================================================================
# The two reported visits.
# =============================================================================================


def test_visit_58_loco_39065_IA0_is_visible_to_the_M2HR_supervisor(prod, monkeypatch):
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch, statuses=("SUBMITTED", "SUBMITTED"))

    review = review_service.build_review(prod["db"], prod["m2_supervisor"])
    visit, section = _m2_section(review, VISIT_58)
    assert visit.loco_number == "39065"
    assert visit.schedule_variant == "IA0"
    assert visit.section_signoff_workflow is True
    assert section.section_name == "M2-HR"
    assert section.submitted_count == 2


def test_visit_60_loco_43570_IC_is_visible_to_the_M2HR_supervisor(prod, monkeypatch):
    _stub_active(monkeypatch)
    _build(prod, VISIT_60, "43570", "IC", monkeypatch, statuses=("SUBMITTED",))

    review = review_service.build_review(prod["db"], prod["m2_supervisor"])
    visit, section = _m2_section(review, VISIT_60)
    assert visit.loco_number == "43570"
    assert visit.schedule_variant == "IC"
    assert section.section_name == "M2-HR"
    assert section.submitted_count == 1


def test_both_visits_appear_together(prod, monkeypatch):
    _stub_active(monkeypatch)
    _adopt(prod["db"], VISIT_58)
    _adopt(prod["db"], VISIT_60)
    _stub_frozen(monkeypatch, prod)
    _checksheet(prod, "M2E1", VISIT_58, "39065", "IA0", "SUBMITTED")
    _checksheet(prod, "M2E2", VISIT_60, "43570", "IC", "SUBMITTED")

    review = review_service.build_review(prod["db"], prod["m2_supervisor"])
    assert {v.shed_visit_id for v in review.visits} == {VISIT_58, VISIT_60}
    for visit_id in (VISIT_58, VISIT_60):
        _m2_section(review, visit_id)


# =============================================================================================
# The statuses a section must display.
# =============================================================================================


def test_submitted_checksheets_appear(prod, monkeypatch):
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch, statuses=("SUBMITTED",))

    _, section = _m2_section(
        review_service.build_review(prod["db"], prod["m2_supervisor"]), VISIT_58
    )
    assert any(c.status == "SUBMITTED" and c.checksheet_id for c in section.checksheets)


def test_under_review_checksheets_appear(prod, monkeypatch):
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch, statuses=("UNDER_REVIEW",))

    _, section = _m2_section(
        review_service.build_review(prod["db"], prod["m2_supervisor"]), VISIT_58
    )
    assert any(c.status == "UNDER_REVIEW" for c in section.checksheets)
    assert section.submitted_count == 1


def test_a_section_is_shown_even_though_requirements_outnumber_checksheets(prod, monkeypatch):
    """Production's 103 requirements vs 85 checksheets. The section is NOT ready, and must still
    be displayed - that is the state a Supervisor works in for most of a visit."""
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch, statuses=("SUBMITTED",))

    _, section = _m2_section(
        review_service.build_review(prod["db"], prod["m2_supervisor"]), VISIT_58
    )
    assert section.total_required > section.submitted_count
    assert section.readiness == signoff_service.MISSING_CHECKSHEETS
    assert section.can_sign is False
    assert section.checksheets, "a not-ready section rendered with no checksheet list"


def test_no_section_signoff_row_is_required(prod, monkeypatch):
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch, statuses=("SUBMITTED",))
    assert prod["db"].query(MinorInspectionSectionSignoff).count() == 0

    _, section = _m2_section(
        review_service.build_review(prod["db"], prod["m2_supervisor"]), VISIT_58
    )
    assert section.signoff_id is None
    assert section.signoff_status is None
    assert section.signed_document_available is False


# =============================================================================================
# The section filter - the predicate under suspicion.
# =============================================================================================


def test_the_section_filter_compares_integer_ids_and_keeps_section_8(prod, monkeypatch):
    """_visible_section_ids compares `section_id == current_user.section_id`, integer to integer.
    Nine sections owe work on this visit; the M2-HR Supervisor gets exactly one."""
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch, statuses=("SUBMITTED",))

    review = review_service.build_review(prod["db"], prod["m2_supervisor"])
    visit = next(v for v in review.visits if v.shed_visit_id == VISIT_58)
    assert [s.section_id for s in visit.sections] == [8]
    assert prod["m2_supervisor"].section_id == 8


def test_another_sections_supervisor_does_not_see_section_8(prod, monkeypatch):
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch, statuses=("SUBMITTED",))

    review = review_service.build_review(prod["db"], prod["other_supervisor"])
    visit = next(v for v in review.visits if v.shed_visit_id == VISIT_58)
    assert 8 not in [s.section_id for s in visit.sections]


def test_an_admin_sees_every_section_that_owes_work(prod, monkeypatch):
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch, statuses=("SUBMITTED",))

    review = review_service.build_review(prod["db"], prod["admin"])
    visit = next(v for v in review.visits if v.shed_visit_id == VISIT_58)
    assert 8 in [s.section_id for s in visit.sections]
    assert len(visit.sections) > 1


def test_a_supervisor_with_no_section_sees_nothing_rather_than_everything(prod, monkeypatch):
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch, statuses=("SUBMITTED",))
    prod["m2_supervisor"].section_id = None
    prod["db"].commit()

    review = review_service.build_review(prod["db"], prod["m2_supervisor"])
    for visit in review.visits:
        assert visit.sections == []


# =============================================================================================
# Visit eligibility stays NARROW. The page is current, in-shed Minor work only.
# =============================================================================================


def test_a_departed_visit_is_excluded(prod, monkeypatch):
    """Not in Operations Dashboard's active list means not on this page - history belongs to All
    Checksheets. Pinned so the recovery logic cannot drift back into widening eligibility."""
    _stub_active(monkeypatch, visits=())
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch, statuses=("SUBMITTED",))

    review = review_service.build_review(prod["db"], prod["m2_supervisor"])
    assert review.visits == []


def test_a_non_minor_visit_is_excluded(prod, monkeypatch):
    _stub_active(monkeypatch, family="MAJOR")
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch, statuses=("SUBMITTED",))

    review = review_service.build_review(prod["db"], prod["m2_supervisor"])
    assert review.visits == []


def test_an_unfrozen_visit_keeps_its_existing_contract(prod, monkeypatch):
    """UNCHANGED BEHAVIOUR, deliberately. An unfrozen visit contributes no sections - the
    reconciliation step only adds to a section list that the frozen package already produced, so
    it cannot make an unfrozen visit reviewable."""
    _stub_active(monkeypatch)
    _adopt(prod["db"], VISIT_58)
    _stub_frozen(monkeypatch, prod)
    _checksheet(prod, "M2E1", VISIT_58, "39065", "IA0", "SUBMITTED")

    _stub_frozen(monkeypatch, prod, frozen=False)
    review = review_service.build_review(prod["db"], prod["m2_supervisor"])
    visit = next(v for v in review.visits if v.shed_visit_id == VISIT_58)
    assert visit.sections == []
    assert visit.sections_total == 0


def test_dashboard_unreachable_is_reported_not_rendered_as_no_work(prod, monkeypatch):
    def _boom(schedule_family=None):
        raise client_module.OperationsDashboardIntegrationError("down")

    monkeypatch.setattr(client_module, "fetch_active_shed_visits", _boom)
    review = review_service.build_review(prod["db"], prod["m2_supervisor"])
    assert review.visits == []
    assert review.unavailable_reason is not None


# =============================================================================================
# Reconciliation: a checksheet that exists on an active frozen visit is never invisible here.
# =============================================================================================


def test_a_checksheet_matching_no_current_requirement_is_still_shown(prod, monkeypatch):
    """An equipment split (migration 079) leaves a real checksheet that no current requirement
    names. The page walks requirements, so such a row used to be visible in All Checksheets and
    nowhere here. Its section is now included - still not signable, just not hidden."""
    _stub_active(monkeypatch)
    _adopt(prod["db"], VISIT_58)
    # The frozen package names only M1-HR's requirement; M2-HR's checksheet matches nothing.
    _stub_frozen(monkeypatch, prod, codes=["M1E1"])
    header = _checksheet(prod, "M2E1", VISIT_58, "39065", "IA0", "SUBMITTED")

    review = review_service.build_review(prod["db"], prod["m2_supervisor"])
    visit = next(v for v in review.visits if v.shed_visit_id == VISIT_58)
    assert 8 in [s.section_id for s in visit.sections], (
        "a checksheet that exists on an active frozen visit was invisible"
    )
    assert header.section_id == 8


# =============================================================================================
# THE ACTUAL HTTP ROUTE, not the service function.
#
# WHY THIS LAYER MATTERS. The production probe calls build_review() in process and gets visits 58
# and 60 with section 8. The live page still shows nothing. The route does TWO things the probe
# does not: it resolves current_user through the real dependency chain, and it passes the result
# through response_model=MinorReviewResponse - so a field Pydantic rejects becomes a 500 while the
# service itself is perfectly correct. These tests exercise the real route end to end and assert
# on the real JSON body. build_review is NOT stubbed.
# =============================================================================================


@pytest.fixture()
def route_client(prod):
    from fastapi.testclient import TestClient

    from app.database.database import get_db
    from app.security.dependencies import get_current_user
    from main import app

    app.dependency_overrides[get_db] = lambda: prod["db"]
    app.dependency_overrides[get_current_user] = lambda: prod["m2_supervisor"]
    # raise_server_exceptions=False so a response-model failure arrives as a 500 to assert on,
    # exactly as the browser would receive it, instead of blowing up the test runner.
    client = TestClient(app, raise_server_exceptions=False)
    try:
        yield client
    finally:
        app.dependency_overrides.clear()


def _review_json(client):
    response = client.get("/minor-inspection/review")
    assert response.status_code == 200, (
        f"the ROUTE failed with {response.status_code}: {response.text[:600]}\n"
        "The service function is known good, so a failure here is the route - most likely "
        "response_model validation or the current_user dependency."
    )
    return response.json()


def test_the_route_returns_visit_58_with_section_8(prod, monkeypatch, route_client):
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch, statuses=("SUBMITTED", "SUBMITTED"))

    body = _review_json(route_client)
    assert body["unavailable_reason"] is None
    visit = next((v for v in body["visits"] if v["shed_visit_id"] == VISIT_58), None)
    assert visit is not None, f"visit 58 absent from the JSON: {[v['shed_visit_id'] for v in body['visits']]}"
    assert visit["loco_number"] == "39065"
    assert visit["schedule_variant"] == "IA0"
    section = next((s for s in visit["sections"] if s["section_id"] == 8), None)
    assert section is not None, f"section 8 absent: {[s['section_id'] for s in visit['sections']]}"
    assert section["section_name"] == "M2-HR"
    assert section["checksheets"], "the section carried no checksheet list"


def test_the_route_returns_visit_60_with_section_8(prod, monkeypatch, route_client):
    _stub_active(monkeypatch)
    _build(prod, VISIT_60, "43570", "IC", monkeypatch, statuses=("SUBMITTED",))

    body = _review_json(route_client)
    visit = next((v for v in body["visits"] if v["shed_visit_id"] == VISIT_60), None)
    assert visit is not None
    assert visit["loco_number"] == "43570"
    assert visit["schedule_variant"] == "IC"
    assert 8 in [s["section_id"] for s in visit["sections"]]


def test_the_route_returns_both_visits_in_one_response(prod, monkeypatch, route_client):
    _stub_active(monkeypatch)
    _adopt(prod["db"], VISIT_58)
    _adopt(prod["db"], VISIT_60)
    _stub_frozen(monkeypatch, prod)
    _checksheet(prod, "M2E1", VISIT_58, "39065", "IA0", "SUBMITTED")
    _checksheet(prod, "M2E2", VISIT_60, "43570", "IC", "SUBMITTED")

    body = _review_json(route_client)
    assert {v["shed_visit_id"] for v in body["visits"]} == {VISIT_58, VISIT_60}
    for visit in body["visits"]:
        assert 8 in [s["section_id"] for s in visit["sections"]]


def test_the_routes_json_carries_every_field_the_dashboard_reads(prod, monkeypatch, route_client):
    """The response-SHAPE contract, asserted on real JSON keys. A renamed or dropped key is
    exactly the class of bug that leaves the page empty with a perfectly healthy service."""
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch, statuses=("SUBMITTED",))

    body = _review_json(route_client)
    assert set(body) >= {"visits", "unavailable_reason"}

    visit = next(v for v in body["visits"] if v["shed_visit_id"] == VISIT_58)
    for key in (
        "shed_visit_id", "loco_number", "locomotive_type", "schedule_variant", "technology",
        "arrival_at", "section_signoff_workflow", "total_required", "approved_count",
        "sections_total", "sections_signed", "sections",
    ):
        assert key in visit, f"visit is missing {key!r}"
    # The name the Dashboard actually reads is loco_number, NOT locomotive_number.
    assert "locomotive_number" not in visit

    section = next(s for s in visit["sections"] if s["section_id"] == 8)
    for key in (
        "section_id", "section_name", "total_required", "approved_count", "submitted_count",
        "rejected_count", "not_started_count", "readiness", "reason_text", "signoff_status",
        "signed_at", "signed_by_name", "signoff_id", "signed_document_available", "can_sign",
        "checksheets",
    ):
        assert key in section, f"section is missing {key!r}"

    item = section["checksheets"][0]
    for key in (
        "checksheet_id", "minor_inspection_equipment_id", "template_id", "equipment_name",
        "display_order", "status", "technician_name", "submitted_at", "approved_at",
        "rejection_reason", "locked_by_signoff",
    ):
        assert key in item, f"checksheet item is missing {key!r}"


def test_the_route_survives_a_requirement_with_no_checksheet(prod, monkeypatch, route_client):
    """Production's not-started requirements: 1 of 19 on visit 58, 5 of 19 on visit 60. Each
    serializes with checksheet_id, status, technician_name and the timestamps all NULL - if any of
    those were declared non-optional, response_model validation would 500 the whole route while
    build_review returned perfectly good objects."""
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch, statuses=("SUBMITTED",))

    body = _review_json(route_client)
    section = next(
        s for s in next(v for v in body["visits"] if v["shed_visit_id"] == VISIT_58)["sections"]
        if s["section_id"] == 8
    )
    not_started = [c for c in section["checksheets"] if c["checksheet_id"] is None]
    assert not_started, "the fixture produced no not-started requirement to test"
    for item in not_started:
        assert item["status"] is None
        assert item["technician_name"] is None
        assert item["submitted_at"] is None
    assert section["not_started_count"] == len(not_started)


def test_an_unreachable_dashboard_is_a_200_with_unavailable_reason(prod, monkeypatch, route_client):
    """NOT a 500, and NOT an empty success. The Dashboard distinguishes these, so the route must
    keep them distinguishable."""
    def _boom(schedule_family=None):
        raise client_module.OperationsDashboardIntegrationError("down")

    monkeypatch.setattr(client_module, "fetch_active_shed_visits", _boom)
    response = route_client.get("/minor-inspection/review")
    assert response.status_code == 200
    body = response.json()
    assert body["visits"] == []
    assert body["unavailable_reason"]


def test_a_scheme_less_dashboard_url_is_reported_not_crashed(prod, monkeypatch, route_client):
    """THE CONFIGURATION TRAP, and what it does NOT do.

    OPERATIONS_DASHBOARD_BASE_URL without a scheme ("127.0.0.1:8321" instead of
    "http://127.0.0.1:8321") makes httpx raise UnsupportedProtocol. That IS an httpx.HTTPError, so
    the client converts it to OperationsDashboardIntegrationError and the route answers 200 with
    unavailable_reason - NOT a 500, and NOT a silent empty success.

    This matters for diagnosis: a malformed OD URL makes the page show its "could not determine
    the work" notice. If the live page shows "No Minor Inspection work" instead, OD configuration
    is NOT the cause.

    httpx is stubbed to raise exactly what it raises for such a URL, rather than letting the call
    happen: this suite blocks real network access (RealNetworkCallAttempted), which would
    otherwise mask the behaviour under test.
    """
    import httpx

    def _unsupported_protocol(*args, **kwargs):
        raise httpx.UnsupportedProtocol(
            "Request URL is missing an 'http://' or 'https://' protocol."
        )

    monkeypatch.setenv("OPERATIONS_DASHBOARD_BASE_URL", "127.0.0.1:8321")
    monkeypatch.setenv("OPERATIONS_INTERNAL_API_KEY", "not-a-real-key")
    monkeypatch.setattr(httpx, "get", _unsupported_protocol)

    response = route_client.get("/minor-inspection/review")
    assert response.status_code == 200
    body = response.json()
    assert body["visits"] == []
    assert body["unavailable_reason"], (
        "a malformed OD base URL produced a silent empty success - the page would read that as "
        "'No Minor Inspection work' rather than as a configuration fault"
    )


def test_a_technician_is_refused_by_the_route(prod, monkeypatch, route_client):
    from app.security.dependencies import get_current_user
    from main import app

    app.dependency_overrides[get_current_user] = lambda: prod["technician"]
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch, statuses=("SUBMITTED",))

    response = route_client.get("/minor-inspection/review")
    assert response.status_code == 403


def test_an_admin_gets_multiple_sections_from_the_route(prod, monkeypatch, route_client):
    from app.security.dependencies import get_current_user
    from main import app

    app.dependency_overrides[get_current_user] = lambda: prod["admin"]
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch, statuses=("SUBMITTED",))

    body = _review_json(route_client)
    visit = next(v for v in body["visits"] if v["shed_visit_id"] == VISIT_58)
    assert len(visit["sections"]) > 1
    assert 8 in [s["section_id"] for s in visit["sections"]]


def test_a_scheme_less_url_is_what_httpx_actually_rejects():
    """The premise of the test above, verified against httpx rather than assumed: this is the
    exception class a scheme-less URL produces, and it is inside httpx.HTTPError - which is why
    the client converts it instead of letting it escape as a 500."""
    import httpx

    assert issubclass(httpx.UnsupportedProtocol, httpx.HTTPError)
    assert not issubclass(httpx.InvalidURL, httpx.HTTPError)


def test_review_reuses_visit_instances_and_bulk_loads_directory(prod, monkeypatch):
    """Page rendering must not re-query headers for every section/requirement."""
    from sqlalchemy import event
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch,
           statuses=("SUBMITTED", "SUBMITTED"))
    statements = []
    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.lower())
    engine = prod["db"].get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        review = review_service.build_review(prod["db"], prod["admin"])
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert review.visits
    # One directory read per request; no per-requirement Session.get SELECTs.
    equipment_reads = [s for s in statements if "from minor_inspection_equipment" in s]
    assert len(equipment_reads) == 1
    header_reads = [s for s in statements if "from checksheet_header" in s
                    and "checksheet_header.status" in s]
    assert 0 < len(header_reads) <= len(review.visits)
