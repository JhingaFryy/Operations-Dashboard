"""Migration 098 / Option 2: a Major visit frozen before an equipment was split into slot -1/-2 is not offered
slot 2 (frozen-package membership decides); filled work stays visible; no package call without a duplicate."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.equipment import Equipment
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_work import MajorEquipmentTemplateItem
from app.services import major_checksheet_work_service as svc
from app.services.frozen_work_package import UNFROZEN, FrozenPackage, FrozenRequirement


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    s = sessionmaker(bind=engine)()
    for tid in (7, 642, 10):
        s.add(ChecksheetTemplate(id=tid, template_code=f"T{tid}", version=1, technology="3_PHASE",
                                 template_name="Checksheet for OCB" if tid != 10 else "Checksheet for MCP", is_active=True))
    for eid, code in ((7, "OCB"), (306, "OCB-2"), (8, "MCP20HP")):
        s.add(Equipment(id=eid, equipment_code=code, equipment_name=code, is_active=True))
    s.commit()
    yield s
    s.close()


def _res():
    items = [MajorEquipmentTemplateItem(equipment_id=e, equipment_name=n, template_id=t, template_name=tn)
             for e, n, t, tn in ((7, "OCB-1- x", 7, "Checksheet for OCB"), (306, "OCB-2- x", 642, "Checksheet for OCB"),
                                 (8, "MCP20HP- x", 10, "Checksheet for MCP"))]
    return svc.MajorResolution(status="OK", message=None, equipment_items=items)


def _pkg(*template_ids):
    return FrozenPackage(frozen=True, schedule_family="MAJOR", requirements=tuple(
        FrozenRequirement(requirement_id=i, workflow_stage_type=None, template_id=t, applicability_id=None,
                          is_required=True, is_active=True, minor_inspection_equipment_id=None) for i, t in enumerate(template_ids, 1)))


def _ids(res):
    return [i.template_id for i in res.equipment_items]


def test_visit_frozen_before_the_split_is_not_offered_slot_2(db, monkeypatch):
    monkeypatch.setattr(svc.frozen_work_package, "fetch", lambda v: _pkg(7, 10))
    assert _ids(svc._hide_units_added_after_freeze(db, 1, _res())) == [7, 10]


def test_visit_frozen_after_the_split_gets_both_slots(db, monkeypatch):
    monkeypatch.setattr(svc.frozen_work_package, "fetch", lambda v: _pkg(7, 642, 10))
    assert _ids(svc._hide_units_added_after_freeze(db, 1, _res())) == [7, 642, 10]


def test_a_slot_2_checksheet_already_on_the_visit_stays_visible(db, monkeypatch):
    db.add(ChecksheetHeader(id=1, shed_visit_id=1, template_id=642, locomotive_id=1, section_id=5, status="DRAFT",
                            technician_mobile="9000000000", work_type="TOH", schedule_family="MAJOR", schedule_variant="TOH"))
    db.commit()
    monkeypatch.setattr(svc.frozen_work_package, "fetch", lambda v: _pkg(7, 10))
    assert _ids(svc._hide_units_added_after_freeze(db, 1, _res())) == [7, 642, 10]


def test_unfrozen_visit_and_unrelated_groups_are_unchanged(db, monkeypatch):
    monkeypatch.setattr(svc.frozen_work_package, "fetch", lambda v: UNFROZEN)
    assert _ids(svc._hide_units_added_after_freeze(db, 1, _res())) == [7, 642, 10]
    monkeypatch.setattr(svc.frozen_work_package, "fetch", lambda v: _pkg(10))      # names neither OCB slot
    assert _ids(svc._hide_units_added_after_freeze(db, 1, _res())) == [7, 642, 10]


def test_no_package_call_without_two_units_of_one_checksheet(db, monkeypatch):
    def boom(v):
        raise AssertionError("must not fetch")
    monkeypatch.setattr(svc.frozen_work_package, "fetch", boom)
    res = svc.MajorResolution(status="OK", message=None, equipment_items=[_res().equipment_items[2]])
    assert _ids(svc._hide_units_added_after_freeze(db, 1, res)) == [10]


def test_units_are_paired_by_equipment_code_even_after_templates_are_renamed(db, monkeypatch):
    """Admins renumber template names ("... - 1" / "... - 2"); pairing must not depend on them."""
    items = [MajorEquipmentTemplateItem(equipment_id=e, equipment_name=n, template_id=t, template_name=tn)
             for e, n, t, tn in ((7, "OCB-1", 7, "Checksheet for OCB - 1"), (306, "OCB-2", 642, "Checksheet for OCB - 2"),
                                 (8, "MCP20HP", 10, "Checksheet for MCP"))]
    res = svc.MajorResolution(status="OK", message=None, equipment_items=items)
    monkeypatch.setattr(svc.frozen_work_package, "fetch", lambda v: _pkg(7, 10))
    assert _ids(svc._hide_units_added_after_freeze(db, 1, res)) == [7, 10]
