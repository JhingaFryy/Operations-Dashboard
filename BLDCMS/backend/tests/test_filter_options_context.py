"""Locomotive filter options follow the page context (tab + "In shed now").

TA/TB + In shed now lists every authorised active visit whose Test Before / Test After work is offered,
resolved by the SHIFT work list's own rule (checksheet_work_service.visit_offers_tbta), before any
checksheet exists. Callers without the new parameters keep the historical options."""
from types import SimpleNamespace as NS

import pytest
from fastapi import HTTPException

from test_minor_tab_production_shape import db, prod, _build, _stub_active, VISIT_58  # noqa: F401
from app.models.checksheet_header import ChecksheetHeader
from app.services import checksheet_service, checksheet_work_service, frozen_work_package, visit_schedule_scope
from app.services.checksheet_service import get_checksheet_filter_options
from app.services.operations_dashboard_client import OperationsDashboardIntegrationError


def _visit(vid, loco, family="MINOR", variant="IA", technology="3_PHASE"):
    return NS(shed_visit_id=vid, loco_number=loco, schedule_family=family, schedule_variant=variant,
              technology=technology, locomotive_type="WAG9")


def _shift(prod):
    actor = prod["m2_supervisor"]
    actor.section.code = actor.section.name = "SHIFT"
    prod["db"].commit()
    return actor


@pytest.fixture
def seeded(prod, monkeypatch):
    _stub_active(monkeypatch)
    _build(prod, VISIT_58, "39065", "IA0", monkeypatch, statuses=("SUBMITTED",))   # Inspection rows only
    return prod


def _active(monkeypatch, visits, offers):
    monkeypatch.setattr(checksheet_service, "list_active_shed_visits", lambda db: visits)
    monkeypatch.setattr(checksheet_work_service, "visit_offers_tbta", lambda db, v: v.loco_number in offers)


def test_without_context_options_are_unchanged(seeded, monkeypatch):
    _active(monkeypatch, [], set())
    assert get_checksheet_filter_options(seeded["db"], seeded["admin"])["loco_numbers"] == ["39065"]


def test_tbta_in_shed_adds_applicable_visits_without_checksheets(seeded, monkeypatch):
    visits = [_visit(58, "39065"), _visit(166, "39131"), _visit(172, "22562", family="MAJOR", variant="IOH"),
              _visit(200, "43000", family=None, variant=None)]
    _active(monkeypatch, visits, offers={"39065", "39131", "43000"})
    for actor in (seeded["admin"], _shift(seeded)):
        locos = get_checksheet_filter_options(seeded["db"], actor, dashboard_view="tbta", active_only=True)["loco_numbers"]
        assert locos == ["39065", "39131", "43000"]          # Major-only 22562 excluded; unplanned 43000 included


def test_tbta_history_lists_only_tbta_checksheets(seeded, monkeypatch):
    _active(monkeypatch, [_visit(166, "39131")], offers={"39131"})
    assert get_checksheet_filter_options(seeded["db"], seeded["admin"], dashboard_view="tbta")["loco_numbers"] == []
    header = seeded["db"].query(ChecksheetHeader).first()
    header.minor_inspection_equipment_id, header.workflow_stage_type = None, "TEST_BEFORE"
    seeded["db"].commit()
    assert get_checksheet_filter_options(seeded["db"], seeded["admin"], dashboard_view="tbta")["loco_numbers"] == ["39065"]


def test_all_tab_in_shed_restricts_to_active_visits(seeded, monkeypatch):
    _active(monkeypatch, [_visit(999, "39131")], offers={"39131"})
    assert get_checksheet_filter_options(seeded["db"], seeded["admin"], dashboard_view="all", active_only=True)["loco_numbers"] == []
    _active(monkeypatch, [_visit(VISIT_58, "39065")], offers=set())
    assert get_checksheet_filter_options(seeded["db"], seeded["admin"], dashboard_view="all", active_only=True)["loco_numbers"] == ["39065"]


def test_unreachable_dashboard_never_widens(seeded, monkeypatch):
    def boom(db):
        raise RuntimeError("down")
    monkeypatch.setattr(checksheet_service, "list_active_shed_visits", boom)
    assert get_checksheet_filter_options(seeded["db"], seeded["admin"], dashboard_view="tbta", active_only=True)["loco_numbers"] == []


def test_permissions_preserved(seeded, monkeypatch):
    _active(monkeypatch, [_visit(166, "39131")], offers={"39131"})
    with pytest.raises(HTTPException) as exc:            # ordinary section supervisor: no TA/TB tab
        get_checksheet_filter_options(seeded["db"], seeded["other_supervisor"], dashboard_view="tbta", active_only=True)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:            # SHIFT: no All tab
        get_checksheet_filter_options(seeded["db"], _shift(seeded), dashboard_view="all", active_only=True)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        get_checksheet_filter_options(seeded["db"], seeded["admin"], dashboard_view="minor")
    assert exc.value.status_code == 422


# ---- visit_offers_tbta: the work list's resolvers, no second rule ----

def test_offers_major_never(monkeypatch):
    monkeypatch.setattr(frozen_work_package, "fetch", lambda vid: pytest.fail("Major must not resolve TB/TA"))
    assert checksheet_work_service.visit_offers_tbta(None, _visit(172, "22562", family="MAJOR", variant="IOH")) is False


def test_offers_unplanned_uses_variant_independent_rows(monkeypatch):
    seen = []
    monkeypatch.setattr(visit_schedule_scope, "variant_independent_stage_templates",
                        lambda db, t, stage, m: seen.append(stage) or (["row"] if stage == "TEST_BEFORE" else []))
    assert checksheet_work_service.visit_offers_tbta(None, _visit(200, "43000", family=None, variant=None)) is True
    monkeypatch.setattr(visit_schedule_scope, "variant_independent_stage_templates", lambda *a: [])
    assert checksheet_work_service.visit_offers_tbta(None, _visit(200, "43000", family=None, variant=None)) is False


def test_offers_planned_minor_uses_frozen_package(monkeypatch):
    monkeypatch.setattr(frozen_work_package, "fetch", lambda vid: "PKG")
    calls = []
    monkeypatch.setattr(frozen_work_package, "scoped_rows",
                        lambda db, pkg, t, v, stage, m: calls.append((pkg, v, stage)) or (["row"] if stage == "TEST_AFTER" else []))
    assert checksheet_work_service.visit_offers_tbta(None, _visit(166, "39131")) is True
    assert calls == [("PKG", "IA", "TEST_BEFORE"), ("PKG", "IA", "TEST_AFTER")]


def test_offers_fails_closed_without_package(monkeypatch):
    def down(vid):
        raise OperationsDashboardIntegrationError("down")
    monkeypatch.setattr(frozen_work_package, "fetch", down)
    assert checksheet_work_service.visit_offers_tbta(None, _visit(166, "39131")) is False
