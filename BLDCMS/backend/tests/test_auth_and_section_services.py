import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.section import Section
from app.models.user import User
from app.models.user_session import UserSession
from app.schemas.otp_log import LoginRequest
from app.security.password import hash_password
from app.services.auth_service import dashboard_login
from app.services.section_service import delete_section


from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_value import ChecksheetValue
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
from app.models.section_equipment_map import SectionEquipmentMap
from app.models.template_field import TemplateField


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


def test_dashboard_login_rejects_inactive_users(db_session):
    user = User(
        employee_id="EMP001",
        name="Inactive User",
        mobile="9999999999",
        email="inactive@example.com",
        password_hash=hash_password("secret123"),
        role="Technician",
        is_active=False,
    )
    db_session.add(user)
    db_session.commit()

    result = dashboard_login(
        db_session,
        LoginRequest(employee_id="EMP001", password="secret123"),
    )

    assert result is None


def test_delete_section_rejects_when_section_is_in_use(db_session):
    section = Section(name="Section A")
    db_session.add(section)
    db_session.commit()
    db_session.refresh(section)

    user = User(
        employee_id="EMP003",
        name="Linked User",
        mobile="7777777777",
        email="linked@example.com",
        password_hash=hash_password("secret123"),
        role="Supervisor",
        is_active=True,
        section_id=section.id,
    )
    db_session.add(user)
    db_session.commit()

    with pytest.raises(Exception) as exc_info:
        delete_section(db_session, section.id)

    assert exc_info.value.status_code == 400
