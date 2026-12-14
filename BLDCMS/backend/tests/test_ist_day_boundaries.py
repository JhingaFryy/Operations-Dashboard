"""Day-based dashboard figures mean an Asia/Kolkata calendar day; storage stays UTC.

BL-DCMS's columns are `timestamp without time zone` holding UTC wall clock, so an IST day is the
naive-UTC range [18:30 previous day, 18:30). A 2026-09-22 19:00 UTC submission is 00:30 IST on
23 Sep and belongs to 23 Sep - SQL date() would have counted it against 22 Sep.
"""

from datetime import date, datetime, timedelta, timezone

import pytest

from app.core.ist_time import ist_date_of, ist_day_bounds, ist_today


def test_the_ist_day_is_a_naive_utc_range_from_1830_to_1830():
    start, end = ist_day_bounds(date(2026, 9, 23))
    assert start == datetime(2026, 9, 22, 18, 30)
    assert end == datetime(2026, 9, 23, 18, 30)
    assert start.tzinfo is None and end.tzinfo is None, "compared against naive stored columns"


@pytest.mark.parametrize("stored_utc,expected", [
    (datetime(2026, 9, 22, 18, 29), date(2026, 9, 22)),
    (datetime(2026, 9, 22, 18, 30), date(2026, 9, 23)),
    (datetime(2026, 9, 22, 19, 0), date(2026, 9, 23)),   # 00:30 IST
    (datetime(2026, 9, 23, 18, 29, 59), date(2026, 9, 23)),
    (datetime(2026, 9, 22, 13, 57, 56, tzinfo=timezone.utc), date(2026, 9, 22)),
    (None, None),
])
def test_a_stored_timestamp_lands_on_its_ist_day(stored_utc, expected):
    assert ist_date_of(stored_utc) == expected


def test_the_boundary_instant_belongs_to_exactly_one_day():
    boundary = datetime(2026, 9, 22, 18, 30)
    prev_start, prev_end = ist_day_bounds(date(2026, 9, 22))
    start, end = ist_day_bounds(date(2026, 9, 23))
    assert not (prev_start <= boundary < prev_end)
    assert start <= boundary < end
    assert prev_end == start, "consecutive IST days meet with no gap and no overlap"


def test_ist_today_ignores_the_machines_timezone(monkeypatch):
    import time as time_module

    late_evening_utc = datetime(2026, 9, 22, 19, 0, tzinfo=timezone.utc)
    for zone in ("UTC", "America/New_York", "Asia/Kolkata"):
        monkeypatch.setenv("TZ", zone)
        time_module.tzset()
        assert ist_today(late_evening_utc) == date(2026, 9, 23), zone
    monkeypatch.undo()
    time_module.tzset()


def test_dashboard_stats_and_daily_counts_use_ist_days():
    import inspect

    from app.services import checksheet_service, system_health_service

    stats = inspect.getsource(checksheet_service.get_checksheet_analytics)
    assert "ist_day_bounds(today_ist)" in stats
    assert "now.replace(hour=0" not in stats
    assert "func.date(ChecksheetHeader.submitted_at)" not in stats, "UTC-day bucketing removed"

    counts = inspect.getsource(system_health_service.get_daily_counts)
    assert "ist_day_bounds(today)" in counts
    assert "func.date(ActivityLog" not in counts
    assert "func.date(DigitalSignature" not in counts

    pdf = inspect.getsource(system_health_service.get_pdf_generation_stats)
    assert "ist_date_of(created_at)" in pdf


# --------------------------------------------------------------- end to end, against real rows --

@pytest.fixture()
def analytics_world(monkeypatch):
    """Minimal analytics world: one loco/section/template, submissions placed by hand."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database.base import Base
    from app.models.checksheet_header import ChecksheetHeader
    from app.models.checksheet_template import ChecksheetTemplate
    from app.models.equipment import Equipment
    from app.models.locomotive import Locomotive
    from app.models.section import Section
    from app.models.user import User
    from app.services import checksheet_service as service_module

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    admin = User(employee_id="ADM1", name="Admin", mobile="9000000001", email=None,
                 password_hash="x", role="Admin", is_active=True)
    db.add(admin)
    db.add_all([
        Locomotive(id=1, loco_number="39018", loco_model="WAG9HC", technology="3_PHASE", is_active=True),
        Section(id=1, name="M4-HR"),
    ])
    db.commit()
    db.add(Equipment(id=1, equipment_name="Traction Motor", equipment_code="TM", is_active=True))
    db.add(ChecksheetTemplate(id=1, template_code="T1", version=1, equipment_id=None, section_id=1,
                              technology="3_PHASE", template_name="Common", is_active=True))
    db.commit()
    monkeypatch.setattr(service_module, "list_active_shed_visits", lambda db, schedule_family=None: [])
    db.refresh(admin)
    try:
        yield db, admin, ChecksheetHeader
    finally:
        db.close()


def _submit_at(db, ChecksheetHeader, stored_utc):
    db.add(ChecksheetHeader(
        locomotive_id=1, section_id=1, equipment_id=1, template_id=1,
        technician_mobile="9000000011", work_type="IA", status="SUBMITTED",
        shed_visit_id=901, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="SCHEDULE_INSPECTION",
        created_at=stored_utc, submitted_at=stored_utc,
    ))
    db.commit()


def test_a_0030_ist_submission_counts_on_the_ist_day_not_the_utc_one(analytics_world, monkeypatch):
    """2026-09-22 19:00 UTC == 2026-09-23 00:30 IST: it belongs to 23 Sep."""
    from app.services import checksheet_service
    from app.services.checksheet_service import get_checksheet_analytics

    db, admin, ChecksheetHeader = analytics_world
    _submit_at(db, ChecksheetHeader, datetime(2026, 9, 22, 19, 0))       # 00:30 IST on 23 Sep
    _submit_at(db, ChecksheetHeader, datetime(2026, 9, 22, 18, 29))      # 23:59 IST on 22 Sep
    _submit_at(db, ChecksheetHeader, datetime(2026, 9, 23, 10, 0))       # 15:30 IST on 23 Sep

    monkeypatch.setattr(checksheet_service, "ist_today", lambda: date(2026, 9, 23))

    result = get_checksheet_analytics(db, current_user=admin)
    trend = {row["date"]: row["count"] for row in result["daily_trend"]}

    assert trend["2026-09-23"] == 2, "00:30 IST and 15:30 IST both belong to 23 Sep"
    assert trend["2026-09-22"] == 1, "23:59 IST belongs to 22 Sep"
    assert result["today_submitted"] == 2, "'today' is the IST day, not the UTC day"
    assert [row["date"] for row in result["daily_trend"]][-1] == "2026-09-23"
    assert len(result["daily_trend"]) == 30
