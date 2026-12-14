"""Locomotive master management (2026-11-19).

rdcms.locomotives is the authoritative locomotive source for BL-DCMS and Operations Dashboard. Create /
edit: active Admin, or an active Supervisor whose section CODE is SHIFT or PPIO. Deactivate /
reactivate / delete: active Admin only. These tests use the REAL permission dependencies (only the
identity of the caller is substituted), an isolated SQLite database, and the OD tables that hold
locomotive history by number (shed_visits, admin_deletion_event) created as plain tables.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import integration as integration_api
from app.api import locomotive as locomotive_api
from app.database.base import Base
from app.database.database import get_db
from app.models.activity_log import ActivityLog
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.minor_inspection_signoff import MinorInspectionSectionSignoff  # noqa: F401
from app.models.section import Section
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.security.dependencies import get_current_user
from app.security.internal_auth import require_internal_api_key

SHIFT, PPIO, M1, PPIO_LOOKALIKE = 18, 30, 9, 31


@pytest.fixture()
def env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    with engine.begin() as c:   # Operations Dashboard tables that reference a locomotive by NUMBER
        c.execute(text("CREATE TABLE shed_visits (id INTEGER PRIMARY KEY, loco_number VARCHAR(20), status VARCHAR(20))"))
        c.execute(text("CREATE TABLE admin_deletion_event (id INTEGER PRIMARY KEY, loco_number TEXT)"))
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    db.add_all([
        Section(id=SHIFT, name="SHIFT", code="SHIFT"),
        Section(id=PPIO, name="PPIO", code="PPIO"),
        Section(id=M1, name="M1-HR", code="M1-HR"),
        # A section DISPLAYED as "PPIO" but whose authoritative code is different - must not qualify.
        Section(id=PPIO_LOOKALIKE, name="PPIO Planning Cell", code="PPC"),
    ])
    db.flush()

    def user(id, emp, role, section_id=None, active=True):
        return User(id=id, employee_id=emp, name=emp, mobile=f"90000000{id:02d}", email=f"{emp.lower()}@x.test",
                    password_hash="x", role=role, is_active=active, section_id=section_id)

    users = {
        "admin": user(1, "ADM", "Admin"),
        "shift": user(2, "SHIFTSUP", "Supervisor", SHIFT),
        "ppio": user(3, "PPIOSUP", "Supervisor", PPIO),
        "m1": user(4, "M1SUP", "Supervisor", M1),
        "tech": user(5, "TECH", "Technician", SHIFT),
        "inactive_shift": user(6, "OLDSHIFT", "Supervisor", SHIFT, active=False),
        "lookalike": user(7, "PPCSUP", "Supervisor", PPIO_LOOKALIKE),
        "inactive_admin": user(8, "OLDADM", "Admin", active=False),
    }
    db.add_all(users.values())
    db.add(Locomotive(id=1, loco_number="30476", loco_model="WAP-7", technology="3_PHASE", is_active=True))     # has history
    db.add(Locomotive(id=2, loco_number="42275", loco_model="WAG9HC", technology="3_PHASE", is_active=True))    # no history
    db.add(Locomotive(id=3, loco_number="22560", loco_model="WAP-4", technology="CONVENTIONAL", is_active=True))  # in shed
    db.flush()
    db.add(ChecksheetTemplate(id=131, template_code="T131", version=1, section_id=M1, technology="3_PHASE",
                              template_name="History template", is_active=True))
    db.flush()
    db.add(ChecksheetHeader(id=7001, locomotive_id=1, section_id=M1, template_id=131, technician_mobile="9000000005",
                            status="APPROVED", work_type="TOH"))
    db.commit()
    with engine.begin() as c:
        c.execute(text("INSERT INTO shed_visits (id, loco_number, status) VALUES (1, '30476', 'CLOSED'), (2, '22560', 'IN_SHED')"))

    who = {"user": users["admin"]}
    app = FastAPI()
    app.include_router(locomotive_api.router)
    app.include_router(integration_api.locomotive_router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: who["user"]
    app.dependency_overrides[require_internal_api_key] = lambda: None
    yield {"client": TestClient(app), "db": db, "users": users, "who": who, "engine": engine}
    db.close()


def _as(env, key):
    env["who"]["user"] = env["users"][key]
    return env["client"]


def _create(client, number="42999", model="WAG9HC", **extra):
    return client.post("/locomotives/", json={"loco_number": number, "loco_model": model, **extra})


def _loco(env, number):
    env["db"].expire_all()
    return env["db"].query(Locomotive).filter_by(loco_number=number).one_or_none()


def _audits(env, action=None):
    env["db"].expire_all()
    q = env["db"].query(ActivityLog).filter(ActivityLog.entity_type == "locomotive")
    return q.filter(ActivityLog.action == action).all() if action else q.all()


# ------------------------------------------------------------------- authorization matrix -----


@pytest.mark.parametrize("who", ["admin", "shift", "ppio"])
def test_authorized_users_can_create_and_edit(env, who):
    client = _as(env, who)
    created = _create(client, "42999", "WAG9HC")
    assert created.status_code == 200, created.text
    body = created.json()
    assert (body["loco_number"], body["loco_model"], body["technology"], body["is_active"]) == ("42999", "WAG9HC", "3_PHASE", True)
    edited = client.put(f"/locomotives/{body['id']}", json={"loco_number": "42998", "loco_model": "WAP-7"})
    assert edited.status_code == 200, edited.text
    assert (edited.json()["loco_number"], edited.json()["loco_model"], edited.json()["technology"]) == ("42998", "WAP-7", "3_PHASE")


@pytest.mark.parametrize("who", ["m1", "tech", "lookalike"])
def test_other_supervisors_technicians_and_name_lookalikes_are_refused(env, who):
    client = _as(env, who)
    assert _create(client).status_code == 403
    assert client.put("/locomotives/2", json={"loco_number": "42275", "loco_model": "WAP-7"}).status_code == 403
    assert client.get("/locomotives/models").status_code == 403
    assert _loco(env, "42999") is None
    assert _loco(env, "42275").loco_model == "WAG9HC"


@pytest.mark.parametrize("who", ["inactive_shift", "inactive_admin"])
def test_inactive_users_are_refused(env, who):
    client = _as(env, who)
    assert _create(client).status_code in (401, 403)
    assert _loco(env, "42999") is None


@pytest.mark.parametrize("who", ["shift", "ppio", "m1", "tech"])
def test_deactivate_reactivate_and_delete_stay_admin_only(env, who):
    client = _as(env, who)
    assert client.post("/locomotives/2/deactivate").status_code == 403
    assert client.post("/locomotives/2/reactivate").status_code == 403
    assert client.delete("/locomotives/2").status_code == 403
    if who in ("shift", "ppio"):   # nor through the edit route
        resp = client.put("/locomotives/2", json={"loco_number": "42275", "loco_model": "WAG9HC", "is_active": False})
        assert resp.status_code == 403
    assert _loco(env, "42275").is_active is True


def test_admin_deactivates_reactivates_and_deletes_an_unused_locomotive(env):
    client = _as(env, "admin")
    assert client.post("/locomotives/2/deactivate").json()["is_active"] is False
    assert client.post("/locomotives/2/reactivate").json()["is_active"] is True
    assert client.delete("/locomotives/2").status_code == 200
    assert _loco(env, "42275") is None
    assert [a.action for a in _audits(env)][-3:] == ["LOCOMOTIVE_UPDATED", "LOCOMOTIVE_UPDATED", "LOCOMOTIVE_REMOVED"]


def test_capabilities_are_reported_by_the_permission_functions(env):
    from app.domain import section_capability as sc

    u = env["users"]
    assert [sc.can_manage_locomotives(u[k]) for k in ("admin", "shift", "ppio", "m1", "tech", "inactive_shift", "lookalike")] == \
        [True, True, True, False, False, False, False]
    assert [sc.can_administer_locomotives(u[k]) for k in ("admin", "shift", "ppio", "inactive_admin")] == [True, False, False, False]


# ------------------------------------------------------------------------ data validation ----


def test_duplicate_numbers_are_refused(env):
    client = _as(env, "shift")
    assert _create(client, "42275").status_code == 400
    assert _create(client, " 42275 ").status_code == 400        # normalized before the check
    assert client.put("/locomotives/2", json={"loco_number": "22560", "loco_model": "WAG9HC"}).status_code in (400, 409)
    assert env["db"].query(Locomotive).filter_by(loco_number="42275").count() == 1


@pytest.mark.parametrize("number", ["", "   ", "42A75", "4227-5", "123", "12345678901"])
def test_invalid_numbers_are_refused(env, number):
    assert _create(_as(env, "admin"), number).status_code in (400, 422)


def test_number_is_normalized(env):
    resp = _create(_as(env, "ppio"), "  42999 ")
    assert resp.status_code == 200 and resp.json()["loco_number"] == "42999"


@pytest.mark.parametrize("model,technology", [("WAP-4", "3_PHASE"), ("WAG9HC", "CONVENTIONAL"), ("WAP-7", "AC")])
def test_model_technology_mismatch_is_refused(env, model, technology):
    resp = _create(_as(env, "shift"), "42999", model, technology=technology)
    assert resp.status_code == 400
    assert "does not match" in resp.json()["detail"]
    assert _loco(env, "42999") is None


@pytest.mark.parametrize("model", ["WAP8", "WAG9", "", "WAG9H", "WAP5AB"])
def test_unsupported_models_are_refused(env, model):
    assert _create(_as(env, "shift"), "42999", model).status_code == 400


@pytest.mark.parametrize("given,stored,technology", [
    ("WAP4", "WAP-4", "CONVENTIONAL"), ("wap-5", "WAP-5", "3_PHASE"), ("WAP7", "WAP-7", "3_PHASE"), ("WAG9HC", "WAG9HC", "3_PHASE"),
])
def test_canonical_models_are_stored_in_bl_spelling(env, given, stored, technology):
    resp = _create(_as(env, "admin"), "42999", given, technology=technology)
    assert resp.status_code == 200, resp.text
    assert (resp.json()["loco_model"], resp.json()["technology"]) == (stored, technology)


def test_model_options_are_the_canonical_pairs(env):
    assert _as(env, "shift").get("/locomotives/models").json() == [
        {"loco_model": "WAG9HC", "technology": "3_PHASE"}, {"loco_model": "WAP-7", "technology": "3_PHASE"},
        {"loco_model": "WAP-5", "technology": "3_PHASE"}, {"loco_model": "WAP-4", "technology": "CONVENTIONAL"}]


# --------------------------------------------------------------------- history protection ----


def test_a_number_with_history_cannot_be_changed_but_its_model_can_be_corrected(env):
    client = _as(env, "shift")
    assert client.put("/locomotives/1", json={"loco_number": "30477", "loco_model": "WAP-7"}).status_code == 409
    fixed = client.put("/locomotives/1", json={"loco_number": "30476", "loco_model": "WAP-5"})
    assert fixed.status_code == 200, fixed.text
    env["db"].expire_all()
    assert env["db"].get(ChecksheetHeader, 7001).locomotive_id == 1      # history still points at the same row


def test_a_locomotive_in_shed_keeps_its_model_and_stays_active(env):
    shift, admin = _as(env, "shift"), None
    assert shift.put("/locomotives/3", json={"loco_number": "22560", "loco_model": "WAP-7"}).status_code == 409
    admin = _as(env, "admin")
    assert admin.post("/locomotives/3/deactivate").status_code == 409
    assert (_loco(env, "22560").loco_model, _loco(env, "22560").is_active) == ("WAP-4", True)


def test_locomotives_with_history_cannot_be_deleted(env):
    client = _as(env, "admin")
    assert client.delete("/locomotives/1").status_code == 409            # checksheet + closed visit
    assert client.delete("/locomotives/3").status_code == 409            # open visit
    with env["engine"].begin() as c:
        c.execute(text("INSERT INTO admin_deletion_event (id, loco_number) VALUES (1, '42275')"))
    assert client.delete("/locomotives/2").status_code == 409            # deletion-ledger history
    assert {_loco(env, n) is not None for n in ("30476", "22560", "42275")} == {True}


def test_an_unchanged_edit_is_not_audited_and_never_reactivates(env):
    admin = _as(env, "admin")
    admin.post("/locomotives/2/deactivate")
    before = len(_audits(env))
    resp = _as(env, "shift").put("/locomotives/2", json={"loco_number": "42275", "loco_model": "WAG9HC"})
    assert resp.status_code == 200 and resp.json()["is_active"] is False
    assert len(_audits(env)) == before


# ------------------------------------------------------------------- search and visibility ----


def test_managers_search_the_whole_master_other_supervisors_stay_scoped(env):
    numbers = lambda c: sorted(l["loco_number"] for l in c.get("/locomotives/").json())
    assert numbers(_as(env, "shift")) == ["22560", "30476", "42275"]
    assert numbers(_as(env, "ppio")) == ["22560", "30476", "42275"]
    assert numbers(_as(env, "m1")) == ["30476"]                          # only locos with M1 checksheets
    inactive = _as(env, "admin").post("/locomotives/2/deactivate").json()
    assert inactive["is_active"] is False
    listed = {l["loco_number"]: l["is_active"] for l in _as(env, "shift").get("/locomotives/").json()}
    assert listed["42275"] is False                                      # status visible to managers


# -------------------------------------------------------------------------------- audit ------


def test_create_and_update_are_audited_with_actor_context(env):
    client = _as(env, "ppio")
    created = _create(client, "42999", "WAG9HC").json()
    client.put(f"/locomotives/{created['id']}", json={"loco_number": "42999", "loco_model": "WAP-7"})
    added, = _audits(env, "LOCOMOTIVE_ADDED")
    updated, = _audits(env, "LOCOMOTIVE_UPDATED")
    assert added.user_id == 3 and added.section_id == PPIO and added.created_at is not None
    assert added.old_value is None and added.new_value["loco_number"] == "42999"
    assert added.activity_metadata["actor_role"] == "Supervisor"
    assert added.activity_metadata["actor_section_code"] == "PPIO"
    assert added.activity_metadata["source_application"] == "BL_DASHBOARD"
    assert updated.old_value["loco_model"] == "WAG9HC" and updated.new_value["loco_model"] == "WAP-7"
    assert "password" not in str(added.activity_metadata).lower() and "token" not in str(added.activity_metadata).lower()


# ---------------------------------------------------------------- Operations Dashboard path ----


def test_operations_dashboard_create_re_verifies_the_actor_in_bl(env):
    client = env["client"]
    ok = client.post("/integration/locomotives", json={
        "loco_number": "42999", "loco_model": "WAG9HC", "technology": "3_PHASE",
        "actor_employee_id": "SHIFTSUP", "source_request_id": "od-req-1"})
    assert ok.status_code == 200, ok.text
    assert ok.json() == {"loco_number": "42999", "loco_model": "WAG9HC", "technology": "3_PHASE", "is_active": True}
    audit, = _audits(env, "LOCOMOTIVE_ADDED")
    assert audit.user_id == 2
    assert audit.activity_metadata["source_application"] == "OPERATIONS_DASHBOARD"
    assert audit.activity_metadata["request_id"] == "od-req-1"
    for actor in ("M1SUP", "TECH", "OLDSHIFT", "PPCSUP", "NOBODY"):
        refused = client.post("/integration/locomotives", json={
            "loco_number": "42998", "loco_model": "WAG9HC", "actor_employee_id": actor})
        assert refused.status_code == 403, actor
    assert _loco(env, "42998") is None
    dup = client.post("/integration/locomotives", json={"loco_number": "42275", "loco_model": "WAG9HC", "actor_employee_id": "ADM"})
    assert dup.status_code == 400
    assert client.get("/integration/locomotives/creatable-models").json()[0] == {"loco_model": "WAG9HC", "technology": "3_PHASE"}
