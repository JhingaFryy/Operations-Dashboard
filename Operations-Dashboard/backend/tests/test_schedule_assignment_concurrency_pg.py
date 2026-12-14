"""Two PPIO planners assign the same unplanned visit at the same moment, on real PostgreSQL.

SQLite ignores SELECT ... FOR UPDATE, so the lock that serializes initial schedule assignment can
only be proven on PostgreSQL. Opt-in: set OD_TEST_POSTGRES_URL to a THROWAWAY database (its tables
are created and dropped here). Never point it at RDCMS.
"""
import os
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import models
from app.db.session import get_db
from app.main import app
from app.services.bldcms_client import get_bldcms_client
from app.services.loco_master_client import get_loco_master_client
from tests.conftest import MockBLDCMSClient, MockLocoMasterClient, auth_header, ensure_section, make_user

URL = os.environ.get("OD_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not URL, reason="set OD_TEST_POSTGRES_URL to a throwaway PostgreSQL database")


class SlowBLDCMS(MockBLDCMSClient):
    """Holds the first assignment inside its locked transaction long enough for the second to arrive."""

    def resolve_applicability(self, loco_type, schedule_family, schedule_variant, workflow_stage_type):
        time.sleep(0.4)
        return super().resolve_applicability(loco_type, schedule_family, schedule_variant, workflow_stage_type)


@pytest.fixture()
def pg():
    engine = create_engine(URL)
    models.Base.metadata.drop_all(bind=engine)
    models.Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    setup = factory()
    loco, bl = MockLocoMasterClient(setup), SlowBLDCMS()

    def _db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_loco_master_client] = lambda: loco
    app.dependency_overrides[get_bldcms_client] = lambda: bl
    try:
        yield factory, setup, loco, bl
    finally:
        app.dependency_overrides.clear()
        setup.close()
        models.Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_two_simultaneous_initial_assignments_plan_the_visit_exactly_once(pg):
    factory, setup, loco, bl = pg
    shift = ensure_section(setup, id=18, code="SHIFT", name="SHIFT")
    ppio = ensure_section(setup, id=40, code="PPIO", name="PPIO")
    make_user(setup, 1, "SHSUP", "Shift", "Supervisor", "x", section_id=shift.id)
    make_user(setup, 2, "PPSUP", "PPIO Sup", "Supervisor", "x", section_id=ppio.id)
    make_user(setup, 3, "PPTECH", "PPIO Tech", "Technician", "x", section_id=ppio.id)
    loco.add_locomotive("41642", loco_type="WAP7")
    for variant in ("IA", "IC"):
        for stage, template in (("TEST_BEFORE", 474), ("SCHEDULE_INSPECTION", 201), ("TEST_AFTER", 474)):
            bl.add_applicability(technology="WAP7", schedule_variant=variant, workflow_stage_type=stage,
                                 section_id=18, template_id=template)
    client = TestClient(app)
    arrival = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(hours=3)
    shed_in = client.post("/api/shed-visits/in", headers=auth_header("SHSUP", "Supervisor", 1), json={
        "loco_number": "41642", "arrival_at": arrival.isoformat(), "arrival_condition": "WORKING",
        "log_book_bookings": []})
    assert shed_in.status_code == 200, shed_in.text
    visit_id = shed_in.json()["id"]

    results = {}

    def assign(key, headers, variant):
        results[key] = TestClient(app).post(f"/api/planning/visits/{visit_id}/schedule", headers=headers, json={
            "schedule_family": "MINOR", "schedule_variant": variant,
            "effective_from": (arrival + timedelta(minutes=30)).isoformat()})

    threads = [threading.Thread(target=assign, args=("sup", auth_header("PPSUP", "Supervisor", 2), "IA")),
               threading.Thread(target=assign, args=("tech", auth_header("PPTECH", "Technician", 3), "IC"))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    codes = sorted(r.status_code for r in results.values())
    assert codes == [200, 409], {k: (r.status_code, r.text[:200]) for k, r in results.items()}
    loser = next(r for r in results.values() if r.status_code == 409)
    assert loser.json()["detail"]["code"] == "SCHEDULE_ALREADY_ASSIGNED"
    winner = next(r for r in results.values() if r.status_code == 200).json()

    check = factory()
    visit = check.get(models.ShedVisit, visit_id)
    assert visit.schedule_variant == winner["schedule_variant"]
    assert check.query(models.ShedVisitChecksheetPackage).filter_by(shed_visit_id=visit_id).count() == 1
    assert check.query(models.ShedVisitStage).filter_by(shed_visit_id=visit_id).count() == 3
    assert check.query(models.ShedVisitEvent).filter_by(shed_visit_id=visit_id, event_type="SCHEDULE_CHANGED").count() == 1
    check.close()
