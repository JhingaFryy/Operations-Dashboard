"""Simultaneous "Complete Test Before & Start Schedule Inspection" requests, on real PostgreSQL.

SQLite ignores SELECT ... FOR UPDATE, so the row lock that serializes this transition can only be
proven on PostgreSQL. Opt-in: set OD_TEST_POSTGRES_URL to a THROWAWAY database (its tables are
created and dropped here). Never point it at RDCMS.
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
from tests.conftest import (
    MockBLDCMSClient,
    MockLocoMasterClient,
    ensure_section,
    make_movement_supervisor_headers,
)

URL = os.environ.get("OD_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not URL, reason="set OD_TEST_POSTGRES_URL to a throwaway PostgreSQL database")


class SlowBLDCMS(MockBLDCMSClient):
    """Holds the first request inside its locked transaction long enough for the second to arrive."""

    def get_visit_checksheets(self, shed_visit_id, workflow_stage_type=None):
        time.sleep(0.8)
        return super().get_visit_checksheets(shed_visit_id, workflow_stage_type)


@pytest.fixture()
def pg():
    engine = create_engine(URL)
    models.Base.metadata.drop_all(bind=engine)
    models.Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    loco, bl = MockLocoMasterClient(), SlowBLDCMS()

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
        yield factory, loco, bl
    finally:
        app.dependency_overrides.clear()
        models.Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_two_simultaneous_requests_start_exactly_once(pg):
    factory, loco, bl = pg
    setup = factory()
    ensure_section(setup, id=18, code="SHIFT", name="SHIFT")
    headers = make_movement_supervisor_headers(setup)
    loco.add_locomotive("41642", loco_type="WAP7")
    bl.minor_inspection_configuration_complete = True
    for stage, template in (("TEST_BEFORE", 474), ("SCHEDULE_INSPECTION", 201), ("TEST_AFTER", 474)):
        bl.add_applicability(technology="WAP7", schedule_variant="IA", workflow_stage_type=stage,
                             section_id=18, template_id=template)
    client = TestClient(app)
    arrival = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(hours=6)
    visit_id = client.post("/api/shed-visits/in", headers=headers, json={
        "loco_number": "41642", "arrival_at": arrival.isoformat(), "schedule_family": "MINOR",
        "schedule_variant": "IA", "arrival_condition": "WORKING", "log_book_bookings": []}).json()["id"]
    package = setup.query(models.ShedVisitChecksheetPackage).filter_by(shed_visit_id=visit_id).one()
    tb_req = next(r for r in package.requirements if r.workflow_stage_type == "TEST_BEFORE")
    tb = setup.query(models.ShedVisitStage).filter_by(shed_visit_id=visit_id, stage_type="TEST_BEFORE").one()
    tb.status, tb.started_at = "IN_PROGRESS", arrival + timedelta(hours=1)
    setup.commit()
    bl.add_checksheet(visit_id, checksheet_id=1, template_id=tb_req.template_id, section_id=tb_req.section_id_snapshot,
                      workflow_stage_type="TEST_BEFORE", status="SUBMITTED")
    setup.close()

    started_at = (arrival + timedelta(hours=3)).isoformat()
    responses, barrier = [], threading.Barrier(2)

    def fire():
        barrier.wait()
        responses.append(TestClient(app).post(f"/api/shed-visits/{visit_id}/schedule-start",
                                              headers=headers, json={"started_at": started_at}))

    threads = [threading.Thread(target=fire) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert [r.status_code for r in responses] == [200, 200], [r.text for r in responses]
    assert sorted(r.json()["outcome"] for r in responses) == ["ALREADY_STARTED", "STARTED"]
    assert sorted(r.json()["test_before_completed"] for r in responses) == [False, True]

    check = factory()
    stages = {s.stage_type: s for s in check.query(models.ShedVisitStage).filter_by(shed_visit_id=visit_id)}
    assert stages["TEST_BEFORE"].status == "COMPLETED"
    assert stages["SCHEDULE_INSPECTION"].status == "IN_PROGRESS"
    assert check.get(models.ShedVisit, visit_id).schedule_started_at is not None
    assert check.query(models.ShedVisitEvent).filter_by(shed_visit_id=visit_id, event_type="SCHEDULE_STARTED").count() == 1
    check.close()
