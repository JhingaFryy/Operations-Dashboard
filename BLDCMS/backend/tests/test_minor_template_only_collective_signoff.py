"""M2-HR Marker Light (template 322) correction: a Minor Schedule Inspection checksheet is collectively signed on a
section sign-off visit even when its equipment was added through template applicability (no Minor equipment id)."""

from types import SimpleNamespace

import pytest

from app.services import checksheet_service as cs
from app.services import minor_inspection_signoff_service as signoff


def _h(**kw):
    base = dict(schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="SCHEDULE_INSPECTION",
                minor_inspection_equipment_id=None, shed_visit_id=1)
    return SimpleNamespace(**{**base, **kw})


@pytest.mark.parametrize("header, section_visit, expected", [
    (_h(), True, True),                                                        # template-only Minor inspection: collective
    (_h(), False, False),                                                      # legacy visit: per-checksheet DSC, unchanged
    (_h(minor_inspection_equipment_id=7), True, True),                         # Minor equipment: unchanged
    (_h(workflow_stage_type="TEST_BEFORE"), True, False),                      # Test Before keeps its own signing
    (_h(workflow_stage_type="TEST_AFTER"), True, False),                       # Test After keeps its own signing
    (_h(schedule_family="MAJOR", schedule_variant="TOH", workflow_stage_type=None), True, True),   # Major: unchanged
    (_h(schedule_family=None, schedule_variant=None, workflow_stage_type=None, shed_visit_id=None), True, False),
])
def test_signing_classification(monkeypatch, header, section_visit, expected):
    monkeypatch.setattr(signoff, "is_section_signoff_visit", lambda db, visit_id: section_visit and visit_id is not None)
    assert cs.is_section_signoff_minor(None, header) is expected
