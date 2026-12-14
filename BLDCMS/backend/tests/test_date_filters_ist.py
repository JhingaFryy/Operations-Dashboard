"""Date filters mean IST calendar days.

The Dashboard's date pickers send "2026-10-23". FastAPI used to read that as 2026-10-23 00:00 and
compare it with the UTC-stored created_at, so "from 23 Oct" started at 05:30 IST and "to 23 Oct"
excluded the whole of 23 Oct. A plain date now means that Asia/Kolkata day, inclusive; a timestamp
(what Android 1.8 and earlier send) keeps exactly the meaning it had. In-memory SQLite, service layer.
"""

from datetime import datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api._date_filters import filter_bounds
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
from app.services.checksheet_service import get_checksheet_list

# Stored (naive UTC)            IST
LATE_22 = datetime(2026, 10, 22, 18, 0)    # 22 Oct 23:30
EARLY_23 = datetime(2026, 10, 22, 19, 0)   # 23 Oct 00:30
NOON_23 = datetime(2026, 10, 23, 6, 30)    # 23 Oct 12:00
LATE_23 = datetime(2026, 10, 23, 18, 29)   # 23 Oct 23:59
EARLY_24 = datetime(2026, 10, 23, 18, 31)  # 24 Oct 00:01


@pytest.fixture()
def admin():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    user = User(employee_id="ADM1", name="Admin", mobile="9000000001", email=None,
                password_hash="x", role="Admin", is_active=True)
    db.add_all([user, Locomotive(id=1, loco_number="39018", loco_model="WAG9HC", technology="3_PHASE", is_active=True),
                Section(id=1, name="M4-HR")])
    db.commit()
    db.add(Equipment(id=1, equipment_name="Traction Motor", equipment_code="TM", is_active=True))
    db.add(ChecksheetTemplate(id=1, template_code="T1", version=1, section_id=1, technology="3_PHASE",
                              template_name="Common", is_active=True))
    db.commit()
    for created in (LATE_22, EARLY_23, NOON_23, LATE_23, EARLY_24):
        db.add(ChecksheetHeader(locomotive_id=1, section_id=1, equipment_id=1, template_id=1,
                                technician_mobile="9", work_type="IA", status="SUBMITTED",
                                created_at=created))
    db.commit()
    db.refresh(user)
    yield db, user
    db.close()


def _created(admin, date_from=None, date_to=None):
    db, user = admin
    lo, hi = filter_bounds(date_from, date_to)
    items = get_checksheet_list(db, limit=100, date_from=lo, date_to=hi, current_user=user)["items"]
    return sorted(i["created_at"] for i in items)


def test_a_single_ist_day_includes_its_whole_day_and_nothing_else(admin):
    assert _created(admin, "2026-10-23", "2026-10-23") == [EARLY_23, NOON_23, LATE_23]


def test_from_and_to_dates_are_inclusive_ist_days(admin):
    assert _created(admin, date_from="2026-10-23") == [EARLY_23, NOON_23, LATE_23, EARLY_24]
    assert _created(admin, date_to="2026-10-22") == [LATE_22]


def test_timestamp_filters_keep_their_previous_utc_meaning(admin):
    # What Android 1.8 sends: offset-less UTC instants - unchanged behaviour.
    assert _created(admin, "2026-10-22T18:30:00", "2026-10-23T18:29:59") == [EARLY_23, NOON_23, LATE_23]


def test_an_unparseable_filter_is_a_422():
    with pytest.raises(HTTPException) as error:
        filter_bounds("23/10/2026", None)
    assert error.value.status_code == 422
