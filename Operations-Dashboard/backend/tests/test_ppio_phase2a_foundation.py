"""PPIO Phase 2A (migration 094) - the application side of the versioned foundation, on the SQLite
test schema (the database-side rules are proven on PostgreSQL in test_094_migration_pg.py)."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.exc import IntegrityError

from app.db import models
from app.services import checksheet_work_package_service as pkgsvc
from app.services import visit_scope_lock, workflow_common
from tests.test_ppio_planning_phase1 import _assign, _shed_in, world  # noqa: F401  (fixture)


def _planned(raw_client, world):
    v = _shed_in(raw_client, world["h"]["shift_sup"]).json()["id"]
    assert _assign(raw_client, world["h"]["ppio_tech"], v).status_code == 200
    world["db"].expire_all()
    return v


def test_initial_assignment_records_revision_1_and_planning_facts(raw_client, world):
    v = _planned(raw_client, world)
    db = world["db"]
    visit = db.get(models.ShedVisit, v)
    assert visit.schedule_revision == 1 and visit.schedule_effective_from and visit.schedule_assigned_at
    rev = db.query(models.ShedVisitScheduleRevision).filter_by(shed_visit_id=v).one()
    assert (rev.revision, rev.source, rev.to_schedule_variant, rev.to_package_version) == (1, "INITIAL_ASSIGNMENT", "IA", 1)
    assert rev.actor_user_id == world["users"]["ppio_tech"].id and rev.actor_role == "Technician"
    assert rev.source_event_id == db.query(models.ShedVisitEvent).filter_by(
        shed_visit_id=v, event_type="SCHEDULE_CHANGED").one().id
    pkg = db.query(models.ShedVisitChecksheetPackage).filter_by(shed_visit_id=v).one()
    assert pkg.version == 1 and pkg.superseded_at is None


def test_unplanned_visit_is_revision_0_with_no_history(raw_client, world):
    v = _shed_in(raw_client, world["h"]["shift_sup"]).json()["id"]
    world["db"].expire_all()
    assert world["db"].get(models.ShedVisit, v).schedule_revision == 0
    assert world["db"].query(models.ShedVisitScheduleRevision).filter_by(shed_visit_id=v).count() == 0


def test_frozen_package_payload_carries_version_and_revision(raw_client, world):
    v = _planned(raw_client, world)
    body = pkgsvc.get_frozen_work_package(world["db"], v)
    assert body["package_version"] == 1 and body["schedule_revision"] == 1 and body["requirements"]


def test_only_the_active_package_is_the_scope_and_history_coexists(raw_client, world):
    v = _planned(raw_client, world)
    db = world["db"]
    old = db.query(models.ShedVisitChecksheetPackage).filter_by(shed_visit_id=v).one()
    db.add(models.ShedVisitChecksheetPackage(shed_visit_id=v, version=2, generated_at=datetime.now(timezone.utc)))
    with pytest.raises(IntegrityError):                       # a second ACTIVE package
        db.commit()
    db.rollback()
    old = db.query(models.ShedVisitChecksheetPackage).filter_by(shed_visit_id=v).one()
    old.superseded_at, old.superseded_by_revision_id = datetime.now(timezone.utc), 99
    db.add(models.ShedVisitChecksheetPackage(shed_visit_id=v, version=2, generated_at=datetime.now(timezone.utc)))
    db.commit()
    active = pkgsvc._get_existing_package(db, v)
    assert active.version == 2 and active.requirements == []  # the superseded v1 is history, not scope
    assert db.query(models.ShedVisitChecksheetPackage).filter_by(shed_visit_id=v).count() == 2


def test_retired_stages_are_history_and_current_stages_stay_unique(raw_client, world):
    v = _planned(raw_client, world)
    db = world["db"]
    tb = workflow_common.get_stage_or_404(db, v, "TEST_BEFORE")
    tb.retired_at = datetime.now(timezone.utc)
    db.add(models.ShedVisitStage(shed_visit_id=v, stage_type="TEST_BEFORE", stage_order=1, status="PENDING",
                                 scope_version=2, created_at=tb.created_at, updated_at=tb.updated_at))
    db.commit()
    current = workflow_common.get_stage_or_404(db, v, "TEST_BEFORE")
    assert current.scope_version == 2 and len(workflow_common.get_stages(db, v)) == 3
    db.add(models.ShedVisitStage(shed_visit_id=v, stage_type="TEST_BEFORE", stage_order=7, status="PENDING",
                                 scope_version=3, created_at=tb.created_at, updated_at=tb.updated_at))
    with pytest.raises(IntegrityError):                       # two CURRENT Test Before stages
        db.commit()
    db.rollback()


def test_scope_lock_reports_revision_and_refuses_stale_scope_on_sqlite(raw_client, world):
    v = _planned(raw_client, world)
    assert visit_scope_lock.lock_for_scope_write(world["db"], v) == 1
    with pytest.raises(visit_scope_lock.ScheduleRevisedError):
        visit_scope_lock.lock_for_scope_write(world["db"], v, expected_revision=0)


def test_admin_deletion_covers_the_revision_history(raw_client, world):
    from app.services import admin_deletion_service as svc

    from app.db.shared_tables import bl_metadata

    bl_metadata.create_all(bind=world["db"].get_bind())   # the BL tables the deletion manifest reads
    v = _planned(raw_client, world)
    steps = svc.build_visit_steps(world["db"], v)
    names = [s.entity_type for s in steps]
    assert "shed_visit_schedule_revisions" in names
    assert names.index("shed_visit_schedule_revisions") < names.index("shed_visits")
    assert "shed_visit_schedule_revisions" in svc._GUARDED_ENTITIES
