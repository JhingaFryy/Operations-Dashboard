"""Model-scoped fields are DROPPED, never allowed to block a checksheet (incident 2026-11-06).

Production: POST /checksheet/ -> 400 FIELD_NOT_IN_LOCO_MODEL_SCOPE, 71 times from 2026-10-18. The
Android app requests a template without the locomotive's model, receives every field and seeds each
with "" - so every Conventional "Electric Testing" (template 511: 279 fields, 8 WAG5-only) create
for the all-WAP-4 Conventional fleet carried the 8 WAG5 field ids and was refused outright. The same
was latent for 3PH-BOGIE-TBTA (474: 33 fields for WAP7/WAG9/WAG9H/WAG9HC) and the first WAP-5.

These tests drive the REAL create_checksheet / update_checksheet. Only the Operations Dashboard
boundary (active visits, frozen package, stage callbacks) is stubbed.
"""
import logging

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.base import Base
from app.models import minor_inspection_signoff  # noqa: F401 - registers the signoff-mode table
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_value import ChecksheetValue
from app.models.locomotive import Locomotive
from app.models.section import Section
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401 - mapper registration
from app.services import checksheet_service

CONV = 511                     # CONV-ELEC-TBTA, as in production
BOGIE = 474                    # 3PH-BOGIE-TBTA, as in production
CONV_TOTAL, CONV_WAG5 = 279, 8
BOGIE_TOTAL, BOGIE_SCOPED = 52, 33
WAG_FAMILY = ["WAP7", "WAG9", "WAG9H", "WAG9HC"]
TRIPWIRE = "TRIPWIRE-ANSWER-7c1e"   # an "answer" that must never reach a log line

LOCOS = {  # id: (number, stored model as production writes it, technology)
    1: ("22542", "WAP-4", "CONVENTIONAL"),
    2: ("30001", "WAP-5", "3_PHASE"),
    3: ("39018", "WAP-7", "3_PHASE"),
    4: ("44432", "WAG9HC", "3_PHASE"),
}
VISIT_FOR_LOCO = {1: 137, 2: 201, 3: 202, 4: 203}


def _fields(template_id, total, scoped, scope, first_id):
    """`total` fields, of which the LAST `scoped` are model-scoped (first of them a group heading).
    Applicable non-group fields alternate required / optional; scoped ones are required too - a
    scoped REQUIRED field must not block a locomotive it does not apply to."""
    out = []
    for i in range(total):
        fid = first_id + i
        is_scoped = i >= total - scoped
        is_group = is_scoped and i == total - scoped
        out.append(TemplateField(
            id=fid, template_id=template_id, field_key=f"f{fid}", field_label=f"Check {fid}",
            field_type="group" if is_group else "select", options=None if is_group else "OK, Not OK",
            display_order=i + 1, required=(not is_group) and (is_scoped or i % 2 == 0),
            is_active=True, is_deleted=False, page_number=1, loco_models=list(scope) if is_scoped else None,
        ))
    return out


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def world(db, monkeypatch):
    from datetime import datetime, timezone

    from app.schemas.shed_visit import ActiveShedVisitResponse
    from app.services import frozen_work_package, shed_visit_service

    db.add(Section(id=18, name="SHIFT"))
    for lid, (num, model, tech) in LOCOS.items():
        db.add(Locomotive(id=lid, loco_number=num, loco_model=model, technology=tech, is_active=True))
    db.add(ChecksheetTemplate(id=CONV, template_code="CONV-ELEC-TBTA", version=1, equipment_id=None,
                              section_id=18, technology="CONVENTIONAL", template_name="Electric Testing",
                              is_active=True))
    db.add(ChecksheetTemplate(id=BOGIE, template_code="3PH-BOGIE-TBTA", version=1, equipment_id=None,
                              section_id=18, technology="3_PHASE", template_name="Bogie & Under Frame",
                              is_active=True))
    db.add(ChecksheetTemplate(id=999, template_code="OTHER", version=1, equipment_id=None,
                              section_id=18, technology="CONVENTIONAL", template_name="Other", is_active=True))
    db.add(User(id=1, employee_id="T1", name="Tech", mobile="9000000001", email=None,
                password_hash="x", role="Technician", is_active=True, section_id=18))
    db.commit()
    db.add_all(_fields(CONV, CONV_TOTAL, CONV_WAG5, ["WAG5"], 10000))
    db.add_all(_fields(BOGIE, BOGIE_TOTAL, BOGIE_SCOPED, WAG_FAMILY, 20000))
    db.add(TemplateField(id=90000, template_id=999, field_key="x", field_label="Foreign", field_type="text",
                         display_order=1, required=False, is_active=True, is_deleted=False, page_number=1))
    db.commit()

    visits = [ActiveShedVisitResponse(
        shed_visit_id=VISIT_FOR_LOCO[lid], loco_number=num, schedule_family="MINOR", schedule_variant="IA",
        status="IN_SHED", arrival_at=datetime.now(timezone.utc), locomotive_type=model, technology=tech)
        for lid, (num, model, tech) in LOCOS.items()]
    monkeypatch.setattr(checksheet_service, "list_active_shed_visits", lambda db_, schedule_family=None: visits)
    monkeypatch.setattr(shed_visit_service, "list_active_shed_visits", lambda db_, schedule_family=None: visits)
    monkeypatch.setattr(checksheet_service, "record_stage_started", lambda *a, **k: None)
    monkeypatch.setattr(checksheet_service, "reconcile_shed_visit", lambda *a, **k: None)
    package = frozen_work_package.FrozenPackage(
        frozen=True, configuration_complete=True,
        requirements=tuple(frozen_work_package.FrozenRequirement(n, stage, tpl, None, True, True, None)
                           for n, (stage, tpl) in enumerate(
                               [(s, t) for s in ("TEST_BEFORE", "TEST_AFTER") for t in (CONV, BOGIE)], start=1)),
    )
    monkeypatch.setattr(frozen_work_package, "fetch", lambda visit_id: package)
    return db, db.get(User, 1), package


def _scoped_ids(db, template_id):
    return {f.id for f in db.query(TemplateField).filter_by(template_id=template_id)
            if f.loco_models is not None}


def _android_payload(db, template_id, loco_id, *, status="SUBMITTED", scoped_value="", omit=()):
    """Exactly what every deployed Android build sends: EVERY field id it received, the applicable
    ones answered, the never-touched ones seeded with "" (FormStateManager.initialize)."""
    from app.schemas.checksheet_header import ChecksheetHeaderCreate

    scoped = _scoped_ids(db, template_id)
    values = []
    for f in db.query(TemplateField).filter_by(template_id=template_id).order_by(TemplateField.id):
        if f.id in omit:
            continue
        values.append({"field_id": f.id, "value": scoped_value if f.id in scoped else ("" if f.field_type == "group" else "OK")})
    return ChecksheetHeaderCreate(
        locomotive_id=loco_id, section_id=18, equipment_id=None, template_id=template_id, work_type="IA",
        status=status, shed_visit_id=VISIT_FOR_LOCO[loco_id], schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_BEFORE", values=values,
    )


def _stored(db, checksheet_id):
    return {v.field_id: v.field_value for v in db.query(ChecksheetValue).filter_by(checksheet_id=checksheet_id)}


# =============================================================================================
# 1 + 6. The incident: template 511, WAP-4, all 279 ids.
# =============================================================================================


@pytest.mark.parametrize("status", ["DRAFT", "SUBMITTED"])
def test_wap4_conventional_electric_testing_is_created_and_the_8_wag5_values_dropped(world, status):
    db, user, _ = world
    payload = _android_payload(db, CONV, 1, status=status)
    assert len(payload.values) == CONV_TOTAL, "the test must send what production sent: all 279 ids"

    result = checksheet_service.create_checksheet(db, payload, user)

    assert result["status"] == status
    stored = _stored(db, result["id"])
    scoped = _scoped_ids(db, CONV)
    assert len(scoped) == CONV_WAG5
    assert not scoped & stored.keys(), "no WAG5-only value may be persisted for a WAP-4"
    assert len(stored) == CONV_TOTAL - CONV_WAG5, "every applicable answer is preserved"
    assert all(stored[fid] in ("OK", "") for fid in stored)


def test_a_typed_value_in_a_wag5_row_is_dropped_too_not_refused(world):
    """Older apps RENDER these rows, so a technician may have typed into them."""
    db, user, _ = world
    result = checksheet_service.create_checksheet(db, _android_payload(db, CONV, 1, scoped_value="OK"), user)
    assert not _scoped_ids(db, CONV) & _stored(db, result["id"]).keys()


# =============================================================================================
# 2. Foreign-template fields are still refused - and nothing is written.
# =============================================================================================


def test_a_foreign_template_field_is_still_refused_with_no_partial_write(world):
    from app.schemas.checksheet_header import ChecksheetFieldValue

    db, user, _ = world
    payload = _android_payload(db, CONV, 1)
    payload.values.append(ChecksheetFieldValue(field_id=90000, value="x"))
    with pytest.raises(HTTPException) as exc:
        checksheet_service.create_checksheet(db, payload, user)
    assert exc.value.status_code == 400
    assert exc.value.detail["code"] == "FIELD_NOT_IN_TEMPLATE"
    assert exc.value.detail["field_ids"] == [90000]
    assert db.query(ChecksheetHeader).count() == 0
    assert db.query(ChecksheetValue).count() == 0


# =============================================================================================
# 3 + 4. Template 474 across the 3-Phase fleet.
# =============================================================================================


def test_wap5_bogie_with_all_fields_succeeds_and_the_33_scoped_values_are_dropped(world):
    db, user, _ = world
    result = checksheet_service.create_checksheet(db, _android_payload(db, BOGIE, 2), user)
    stored = _stored(db, result["id"])
    assert len(_scoped_ids(db, BOGIE)) == BOGIE_SCOPED
    assert not _scoped_ids(db, BOGIE) & stored.keys()
    assert len(stored) == BOGIE_TOTAL - BOGIE_SCOPED


@pytest.mark.parametrize("loco_id", [3, 4], ids=["WAP-7", "WAG9HC"])
def test_wap7_and_wag9hc_keep_every_bogie_answer_including_the_scoped_ones(world, loco_id):
    db, user, _ = world
    result = checksheet_service.create_checksheet(db, _android_payload(db, BOGIE, loco_id, scoped_value="OK"), user)
    stored = _stored(db, result["id"])
    assert len(stored) == BOGIE_TOTAL, "nothing may be dropped for a model the rows apply to"
    assert all(stored[fid] == "OK" for fid in _scoped_ids(db, BOGIE))


def test_wap7_still_must_answer_the_scoped_required_rows(world):
    """Dropping is for NON-applicable rows only. For a WAP-7 the scoped rows are real work."""
    db, user, _ = world
    with pytest.raises(HTTPException) as exc:
        checksheet_service.create_checksheet(db, _android_payload(db, BOGIE, 3, scoped_value=""), user)
    assert exc.value.status_code == 400 and "Missing required field values" in str(exc.value.detail)
    assert db.query(ChecksheetHeader).count() == 0


# =============================================================================================
# 5. Required-field validation for APPLICABLE fields is not weakened.
# =============================================================================================


def test_a_missing_applicable_required_answer_still_blocks_submit(world):
    db, user, _ = world
    required_applicable = next(f.id for f in db.query(TemplateField).filter_by(template_id=CONV, required=True)
                               if f.loco_models is None and f.field_type != "group")
    with pytest.raises(HTTPException) as exc:
        checksheet_service.create_checksheet(db, _android_payload(db, CONV, 1, omit={required_applicable}), user)
    assert exc.value.status_code == 400 and "Missing required field values" in str(exc.value.detail)
    assert db.query(ChecksheetHeader).count() == 0, "a refused create writes nothing"


def test_a_present_model_outside_the_scope_list_has_its_scoped_values_dropped(world):
    """A real but unlisted model (WAG12) is not a WAG5: the WAG5-only rows are dropped, never stored."""
    from app.models.minor_inspection import canonical_loco_model

    db, user, _ = world
    assert canonical_loco_model("WAG12") == "WAG12", "precondition: a resolvable model"
    db.get(Locomotive, 1).loco_model = "WAG12"
    db.commit()
    result = checksheet_service.create_checksheet(db, _android_payload(db, CONV, 1, scoped_value="OK"), user)
    stored = _stored(db, result["id"])
    assert not _scoped_ids(db, CONV) & stored.keys()
    assert len(stored) == 271


@pytest.mark.parametrize("model", ["", "   "], ids=["empty-model", "blank-model"])
def test_a_missing_model_is_never_guessed_values_are_refused_not_dropped(world, model, caplog):
    """No model on the locomotive row: nothing is dropped and nothing is stored - the pre-fix
    refusal stands, and the gap is logged (ids only). (loco_model is NOT NULL in the schema, so a
    blank string is the real-world missing case.)"""
    import logging
    from app.models.minor_inspection import canonical_loco_model

    db, user, _ = world
    assert canonical_loco_model(model) is None, "precondition: an unresolvable model"
    db.get(Locomotive, 1).loco_model = model
    db.commit()
    with caplog.at_level(logging.WARNING, logger="app.checksheet"):
        with pytest.raises(HTTPException) as exc:
            checksheet_service.create_checksheet(db, _android_payload(db, CONV, 1, scoped_value="TRIPWIRE"), user)
    assert exc.value.status_code == 400
    assert exc.value.detail["code"] == "FIELD_NOT_IN_LOCO_MODEL_SCOPE"
    assert sorted(exc.value.detail["field_ids"]) == sorted(_scoped_ids(db, CONV))
    assert db.query(ChecksheetHeader).count() == 0, "a refused create writes nothing"
    assert "CHECKSHEET_LOCO_MODEL_UNKNOWN" in caplog.text and "TRIPWIRE" not in caplog.text


# =============================================================================================
# 7 + 8. The update path applies the same rule; nothing invalid is ever persisted.
# =============================================================================================


def test_update_drops_the_same_values_and_keeps_the_rest(world):
    from app.schemas.checksheet_header import ChecksheetHeaderUpdate

    db, user, _ = world
    created = checksheet_service.create_checksheet(db, _android_payload(db, CONV, 1, status="DRAFT"), user)
    full = _android_payload(db, CONV, 1, scoped_value="OK").values
    checksheet_service.update_checksheet(db, created["id"], ChecksheetHeaderUpdate(values=full), user)

    stored = _stored(db, created["id"])
    assert not _scoped_ids(db, CONV) & stored.keys()
    assert len(stored) == CONV_TOTAL - CONV_WAG5


def test_update_still_refuses_a_foreign_field_and_leaves_existing_answers_untouched(world):
    from app.schemas.checksheet_header import ChecksheetFieldValue, ChecksheetHeaderUpdate

    db, user, _ = world
    created = checksheet_service.create_checksheet(db, _android_payload(db, CONV, 1, status="DRAFT"), user)
    before = _stored(db, created["id"])
    bad = _android_payload(db, CONV, 1).values + [ChecksheetFieldValue(field_id=90000, value="x")]
    with pytest.raises(HTTPException) as exc:
        checksheet_service.update_checksheet(db, created["id"], ChecksheetHeaderUpdate(values=bad), user)
    assert exc.value.detail["code"] == "FIELD_NOT_IN_TEMPLATE"
    db.expire_all()
    assert _stored(db, created["id"]) == before, "a refused update must not delete or rewrite answers"


def test_no_out_of_scope_value_exists_anywhere_after_a_mixed_session(world):
    db, user, _ = world
    checksheet_service.create_checksheet(db, _android_payload(db, CONV, 1, scoped_value="OK"), user)
    checksheet_service.create_checksheet(db, _android_payload(db, BOGIE, 2, scoped_value="OK"), user)
    checksheet_service.create_checksheet(db, _android_payload(db, BOGIE, 3, scoped_value="OK"), user)
    conv_scoped = _scoped_ids(db, CONV)
    bogie_scoped = _scoped_ids(db, BOGIE)
    rows = db.query(ChecksheetValue.field_id, ChecksheetHeader.locomotive_id).join(
        ChecksheetHeader, ChecksheetHeader.id == ChecksheetValue.checksheet_id).all()
    assert not [r for r in rows if r.field_id in conv_scoped], "no WAG5-only value anywhere"
    assert not [r for r in rows if r.field_id in bogie_scoped and r.locomotive_id == 2], "none for the WAP-5"
    assert [r for r in rows if r.field_id in bogie_scoped and r.locomotive_id == 3], "the WAP-7 keeps its own"


# =============================================================================================
# 9. Logging: ids and counts yes; answer values and secrets never.
# =============================================================================================


def test_the_drop_is_logged_with_ids_and_count_and_never_the_answer(world, caplog):
    db, user, _ = world
    caplog.set_level(logging.WARNING)
    checksheet_service.create_checksheet(db, _android_payload(db, CONV, 1, scoped_value=TRIPWIRE), user)

    drops = [r for r in caplog.records if getattr(r, "action", "") == "CHECKSHEET_VALUES_OUT_OF_MODEL_SCOPE_DROPPED"]
    assert len(drops) == 1
    rec = drops[0]
    assert rec.dropped_count == CONV_WAG5
    assert rec.dropped_field_ids == sorted(_scoped_ids(db, CONV))
    assert rec.template_id == CONV and rec.loco_model == "WAP-4" and rec.operation == "create"
    everything = "\n".join(r.getMessage() + " " + str(vars(r)) for r in caplog.records)
    assert TRIPWIRE not in everything, "an answer value reached the log"


def test_nothing_is_logged_when_nothing_is_dropped(world, caplog):
    db, user, _ = world
    caplog.set_level(logging.WARNING)
    checksheet_service.create_checksheet(db, _android_payload(db, BOGIE, 4, scoped_value="OK"), user)
    assert not [r for r in caplog.records if getattr(r, "action", "") == "CHECKSHEET_VALUES_OUT_OF_MODEL_SCOPE_DROPPED"]


# =============================================================================================
# 11. The frozen work package is only read, never changed, and still gates creation.
# =============================================================================================


def test_the_frozen_package_is_untouched_and_still_refuses_unpinned_work(world, monkeypatch):
    from app.services import frozen_work_package

    db, user, package = world
    snapshot = repr(package)
    checksheet_service.create_checksheet(db, _android_payload(db, CONV, 1), user)
    assert repr(package) == snapshot

    empty = frozen_work_package.FrozenPackage(frozen=True, configuration_complete=True, requirements=())
    monkeypatch.setattr(frozen_work_package, "fetch", lambda visit_id: empty)
    with pytest.raises(HTTPException):
        checksheet_service.create_checksheet(db, _android_payload(db, BOGIE, 2), user)
