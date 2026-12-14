"""rdcms `locomotives` is Operations Dashboard's authoritative locomotive source (2026-11-19).

Production incident: locomotive 42275 (WAG9HC, 3_PHASE, active in BL-DCMS) could not be shed in -
OD searched and validated locomotives against Loco Master, which mirrors only eLocos' BLEE-owned
list, and 42275 is in neither. These tests pin the new data path (search, Shed In validation and
work-package identity read rdcms) and that every existing Shed In safeguard still applies. Rows are
inserted straight into the rdcms table here, NOT through the Loco Master mock, to prove Loco Master
registration is no longer needed.
"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.exc import OperationalError

from app.db import models
from tests.conftest import ensure_section, make_movement_supervisor_headers

SHIFT, M1 = 18, 9


def _rdcms_loco(db, number, model="WAG9HC", technology="3_PHASE", active=True):
    db.add(models.Locomotive(loco_number=number, loco_model=model, technology=technology, is_active=active))
    db.commit()


def _payload(loco, family="MINOR", variant="IA", **extra):
    body = {
        "loco_number": loco,
        "schedule_family": family,
        "schedule_variant": variant,
        "arrival_condition": "WORKING",
        "arrival_at": (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
        "log_book_bookings": [],
    }
    body.update(extra)
    return body


@pytest.fixture()
def env(db_session, mock_loco_client, mock_bldcms_client):
    ensure_section(db_session, id=SHIFT, code="SHIFT", name="SHIFT")
    ensure_section(db_session, id=M1, code="M1-HR", name="M1-HR")
    _rdcms_loco(db_session, "42275")                                   # the incident locomotive
    _rdcms_loco(db_session, "42454")                                   # foreign shed (NER/GDDE)
    _rdcms_loco(db_session, "30476", model="WAP-7")
    _rdcms_loco(db_session, "22560", model="WAP-4", technology="CONVENTIONAL")
    _rdcms_loco(db_session, "30011", model="WAP-5")
    _rdcms_loco(db_session, "42999", active=False)                     # deactivated in BL-DCMS
    for model in ("WAG9HC", "WAP-7", "WAP-4", "WAP-5"):
        for stage, tid in (("TEST_BEFORE", 1), ("SCHEDULE_INSPECTION", 2), ("TEST_AFTER", 3)):
            mock_bldcms_client.add_applicability(
                technology=model, schedule_family="MINOR", schedule_variant="IA",
                workflow_stage_type=stage, template_id=170 + tid,
                section_id=SHIFT if stage != "SCHEDULE_INSPECTION" else M1)
        mock_bldcms_client.add_major_requirement(loco_type=model, template_id=85, section_id=M1,
                                                 template_name="Bogie Frame-1", equipment_id=60)
    return {"headers": make_movement_supervisor_headers(db_session)}


def _search(client, headers, q, **params):
    resp = client.get("/api/locomotives/search", params={"q": q, **params}, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ------------------------------------------------------------------------- search -----------


def test_42275_is_found_by_exact_search_with_its_model_and_technology(client, env, mock_loco_client):
    assert mock_loco_client.locomotives == {}            # not registered in Loco Master at all
    assert _search(client, env["headers"], "42275", limit=20) == [
        {"loco_number": "42275", "loco_type": "WAG9HC", "technology": "3_PHASE"}]


def test_partial_search_finds_every_matching_active_locomotive(client, env):
    numbers = [l["loco_number"] for l in _search(client, env["headers"], "42")]
    assert numbers == ["42275", "42454"]                 # inactive 42999 excluded; '22560' has no '42'


def test_inactive_locomotives_are_neither_searchable_nor_retrievable(client, env):
    assert _search(client, env["headers"], "42999") == []
    assert client.get("/api/locomotives/42999", headers=env["headers"]).status_code == 404
    assert client.get("/api/locomotives/42275", headers=env["headers"]).json()["loco_type"] == "WAG9HC"


def test_an_exact_match_is_never_pushed_out_by_the_result_limit(client, db_session, env):
    for n in range(10):                                  # 4227500..4227509 sort before nothing else
        _rdcms_loco(db_session, f"422750{n}")
    first = _search(client, env["headers"], "42275", limit=3)
    assert [l["loco_number"] for l in first] == ["42275", "4227500", "4227501"]


def test_query_wildcards_are_literal_and_whitespace_is_trimmed(client, env):
    assert _search(client, env["headers"], "_") == []
    assert _search(client, env["headers"], "%") == []
    assert [l["loco_number"] for l in _search(client, env["headers"], " 42275 ")] == ["42275"]


def test_limit_is_capped(client, db_session, env):
    for n in range(60):
        _rdcms_loco(db_session, f"5{n:04d}")
    assert len(_search(client, env["headers"], "5", limit=500)) == 50


def test_search_requires_an_operations_user(client, env):
    assert client.get("/api/locomotives/search", params={"q": "42275"}).status_code == 401


def test_a_database_failure_is_an_actionable_error_not_an_empty_result(client, db_session, env, monkeypatch):
    real_execute = db_session.execute

    def boom(statement, *a, **k):              # only the locomotive master read fails
        if "locomotives" in str(statement):
            raise OperationalError("select", {}, Exception("connection lost"))
        return real_execute(statement, *a, **k)

    monkeypatch.setattr(db_session, "execute", boom)
    resp = client.get("/api/locomotives/search", params={"q": "42275"}, headers=env["headers"])
    assert resp.status_code == 503
    assert resp.json()["detail"]["code"] == "LOCOMOTIVE_MASTER_UNAVAILABLE"
    shed = client.post("/api/shed-visits/in", json=_payload("42275"), headers=env["headers"])
    assert shed.status_code == 503
    assert shed.json()["detail"]["code"] == "LOCOMOTIVE_MASTER_UNAVAILABLE"


def test_loco_master_outage_no_longer_affects_locomotive_search(client, env, mock_loco_client):
    mock_loco_client.unavailable = True
    assert [l["loco_number"] for l in _search(client, env["headers"], "42275")] == ["42275"]


# ------------------------------------------------------------------------- Shed In ----------


def test_rdcms_only_locomotive_42275_can_be_shed_in_and_gets_its_package(client, db_session, env, mock_bldcms_client):
    seen = []
    original = mock_bldcms_client.resolve_applicability
    mock_bldcms_client.resolve_applicability = lambda *a, **k: (seen.append(k.get("loco_type")) or original(*a, **k))

    resp = client.post("/api/shed-visits/in", json=_payload("42275"), headers=env["headers"])

    assert resp.status_code == 200, resp.text
    visit = db_session.get(models.ShedVisit, resp.json()["id"])
    assert visit.loco_number == "42275" and visit.status == "IN_SHED"
    package = db_session.query(models.ShedVisitChecksheetPackage).filter_by(shed_visit_id=visit.id).one()
    assert len(package.requirements) == 3
    assert set(seen) == {"WAG9HC"}                       # BL-DCMS receives the rdcms model verbatim


def test_foreign_shed_locomotive_registered_in_rdcms_can_be_shed_in(client, env):
    resp = client.post("/api/shed-visits/in", json=_payload("42454"), headers=env["headers"])
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize("loco,model", [("42275", "WAG9HC"), ("30476", "WAP-7"), ("22560", "WAP-4"), ("30011", "WAP-5")])
def test_major_package_identity_uses_the_rdcms_model(client, db_session, env, mock_bldcms_client, loco, model):
    seen = []
    original = mock_bldcms_client.resolve_major_requirements
    mock_bldcms_client.resolve_major_requirements = lambda loco_type: (seen.append(loco_type) or original(loco_type))

    resp = client.post("/api/shed-visits/in", json=_payload(loco, family="MAJOR", variant="TOH"), headers=env["headers"])

    assert resp.status_code == 200, resp.text
    assert seen == [model]
    package = db_session.query(models.ShedVisitChecksheetPackage).filter_by(shed_visit_id=resp.json()["id"]).one()
    assert [r.template_id for r in package.requirements] == [85]


@pytest.mark.parametrize("loco", ["NOPE1", "42999"])
def test_unknown_or_inactive_locomotives_are_rejected(client, db_session, env, loco):
    resp = client.post("/api/shed-visits/in", json=_payload(loco), headers=env["headers"])
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "UNKNOWN_LOCOMOTIVE"
    assert db_session.query(models.ShedVisit).count() == 0


def test_number_must_match_the_master_exactly(client, db_session, env):
    resp = client.post("/api/shed-visits/in", json=_payload(" 42275"), headers=env["headers"])
    assert resp.status_code == 422
    assert db_session.query(models.ShedVisit).count() == 0


def test_locomotive_with_unrecognised_technology_is_rejected(client, db_session, env):
    _rdcms_loco(db_session, "77777", model="WAP-8", technology="UNKNOWN")
    resp = client.post("/api/shed-visits/in", json=_payload("77777"), headers=env["headers"])
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "LOCOMOTIVE_TECHNOLOGY_UNRESOLVED"


def test_duplicate_shed_in_is_still_blocked_and_the_open_visit_is_untouched(client, db_session, env):
    first = client.post("/api/shed-visits/in", json=_payload("42275"), headers=env["headers"])
    assert first.status_code == 200
    before = db_session.get(models.ShedVisit, first.json()["id"])
    snapshot = (before.status, before.arrival_at, before.schedule_variant)

    again = client.post("/api/shed-visits/in", json=_payload("42275", variant="IB"), headers=env["headers"])

    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "LOCO_ALREADY_IN_SHED"
    db_session.expire_all()
    after = db_session.get(models.ShedVisit, first.json()["id"])
    assert (after.status, after.arrival_at, after.schedule_variant) == snapshot
    assert db_session.query(models.ShedVisit).count() == 1


def test_invalid_schedule_combination_is_still_rejected(client, db_session, env):
    resp = client.post("/api/shed-visits/in", json=_payload("42275", family="MINOR", variant="TOH"), headers=env["headers"])
    assert resp.status_code == 422
    assert db_session.query(models.ShedVisit).count() == 0


@pytest.mark.parametrize("arrival", [None, "", "not-a-time"])
def test_missing_or_invalid_arrival_time_is_still_rejected(client, db_session, env, arrival):
    body = _payload("42275")
    if arrival is None:
        body.pop("arrival_at")
    else:
        body["arrival_at"] = arrival
    resp = client.post("/api/shed-visits/in", json=body, headers=env["headers"])
    assert resp.status_code == 422
    assert db_session.query(models.ShedVisit).count() == 0


def test_shed_in_still_requires_movement_authority(client, db_session, env):
    from tests.conftest import auth_header, make_user

    make_user(db_session, 901, "TECH901", "Tech", "Technician", "hash")
    resp = client.post("/api/shed-visits/in", json=_payload("42275"), headers=auth_header("TECH901", "Technician", 901))
    assert resp.status_code in (401, 403)
    assert db_session.query(models.ShedVisit).count() == 0


def test_log_book_equipment_still_comes_from_loco_master(client, db_session, env, mock_loco_client):
    """Only locomotive identity moved to rdcms - equipment resolution is still Loco Master's, and
    its outage still blocks a Shed In that names equipment."""
    from tests.conftest import make_defect_type

    make_defect_type(db_session, 1, "DEFECTIVE")
    mock_loco_client.add_node(1843, 1, None, "Aux Converter")
    mock_loco_client.set_mapping(1843, ["M1-HR"])
    booking = {"equipment_node_id": 1843, "defect_type_id": 1, "remarks": "noise"}
    mock_loco_client.unavailable = True
    down = client.post("/api/shed-visits/in", json=_payload("42275", log_book_bookings=[booking]), headers=env["headers"])
    assert down.status_code == 502
    assert db_session.query(models.ShedVisit).count() == 0

    mock_loco_client.unavailable = False
    ok = client.post("/api/shed-visits/in", json=_payload("42275", log_book_bookings=[booking]), headers=env["headers"])
    assert ok.status_code == 200, ok.text
    assert ok.json()["bookings_created"] == 1


def test_existing_visit_keeps_resolving_by_number_after_the_switch(client, db_session, env):
    """A visit recorded under Loco Master's regime is just a loco_number; history and package
    refresh resolve it through the same rdcms row - no id mapping exists or is needed."""
    resp = client.post("/api/shed-visits/in", json=_payload("30476"), headers=env["headers"])
    visit_id = resp.json()["id"]
    current = client.get("/api/shed-visits/current", headers=env["headers"])
    assert current.status_code == 200
    assert any(v["loco_number"] == "30476" for v in current.json())
    assert db_session.query(models.Locomotive).filter_by(loco_number="30476").count() == 1
    assert db_session.get(models.ShedVisit, visit_id).loco_number == "30476"
