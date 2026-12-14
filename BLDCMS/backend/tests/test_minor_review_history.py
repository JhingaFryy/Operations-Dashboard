"""Shed-out history view of the Minor / TOH-IOH review (historical visibility hotfix): the same per-visit build,
scoped exactly like the active view, from ONE bounded page of Operations Dashboard history - and read-only."""

from app.services import minor_inspection_review_service as review
from app.services import operations_dashboard_client as client_module
from tests.test_ppio_phase2c_signoff import _signed_scope1
from tests.test_minor_inspection_section_signoff import VISIT_ID, db, world  # noqa: F401


def _history(monkeypatch, calls, rows):
    def fake(params):
        calls.append(params)
        return {"items": rows, "total": len(rows), "page": params.get("page", 1), "page_size": params.get("page_size", 10)}
    monkeypatch.setattr(client_module, "fetch_shed_visit_history", fake)


def _row(family="MINOR"):
    return {"shed_visit_id": VISIT_ID, "loco_number": "30001", "loco_model": "WAP-7", "technology": "3_PHASE",
            "schedule_family": family, "schedule_variant": "IA", "status": "CLOSED",
            "arrival_at": "2026-11-01T00:00:00+00:00", "departed_at": "2026-11-03T00:00:00+00:00"}


def test_shed_out_visit_is_listed_read_only_with_its_signed_section(monkeypatch, world):
    signoff = _signed_scope1(world, monkeypatch)
    calls = []
    _history(monkeypatch, calls, [_row()])
    res = review.build_history_review(world["db"], world["supervisor"], "MINOR", loco_number=" 30001 ", page=2, page_size=5)
    assert calls == [{"schedule_family": "MINOR", "active": "false", "loco_number": "30001", "visit_id": None, "page": 2, "page_size": 5}]
    assert res.history and res.total == 1 and len(res.visits) == 1
    visit = res.visits[0]
    assert visit.read_only and visit.status == "CLOSED" and visit.departed_at is not None
    assert visit.sections and all(not s.can_sign for s in visit.sections)
    assert all(i.read_only for s in visit.sections for i in s.checksheets)
    signed = [s for s in visit.sections if s.signoff_id == signoff.id]
    assert signed and signed[0].signoff_status == "SIGNED"


def test_section_scoping_is_the_same_as_the_active_view(monkeypatch, world):
    _signed_scope1(world, monkeypatch)
    _history(monkeypatch, [], [_row()])
    history = review.build_history_review(world["db"], world["supervisor"], "MINOR").visits[0]
    active = review._build_visits(world["db"], world["supervisor"], [type("V", (), {
        "shed_visit_id": VISIT_ID, "loco_number": "30001", "locomotive_type": "WAP-7", "schedule_variant": "IA",
        "technology": "3_PHASE", "arrival_at": None, "schedule_family": "MINOR"})()])[0]
    assert [s.section_id for s in history.sections] == [s.section_id for s in active.sections]


def test_other_family_rows_and_dashboard_outage(monkeypatch, world):
    _history(monkeypatch, [], [_row("MAJOR")])
    assert review.build_history_review(world["db"], world["supervisor"], "MINOR").visits == []
    def down(params):
        raise client_module.OperationsDashboardIntegrationError("down")
    monkeypatch.setattr(client_module, "fetch_shed_visit_history", down)
    res = review.build_history_review(world["db"], world["supervisor"], "MINOR")
    assert res.visits == [] and res.unavailable_reason and res.history
