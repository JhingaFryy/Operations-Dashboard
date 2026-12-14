"""Production-reset phase: analytics reoriented around operational railway context.

Verifies the new operational dimensions (schedule / locomotive / technician / active shed visit)
and every new filter, including combinations, and that schedule is read from the checksheet's own
shed-visit-derived columns rather than inferred from anything else.

In-memory SQLite, service layer called directly - no production database is touched.
"""

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability  # noqa: F401
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
from app.models.notification import Notification  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import ChecksheetStatus
from app.schemas.shed_visit import ActiveShedVisitResponse
from app.services import checksheet_service as service_module
from app.services.checksheet_service import get_checksheet_analytics, get_checksheet_list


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


def _visit(vid, loco_number, variant="IA"):
    return ActiveShedVisitResponse(
        shed_visit_id=vid, loco_number=loco_number, schedule_family="MINOR",
        schedule_variant=variant, status="IN_SHED",
        arrival_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        locomotive_type="WAG9HC", technology="3_PHASE",
    )


@pytest.fixture()
def world(db_session, monkeypatch):
    """Two locos in shed under different variants, plus one departed visit's historical work."""
    admin = User(employee_id="ADM1", name="Admin", mobile="9000000001", email=None,
                 password_hash="x", role="Admin", is_active=True)
    t1 = User(employee_id="TEC1", name="Tech One", mobile="9000000011", email=None,
              password_hash="x", role="Technician", is_active=True)
    t2 = User(employee_id="TEC2", name="Tech Two", mobile="9000000022", email=None,
              password_hash="x", role="Technician", is_active=True)
    db_session.add_all([admin, t1, t2])
    db_session.add_all([
        Locomotive(id=1, loco_number="39018", loco_model="WAG9HC", technology="3_PHASE", is_active=True),
        Locomotive(id=2, loco_number="30634", loco_model="WAG9HC", technology="3_PHASE", is_active=True),
        Section(id=1, name="M4-HR"), Section(id=2, name="SHIFT"),
    ])
    db_session.commit()
    db_session.add_all([
        Equipment(id=1, equipment_name="Traction Motor", equipment_code="TM", is_active=True),
        Equipment(id=2, equipment_name="Compressor", equipment_code="CP", is_active=True),
    ])
    db_session.add(ChecksheetTemplate(id=1, template_code="T1", version=1, equipment_id=None,
                                      section_id=1, technology="3_PHASE",
                                      template_name="Common", is_active=True))
    db_session.commit()

    def add(visit, loco, section, equip, variant, status, mobile):
        db_session.add(ChecksheetHeader(
            locomotive_id=loco, section_id=section, equipment_id=equip, template_id=1,
            technician_mobile=mobile, work_type=variant, status=status,
            shed_visit_id=visit, schedule_family="MINOR", schedule_variant=variant,
            workflow_stage_type="SCHEDULE_INSPECTION",
            created_at=datetime(2026, 2, 1), submitted_at=datetime(2026, 2, 1),
        ))

    # visit 101 -> loco 39018, IA   | visit 102 -> loco 30634, IB  (both active)
    add(101, 1, 1, 1, "IA", "SUBMITTED", "9000000011")
    add(101, 1, 1, 2, "IA", "APPROVED",  "9000000011")
    add(101, 1, 2, 1, "IA", "REJECTED",  "9000000022")
    add(102, 2, 1, 1, "IB", "SUBMITTED", "9000000022")
    # visit 900 -> loco 39018, a PAST visit that is no longer in shed
    add(900, 1, 1, 1, "IA", "APPROVED",  "9000000011")
    db_session.commit()

    monkeypatch.setattr(
        service_module, "list_active_shed_visits",
        lambda db, schedule_family=None: [_visit(101, "39018", "IA"), _visit(102, "30634", "IB")],
    )
    db_session.refresh(admin)
    return admin


def _an(db_session, admin, **kw):
    return get_checksheet_analytics(db_session, current_user=admin, **kw)


# ------------------------------------------------------------------ dimensions --

def test_by_schedule_comes_from_visit_columns_not_template_names(db_session, world):
    result = _an(db_session, world)
    by_schedule = {(r["schedule_family"], r["schedule_variant"]): r["count"] for r in result["by_schedule"]}
    assert by_schedule == {("MINOR", "IA"): 4, ("MINOR", "IB"): 1}


def test_by_locomotive_is_reported(db_session, world):
    result = _an(db_session, world)
    by_loco = {r["loco_number"]: r["count"] for r in result["by_locomotive"]}
    assert by_loco == {"39018": 4, "30634": 1}


def test_by_technician_resolves_names(db_session, world):
    result = _an(db_session, world)
    by_tech = {r["technician_name"]: r["count"] for r in result["by_technician"]}
    assert by_tech == {"Tech One": 3, "Tech Two": 2}


def test_active_visit_workload_covers_in_shed_locos_with_status_breakdown(db_session, world):
    result = _an(db_session, world)
    assert result["active_visits_available"] is True
    workload = {w["shed_visit_id"]: w for w in result["active_visit_workload"]}
    assert set(workload) == {101, 102}

    v101 = workload[101]
    assert v101["loco_number"] == "39018"
    assert v101["locomotive_id"] == 1
    assert v101["schedule_variant"] == "IA"
    assert (v101["total"], v101["submitted"], v101["approved"], v101["rejected"]) == (3, 1, 1, 1)
    # The departed visit 900's work must NOT be folded into the active visit for the same loco.
    assert v101["total"] == 3


def test_unreachable_dashboard_degrades_visit_context_without_failing(db_session, world, monkeypatch):
    def _boom(db, schedule_family=None):
        raise RuntimeError("dashboard down")

    monkeypatch.setattr(service_module, "list_active_shed_visits", _boom)
    result = _an(db_session, world)

    assert result["active_visits_available"] is False
    assert result["active_visit_workload"] == []
    # The rest of the analytics still computes.
    assert result["status_distribution"]["SUBMITTED"] == 2


# --------------------------------------------------------------------- filters --

def test_locomotive_filter(db_session, world):
    assert _an(db_session, world, locomotive_id=2)["status_distribution"]["SUBMITTED"] == 1
    assert sum(r["count"] for r in _an(db_session, world, locomotive_id=1)["by_schedule"]) == 4


def test_schedule_variant_filter(db_session, world):
    result = _an(db_session, world, schedule_variant="IB")
    assert [(r["schedule_variant"], r["count"]) for r in result["by_schedule"]] == [("IB", 1)]


def test_schedule_family_filter(db_session, world):
    assert sum(r["count"] for r in _an(db_session, world, schedule_family="MINOR")["by_schedule"]) == 5
    assert _an(db_session, world, schedule_family="MAJOR")["by_schedule"] == []


def test_section_filter(db_session, world):
    result = _an(db_session, world, section_id=2)
    assert sum(r["count"] for r in result["by_locomotive"]) == 1


def test_equipment_filter(db_session, world):
    result = _an(db_session, world, equipment_id=2)
    assert sum(r["count"] for r in result["by_locomotive"]) == 1


def test_status_filter(db_session, world):
    result = _an(db_session, world, status_value="APPROVED")
    assert sum(r["count"] for r in result["by_locomotive"]) == 2


def test_technician_filter(db_session, world):
    result = _an(db_session, world, technician_mobile="9000000022")
    assert sum(r["count"] for r in result["by_schedule"]) == 2


def test_shed_visit_filter(db_session, world):
    result = _an(db_session, world, shed_visit_id=101)
    assert sum(r["count"] for r in result["by_locomotive"]) == 3


def test_active_only_excludes_departed_visits(db_session, world):
    """The 5th checksheet belongs to visit 900, which is no longer in shed."""
    assert sum(r["count"] for r in _an(db_session, world)["by_locomotive"]) == 5
    assert sum(r["count"] for r in _an(db_session, world, active_only=True)["by_locomotive"]) == 4


def test_active_only_with_no_active_visits_yields_zero_not_everything(db_session, world, monkeypatch):
    """Regression guard: an empty active-visit list must filter everything out, not disable the filter."""
    monkeypatch.setattr(service_module, "list_active_shed_visits", lambda db, schedule_family=None: [])
    result = _an(db_session, world, active_only=True)
    assert result["by_locomotive"] == []
    assert result["by_schedule"] == []


# ---------------------------------------------------------------- combinations --

def test_equipment_filter_combined_with_locomotive_and_schedule(db_session, world):
    """Part G: equipment counts are only meaningful inside loco/schedule context."""
    # loco 1 + equipment 1 + IA spans three rows: two on the active visit 101 (sections M4-HR
    # and SHIFT) and one on the departed visit 900.
    result = _an(db_session, world, equipment_id=1, locomotive_id=1, schedule_variant="IA")
    assert sum(r["count"] for r in result["by_locomotive"]) == 3
    # Constraining to work in shed right now drops the departed visit's row - this is exactly the
    # context that turns a bare equipment tally into an operational number.
    scoped = _an(db_session, world, equipment_id=1, locomotive_id=1,
                 schedule_variant="IA", active_only=True)
    assert sum(r["count"] for r in scoped["by_locomotive"]) == 2


def test_section_status_and_technician_combined(db_session, world):
    result = _an(db_session, world, section_id=1, status_value="APPROVED",
                 technician_mobile="9000000011")
    assert sum(r["count"] for r in result["by_locomotive"]) == 2


def test_combination_with_no_matches_is_empty_not_unfiltered(db_session, world):
    result = _an(db_session, world, locomotive_id=2, schedule_variant="IA")
    assert result["by_locomotive"] == []
    assert result["by_technician"] == []


# ------------------------------------------------- checksheet list scoping (Part F) --

def test_list_active_only_shows_in_shed_work_only(db_session, world):
    """The Checksheets page's primary operational view."""
    everything = get_checksheet_list(db_session, limit=100, current_user=world)
    assert everything["total"] == 5

    in_shed = get_checksheet_list(db_session, limit=100, active_only=True, current_user=world)
    assert in_shed["total"] == 4
    assert all(row["shed_visit_id"] in (101, 102) for row in in_shed["items"])


def test_list_active_only_with_unreachable_dashboard_is_empty_not_everything(db_session, world, monkeypatch):
    """A failure must never silently widen an operational view back to full history."""
    def _boom(db, schedule_family=None):
        raise RuntimeError("dashboard down")

    monkeypatch.setattr(service_module, "list_active_shed_visits", _boom)
    result = get_checksheet_list(db_session, limit=100, active_only=True, current_user=world)
    assert result["total"] == 0


def test_list_template_filter(db_session, world):
    assert get_checksheet_list(db_session, limit=100, template_id=1, current_user=world)["total"] == 5
    assert get_checksheet_list(db_session, limit=100, template_id=999, current_user=world)["total"] == 0


def test_list_schedule_filter_combined_with_active_only(db_session, world):
    result = get_checksheet_list(
        db_session, limit=100, schedule_variant="IA", active_only=True, current_user=world
    )
    assert result["total"] == 3
    assert all(row["schedule_variant"] == "IA" for row in result["items"])


def test_list_locomotive_and_status_filters_combine(db_session, world):
    result = get_checksheet_list(
        db_session, limit=100, locomotive_id=1, status=ChecksheetStatus.APPROVED, current_user=world
    )
    assert result["total"] == 2
