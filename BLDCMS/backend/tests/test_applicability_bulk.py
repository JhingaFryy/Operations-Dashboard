"""One applicability configuration per (template, schedule family, workflow stage).

The Dashboard saves all Minor schedule variants (IA, IA0, IB, IC, IC0) of a template together. Storage
is unchanged - one checksheet_template_applicability row per variant - so these tests pin that the bulk
save creates / reactivates / updates / deactivates rows IN PLACE (ids preserved, nothing deleted), in
one transaction, with explicit confirmation for removals and for open visits whose work is not frozen,
and that resolution, frozen packages and history are untouched.

Built on test_admin_customization's production-shaped fixture (template 340 is a source-generated Minor
performa with checkpoints on specific schedules, 179/180 a TB/TA pair).
"""

import pytest
from sqlalchemy import text

from app.models.activity_log import ActivityLog
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability as App
from app.models.minor_inspection import MinorInspectionCheckpoint, MinorInspectionCheckpointSchedule
from app.services.checksheet_template_applicability_service import resolve_applicable_templates
from tests.test_admin_customization import ANSWERED_SHEET, MINOR, TB, VARIANTS, _as, _code, _minor_draft, _ok, env  # noqa: F401

URL = "/admin/checksheet-applicability"
SI = "SCHEDULE_INSPECTION"


def _config(client, template_id=MINOR, stage=SI):
    return _ok(client.get(f"{URL}/config", params={"template_id": template_id, "workflow_stage_type": stage}))


def _bulk(client, variants, *, template_id=MINOR, stage=SI, required=True, signature=None, **flags):
    return client.post(f"{URL}/bulk", json={
        "template_id": template_id, "schedule_family": "MINOR", "workflow_stage_type": stage,
        "schedule_variants": variants, "is_required": required, "expected_signature": signature, **flags})


def _rows(env, template_id=MINOR, stage=SI):
    env["db"].expire_all()
    return {r.schedule_variant: (r.id, r.is_required, r.is_active)
            for r in env["db"].query(App).filter_by(template_id=template_id, workflow_stage_type=stage)}


def _audits(env):
    env["db"].expire_all()
    return env["db"].query(ActivityLog).filter(ActivityLog.entity_type == "checksheet_template_applicability").all()


@pytest.fixture()
def od_tables(env):
    """Operations Dashboard's visit tables (same rdcms database in production)."""
    db = env["db"]
    db.execute(text("CREATE TABLE shed_visits (id INTEGER PRIMARY KEY, loco_number VARCHAR(20), status VARCHAR(20), "
                    "schedule_family VARCHAR(20), schedule_variant VARCHAR(20))"))
    db.execute(text("CREATE TABLE shed_visit_checksheet_packages (id INTEGER PRIMARY KEY, shed_visit_id INTEGER)"))
    db.commit()
    return db


# ---------------------------------------------------------------------- loading and grouping ---


def test_config_returns_every_variant_row_and_a_signature(env):
    cfg = _config(_as(env, "Admin"))
    assert [m["schedule_variant"] for m in cfg["mappings"]] == list(VARIANTS)
    assert all(m["is_active"] and m["is_required"] for m in cfg["mappings"])
    assert len(cfg["signature"]) == 24


def test_dry_run_reports_the_plan_and_changes_nothing(env):
    client = _as(env, "Admin")
    before = _rows(env)
    plan = _ok(_bulk(client, ["IA", "IB"], dry_run=True))
    assert plan["applied"] is False
    assert {c["schedule_variant"]: c["action"] for c in plan["changes"]} == {
        "IA": "UNCHANGED", "IA0": "DEACTIVATE", "IB": "UNCHANGED", "IC": "DEACTIVATE", "IC0": "DEACTIVATE"}
    assert plan["removals_needing_confirmation"] == ["IA0", "IC", "IC0"]
    assert _rows(env) == before and _audits(env) == []


# --------------------------------------------------------------------------- saving -------------


def test_removing_variants_needs_confirmation_then_deactivates_in_place(env):
    client = _as(env, "Admin")
    before = _rows(env)
    assert _code(_bulk(client, ["IA", "IB"]), 409) == "REMOVAL_NOT_CONFIRMED"
    assert _rows(env) == before
    saved = _ok(_bulk(client, ["IA", "IB"], confirm_deactivate_removed=True))
    after = _rows(env)
    assert {v: after[v][0] for v in after} == {v: before[v][0] for v in before}        # ids preserved
    assert {v: after[v][2] for v in after} == {"IA": True, "IA0": False, "IB": True, "IC": False, "IC0": False}
    assert len(after) == 5                                                               # nothing deleted
    assert saved["applied"] is True and saved["signature"] == _config(client)["signature"]
    audits = _audits(env)
    assert sorted(a.activity_metadata["bulk_action"] for a in audits) == ["DEACTIVATE"] * 3
    assert len({a.activity_metadata["bulk_batch_id"] for a in audits}) == 1
    assert all(a.old_value == {"is_required": True, "is_active": True} for a in audits)


def test_reselecting_reactivates_the_same_rows_and_repeats_are_idempotent(env):
    client = _as(env, "Admin")
    ids = {v: r[0] for v, r in _rows(env).items()}
    _ok(_bulk(client, ["IA"], confirm_deactivate_removed=True))
    again = _ok(_bulk(client, list(VARIANTS)))
    assert {c["schedule_variant"]: c["action"] for c in again["changes"]} == {
        "IA": "UNCHANGED", "IA0": "REACTIVATE", "IB": "REACTIVATE", "IC": "REACTIVATE", "IC0": "REACTIVATE"}
    assert {v: r[0] for v, r in _rows(env).items()} == ids
    n = len(_audits(env))
    repeat = _ok(_bulk(client, list(VARIANTS)))
    assert all(c["action"] == "UNCHANGED" for c in repeat["changes"])
    assert len(_audits(env)) == n and len(_rows(env)) == 5                               # no duplicates, no noise


def test_required_flag_is_applied_to_every_selected_variant(env):
    client = _as(env, "Admin")
    saved = _ok(_bulk(client, list(VARIANTS), required=False))
    assert all(c["action"] == "UPDATE" for c in saved["changes"])
    assert {r[1] for r in _rows(env).values()} == {False}


def test_new_variants_are_created_for_a_group_that_lacks_them(env):
    client = _as(env, "Admin")
    db = env["db"]
    db.query(App).filter_by(template_id=MINOR, schedule_variant="IC0").delete()        # a 4-variant group
    db.commit()
    saved = _ok(_bulk(client, list(VARIANTS)))
    assert [c["action"] for c in saved["changes"] if c["schedule_variant"] == "IC0"] == ["CREATE"]
    assert _rows(env)["IC0"][2] is True and len(_rows(env)) == 5


def test_variant_specific_differences_are_preserved_until_the_admin_changes_them(env):
    client = _as(env, "Admin")
    _ok(_bulk(client, ["IA0", "IC", "IC0"], confirm_deactivate_removed=True))           # like production template 388
    cfg = _config(client)
    assert {m["schedule_variant"]: m["is_active"] for m in cfg["mappings"]} == {
        "IA": False, "IA0": True, "IB": False, "IC": True, "IC0": True}


# ------------------------------------------------------------------------- refusals ------------


def test_concurrent_edit_is_detected_by_signature(env):
    client = _as(env, "Admin")
    signature = _config(client)["signature"]
    _ok(_bulk(client, list(VARIANTS), required=False))                                   # someone else saves
    assert _code(_bulk(client, ["IA"], signature=signature, confirm_deactivate_removed=True), 409) == "APPLICABILITY_CHANGED"
    assert all(r[2] for r in _rows(env).values())


@pytest.mark.parametrize("variants,stage,code", [
    (["IA", "IX"], SI, 400), (["IOH"], SI, 400), (["IA"], "TEST_BEFORE", 400), ([], SI, 409),
])
def test_invalid_combinations_are_rejected(env, variants, stage, code):
    before = _rows(env)
    resp = _bulk(_as(env, "Admin"), variants, stage=stage)
    assert resp.status_code == code, resp.text
    assert _rows(env) == before


def test_empty_selection_without_existing_rows_is_refused(env):
    assert _code(_bulk(_as(env, "Admin"), [], template_id=TB, stage="TEST_AFTER"), 400) == "NO_VARIANT_SELECTED"


def test_archived_templates_are_refused(env):
    client, draft = _minor_draft(env)
    _ok(client.post(f"/templates/{draft['id']}/archive"))
    assert _code(_bulk(client, ["IA"], template_id=draft["id"]), 409) == "TEMPLATE_ARCHIVED"


@pytest.mark.parametrize("role", ["Supervisor", "Technician"])
def test_non_admins_cannot_read_or_change_configuration(env, role):
    client = _as(env, role)
    assert client.get(f"{URL}/config", params={"template_id": MINOR, "workflow_stage_type": SI}).status_code == 403
    assert _bulk(client, ["IA"]).status_code == 403
    assert all(r[2] for r in _rows(env).values())


def test_review_reports_a_variant_without_checkpoints_and_changes_nothing(env):
    """Production template 388's shape: IA has no checkpoint. Review must say so (not only the save)."""
    client = _as(env, "Admin")
    _ok(_bulk(client, ["IA0", "IB", "IC", "IC0"], confirm_deactivate_removed=True))
    db = env["db"]
    cps = [cp.id for cp in db.query(MinorInspectionCheckpoint).filter_by(template_id=MINOR)]
    db.query(MinorInspectionCheckpointSchedule).filter(MinorInspectionCheckpointSchedule.checkpoint_id.in_(cps),
                                                        MinorInspectionCheckpointSchedule.schedule_variant == "IA").delete()
    db.commit()
    before = _rows(env)
    plan = _ok(_bulk(client, list(VARIANTS), dry_run=True))
    assert plan["problems"] and plan["problems"][0].startswith("IA:")
    ok = _ok(_bulk(client, ["IA0", "IB", "IC", "IC0"], required=False, dry_run=True))
    assert ok["problems"] == []
    assert _rows(env) == before


def test_a_failing_safety_check_rolls_back_the_whole_save(env):
    """IA loses all its checkpoints; re-enabling IA together with a required-flag change must fail as a
    whole (empty Minor requirement) and leave every row exactly as it was."""
    client = _as(env, "Admin")
    _ok(_bulk(client, ["IA0", "IB", "IC", "IC0"], confirm_deactivate_removed=True))
    db = env["db"]
    cps = [cp.id for cp in db.query(MinorInspectionCheckpoint).filter_by(template_id=MINOR)]
    db.query(MinorInspectionCheckpointSchedule).filter(MinorInspectionCheckpointSchedule.checkpoint_id.in_(cps),
                                                        MinorInspectionCheckpointSchedule.schedule_variant == "IA").delete()
    db.commit()
    before = _rows(env)
    assert _code(_bulk(client, list(VARIANTS), required=False), 409) == "EMPTY_MINOR_REQUIREMENT"
    assert _rows(env) == before


# --------------------------------------------------------------- open visits and history ---------


def test_open_visits_without_a_frozen_package_need_acknowledgement(env, od_tables):
    db = od_tables
    db.execute(text("INSERT INTO shed_visits VALUES (1,'30001','IN_SHED','MINOR','IC'), (2,'30001','READY','MINOR','IC'), "
                    "(3,'30001','CLOSED','MINOR','IC'), (4,'30001','IN_SHED','MINOR','IA')"))
    db.execute(text("INSERT INTO shed_visit_checksheet_packages VALUES (1, 2)"))        # visit 2 is frozen
    db.commit()
    client = _as(env, "Admin")
    plan = _ok(_bulk(client, ["IA", "IA0", "IB", "IC0"], dry_run=True))
    assert plan["open_visits"] == {"affected_variants": ["IC"], "frozen_open_visits": 1, "unfrozen_open_visits": 1}
    assert _code(_bulk(client, ["IA", "IA0", "IB", "IC0"], confirm_deactivate_removed=True), 409) == "OPEN_VISITS_AFFECTED"
    assert _rows(env)["IC"][2] is True
    _ok(_bulk(client, ["IA", "IA0", "IB", "IC0"], confirm_deactivate_removed=True, acknowledge_open_visits=True))
    assert _rows(env)["IC"][2] is False


def test_no_change_means_no_open_visit_question(env, od_tables):
    od_tables.execute(text("INSERT INTO shed_visits VALUES (1,'30001','IN_SHED','MINOR','IA')"))
    od_tables.commit()
    plan = _ok(_bulk(_as(env, "Admin"), list(VARIANTS), dry_run=True))
    assert plan["open_visits"]["unfrozen_open_visits"] == 0 and plan["open_visits"]["affected_variants"] == []


def test_history_and_resolution(env):
    db = env["db"]
    sheet = db.get(ChecksheetHeader, ANSWERED_SHEET)
    snapshot = (sheet.status, sheet.template_id, sheet.pdf_path)
    before = {v: [r.template_id for r in resolve_applicable_templates(db, technology="3_PHASE", schedule_family="MINOR",
                                                                       schedule_variant=v, workflow_stage_type=SI)] for v in VARIANTS}
    _ok(_bulk(_as(env, "Admin"), list(VARIANTS)))                                        # same state: same answers
    after = {v: [r.template_id for r in resolve_applicable_templates(db, technology="3_PHASE", schedule_family="MINOR",
                                                                      schedule_variant=v, workflow_stage_type=SI)] for v in VARIANTS}
    assert after == before and all(MINOR in t for t in after.values())
    _ok(_bulk(_as(env, "Admin"), ["IA", "IA0", "IB", "IC0"], confirm_deactivate_removed=True))
    ic = [r.template_id for r in resolve_applicable_templates(db, technology="3_PHASE", schedule_family="MINOR",
                                                               schedule_variant="IC", workflow_stage_type=SI)]
    assert MINOR not in ic
    db.expire_all()
    sheet = db.get(ChecksheetHeader, ANSWERED_SHEET)
    assert (sheet.status, sheet.template_id, sheet.pdf_path) == snapshot
    assert env["pdf"].read_bytes() == b"%PDF-1.4 signed bytes"


def test_tb_ta_section_templates_keep_working(env):
    client = _as(env, "Admin")
    cfg = _config(client, template_id=TB, stage="TEST_BEFORE")
    assert len(cfg["mappings"]) == 5
    saved = _ok(_bulk(client, list(VARIANTS), template_id=TB, stage="TEST_BEFORE", signature=cfg["signature"]))
    assert all(c["action"] == "UNCHANGED" for c in saved["changes"])


# ------------------------------------------------------------------------- drafts --------------


def test_a_draft_can_configure_applicability_but_still_cannot_publish_empty(env):
    client, draft = _minor_draft(env)
    saved = _ok(_bulk(client, ["IA", "IB", "IC"], template_id=draft["id"]))            # no checkpoints yet: allowed
    assert [c["action"] for c in saved["changes"] if c["action"] != "UNCHANGED"] == ["CREATE"] * 3
    assert {m["schedule_variant"] for m in _config(client, template_id=draft["id"])["mappings"]} == {"IA", "IB", "IC"}
    resp = client.post(f"/templates/{draft['id']}/publish")
    assert resp.status_code == 409, resp.text                                            # publishing still validates
