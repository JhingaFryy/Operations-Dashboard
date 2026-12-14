"""M2-HR's split equipment pairs behave as two independent slots, end to end.

Migration 079 turns three M2-HR equipment families into six slots: each physical position gets its
own minor_inspection_equipment row and its own template, cloned to an identical definition. The
migration's own post-conditions prove the DATA is right. This module proves the WORKFLOW treats the
two halves of a pair as genuinely separate - which is the whole point, and which no amount of correct
data guarantees on its own.

The pair here is modelled exactly as 079 produces it: two equipment rows, two templates, identical
field and checkpoint definitions, adjacent display_order. Section readiness, Under AMC, the
technician work list, the signed PDF and checksheet creation are then exercised against it.

SQLite schema from Base.metadata, so both real unique constraints apply - in particular
uq_checksheet_minor_inspection_instance (shed_visit_id, workflow_stage_type,
minor_inspection_equipment_id), which is what makes two slots two instances rather than a collision.
"""

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_value import ChecksheetValue
from app.models.digital_signature import DigitalSignature
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.minor_inspection import (  # noqa: F401
    MinorInspectionCheckpoint,
    MinorInspectionCheckpointSchedule,
    MinorInspectionEquipment,
    MinorInspectionStageConfiguration,
)
from app.models.notification import Notification  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.services import frozen_work_package
from app.services import minor_inspection_signoff_service as signoff_service
from app.services import operations_dashboard_client as client_module

VISIT_ID = 8801
OTHER_VISIT_ID = 8802

#: The three pairs migration 079 creates, as (slot-1 code, slot-2 code, slot-1 name, slot-2 name).
PAIRS = (
    ("G", "G2", "Central Electronics Rack-1", "Central Electronics Rack-2"),
    ("H", "H2", "Auxiliary Converter-1", "Auxiliary Converter-2&3"),
    ("I", "I2", "Traction Converter-1 (SR)", "Traction Converter-2 (SR)"),
)


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def world(db):
    """M2-HR with all six slots, built the way migration 079 leaves them.

    Each pair's two templates carry an IDENTICAL field definition - same key, label, type, options,
    standard and order - because that is what 079 clones. Only the equipment and template identities
    differ, which is exactly the property these tests depend on.
    """
    section = Section(name="M2-HR")
    db.add(section)
    db.commit()

    loco = Locomotive(loco_number="30542", loco_model="WAP-7", technology="3_PHASE", is_active=True)
    supervisor = User(employee_id="SUP2", name="M2 Supervisor", mobile="9000000002",
                      email="s2@x.com", password_hash="x", role="Supervisor", is_active=True,
                      section_id=section.id)
    technician = User(employee_id="TEC2", name="Tech", mobile="9000000011", email="t@x.com",
                      password_hash="x", role="Technician", is_active=True, section_id=section.id)
    db.add_all([loco, supervisor, technician])
    db.commit()

    equipment, templates, fields = {}, {}, {}
    order = 7
    for slot1, slot2, name1, name2 in PAIRS:
        for code, name in ((slot1, name1), (slot2, name2)):
            eq = MinorInspectionEquipment(
                section_id=section.id, technology="3_PHASE", source_code=code,
                # Slot-1 keeps the performa's printed letter; slot-2's code is synthetic.
                source_code_is_printed=(code == slot1),
                name=name, display_order=order, is_active=True,
            )
            db.add(eq)
            db.commit()
            template = ChecksheetTemplate(
                template_code=f"MINSP-M2HR-3PH-{code}", version=1, section_id=section.id,
                equipment_id=None, technology="3_PHASE",
                template_name=f"M2-HR Minor Inspection - {code} - {name}", is_active=True,
                minor_inspection_equipment_id=eq.id,
            )
            db.add(template)
            db.commit()
            # IDENTICAL definition across the pair - this is what 079 clones.
            field = TemplateField(
                template_id=template.id, field_key=f"{slot1.lower()}_cp1",
                field_label=f"Check {slot1} point 1", field_type="select", required=True,
                display_order=1, standard_value="As per standard 1", options='["OK", "Not OK"]',
            )
            db.add(field)
            db.commit()
            checkpoint = MinorInspectionCheckpoint(
                minor_inspection_equipment_id=eq.id, template_field_id=field.id,
                template_id=template.id, source_serial_no="1", display_order=1, is_active=True,
            )
            db.add(checkpoint)
            db.commit()
            db.add(MinorInspectionCheckpointSchedule(checkpoint_id=checkpoint.id,
                                                     schedule_variant="IA"))
            db.commit()
            equipment[code], templates[code], fields[code] = eq, template, field
            order += 1

    db.add(MinorInspectionStageConfiguration(technology="3_PHASE",
                                             all_required_sections_configured=True))
    db.commit()
    return {"db": db, "section": section, "loco": loco, "supervisor": supervisor,
            "technician": technician, "equipment": equipment, "templates": templates,
            "fields": fields}


ALL_CODES = ("G", "G2", "H", "H2", "I", "I2")


def _payload(world, codes=ALL_CODES, amc=(), visit_id=VISIT_ID):
    """The frozen package Operations Dashboard returns for this visit."""
    return {
        "frozen": True,
        "minor_inspection_configuration_complete": True,
        "requirements": [
            {
                "requirement_id": 1000 + index,
                "workflow_stage_type": "SCHEDULE_INSPECTION",
                "template_id": world["templates"][code].id,
                "applicability_id": None,
                "is_required": True,
                "is_active": True,
                "under_amc": code in amc,
                "minor_inspection_equipment_id": world["equipment"][code].id,
            }
            for index, code in enumerate(codes)
        ],
    }


def _freeze(monkeypatch, world, **kwargs):
    payload = _payload(world, **kwargs)
    monkeypatch.setattr(client_module, "fetch_frozen_work_package",
                        lambda shed_visit_id: payload)
    return payload


def _checksheet(world, code, status="APPROVED", visit_id=VISIT_ID, answer="OK", signed=False):
    db = world["db"]
    template = world["templates"][code]
    header = ChecksheetHeader(
        locomotive_id=world["loco"].id, section_id=template.section_id, template_id=template.id,
        technician_mobile="9000000011", work_type="IA", status=status, shed_visit_id=visit_id,
        schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="SCHEDULE_INSPECTION",
        minor_inspection_equipment_id=world["equipment"][code].id,
        submitted_at=datetime.now(timezone.utc),
        pdf_path=f"/storage/pdfs/checksheet_{code}.pdf" if signed else None,
    )
    db.add(header)
    db.commit()
    db.add(ChecksheetValue(checksheet_id=header.id, field_id=world["fields"][code].id,
                           field_value=answer))
    db.commit()
    if signed:
        now = datetime.now(timezone.utc)
        db.add(DigitalSignature(
            checksheet_id=header.id, supervisor_id=world["supervisor"].id,
            supervisor_name="M2 Supervisor", supervisor_employee_id="SUP2",
            certificate_subject="CN=S", certificate_issuer="CN=CA",
            certificate_serial_number=f"SER{header.id}", certificate_thumbprint="t" * 64,
            certificate_valid_from=now, certificate_valid_to=now, signing_timestamp=now,
            signature_hash="s" * 64, verification_status="VERIFIED", provider="EMBRIDGE"))
        db.commit()
    return header


def _adopt(db, visit_id=VISIT_ID):
    mode = signoff_service.assign_signoff_mode(db, visit_id)
    db.commit()
    return mode


# ============================================================ two independent identities ========


def test_a_pair_has_two_distinct_equipment_and_template_identities(world):
    for slot1, slot2, _n1, _n2 in PAIRS:
        assert world["equipment"][slot1].id != world["equipment"][slot2].id
        assert world["templates"][slot1].id != world["templates"][slot2].id


def test_both_slots_of_a_pair_can_hold_a_checksheet_on_ONE_visit(world):
    """uq_checksheet_minor_inspection_instance is (shed_visit_id, workflow_stage_type,
    minor_inspection_equipment_id). Two slots are two equipment ids, so two instances - which is the
    structural reason the split works at all."""
    a = _checksheet(world, "G", status="APPROVED", answer="OK")
    b = _checksheet(world, "G2", status="REJECTED", answer="Not OK")

    assert a.id != b.id
    db = world["db"]
    assert db.query(ChecksheetHeader).filter(ChecksheetHeader.shed_visit_id == VISIT_ID).count() == 2


def test_values_in_slot_1_do_not_affect_slot_2(world):
    """The brief's own example: the same checkpoint, opposite answers, stored independently."""
    db = world["db"]
    a = _checksheet(world, "I", answer="OK")
    b = _checksheet(world, "I2", answer="Not OK")

    values = {
        v.checksheet_id: v.field_value
        for v in db.query(ChecksheetValue).filter(
            ChecksheetValue.checksheet_id.in_([a.id, b.id])
        )
    }
    assert values[a.id] == "OK"
    assert values[b.id] == "Not OK"
    # And they are different field rows on different templates.
    assert world["fields"]["I"].id != world["fields"]["I2"].id


def test_a_second_checksheet_for_the_SAME_slot_is_still_refused(world):
    """The split must not have weakened the one-instance-per-slot rule."""
    _checksheet(world, "G")
    db = world["db"]
    template = world["templates"]["G"]
    db.add(ChecksheetHeader(
        locomotive_id=world["loco"].id, section_id=template.section_id, template_id=template.id,
        technician_mobile="9000000011", work_type="IA", status="DRAFT", shed_visit_id=VISIT_ID,
        schedule_family="MINOR", schedule_variant="IA", workflow_stage_type="SCHEDULE_INSPECTION",
        minor_inspection_equipment_id=world["equipment"]["G"].id))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


# ==================================================== the frozen work list (item 8) =============


def test_the_frozen_package_exposes_all_six_slots_independently(monkeypatch, world):
    """What Android receives. Six requirements, six equipment ids, no pair collapsed into one."""
    _freeze(monkeypatch, world)
    package = frozen_work_package.fetch(VISIT_ID)

    workable = package.workable(frozen_work_package.SCHEDULE_INSPECTION)
    assert len(workable) == 6
    assert len({r.minor_inspection_equipment_id for r in workable}) == 6
    assert len({r.template_id for r in workable}) == 6


def test_each_slot_resolves_to_its_own_requirement(monkeypatch, world):
    _freeze(monkeypatch, world)
    package = frozen_work_package.fetch(VISIT_ID)

    for code in ALL_CODES:
        requirement = package.inspection_requirement(
            world["equipment"][code].id, world["templates"][code].id
        )
        assert requirement is not None, code
        assert requirement.minor_inspection_equipment_id == world["equipment"][code].id
        assert requirement.template_id == world["templates"][code].id


# ============================================================== section readiness (item 3) ======


def test_section_readiness_counts_both_slots_of_every_pair(monkeypatch, world):
    db = world["db"]
    _adopt(db)
    _freeze(monkeypatch, world)
    for code in ALL_CODES:
        _checksheet(world, code, status="APPROVED")

    readiness = signoff_service.evaluate_section(db, VISIT_ID, world["section"].id)
    assert readiness.total == 6
    assert readiness.approved == 6
    assert readiness.ready is True


def test_one_half_of_a_pair_left_unapproved_blocks_the_section(monkeypatch, world):
    """The guarantee that matters: slot-2 is not satisfied by slot-1's approval."""
    db = world["db"]
    _adopt(db)
    _freeze(monkeypatch, world)
    for code in ALL_CODES:
        _checksheet(world, code, status="APPROVED" if code != "G2" else "SUBMITTED")

    readiness = signoff_service.evaluate_section(db, VISIT_ID, world["section"].id)
    assert readiness.total == 6
    assert readiness.approved == 5
    assert readiness.ready is False


def test_a_missing_slot_2_checksheet_blocks_the_section(monkeypatch, world):
    db = world["db"]
    _adopt(db)
    _freeze(monkeypatch, world)
    for code in ALL_CODES:
        if code != "I2":
            _checksheet(world, code, status="APPROVED")

    readiness = signoff_service.evaluate_section(db, VISIT_ID, world["section"].id)
    assert readiness.ready is False
    assert readiness.reason == signoff_service.MISSING_CHECKSHEETS


# ================================================================ Under AMC (items 4, 5) ========


def test_marking_only_slot_2_under_amc_exempts_only_slot_2(monkeypatch, world):
    db = world["db"]
    _adopt(db)
    # G2 Under AMC; every other slot still owed.
    _freeze(monkeypatch, world, amc=("G2",))
    for code in ALL_CODES:
        if code != "G2":
            _checksheet(world, code, status="APPROVED")

    readiness = signoff_service.evaluate_section(db, VISIT_ID, world["section"].id)
    # Five workshop requirements, all approved. The AMC slot is excluded, not counted as approved.
    assert readiness.total == 5
    assert readiness.approved == 5
    assert readiness.ready is True
    assert readiness.amc_equipment == ("Central Electronics Rack-2",)


def test_marking_slot_1_under_amc_leaves_slot_2_owed(monkeypatch, world):
    db = world["db"]
    _adopt(db)
    _freeze(monkeypatch, world, amc=("G",))
    # Everything approved EXCEPT G2, which is still a workshop requirement.
    for code in ALL_CODES:
        if code not in ("G", "G2"):
            _checksheet(world, code, status="APPROVED")

    readiness = signoff_service.evaluate_section(db, VISIT_ID, world["section"].id)
    assert readiness.total == 5          # G excused, G2 still required
    assert readiness.ready is False      # G2 has no checksheet
    # The DISPLAY LABEL, not the bare name: slot-1 carries the performa's printed letter, so the
    # signed document names it exactly as the rest of the system does. Slot-2's code is synthetic and
    # therefore never shown - which is why the sibling test expects a bare name.
    assert readiness.amc_equipment == ("G - Central Electronics Rack-1",)


def test_amc_on_one_half_does_not_remove_the_other_from_the_work_list(monkeypatch, world):
    """Separate requirement identities mean separate AMC state. No shared flag across a pair."""
    _freeze(monkeypatch, world, amc=("I",))
    package = frozen_work_package.fetch(VISIT_ID)

    workable_ids = {r.minor_inspection_equipment_id
                    for r in package.workable(frozen_work_package.SCHEDULE_INSPECTION)}
    assert world["equipment"]["I"].id not in workable_ids
    assert world["equipment"]["I2"].id in workable_ids
    # The AMC row stays in the package, so clearing AMC restores it.
    active_ids = {r.minor_inspection_equipment_id
                  for r in package.active(frozen_work_package.SCHEDULE_INSPECTION)}
    assert world["equipment"]["I"].id in active_ids


def test_each_pair_can_be_split_independently_of_the_others(monkeypatch, world):
    """Three pairs, three different arrangements at once - nothing is shared between families."""
    _freeze(monkeypatch, world, amc=("G2", "H"))
    package = frozen_work_package.fetch(VISIT_ID)
    workable = {r.minor_inspection_equipment_id
                for r in package.workable(frozen_work_package.SCHEDULE_INSPECTION)}

    expected = {world["equipment"][c].id for c in ("G", "H2", "I", "I2")}
    assert workable == expected


# ======================================================================= the PDF (item 6) =======


def test_the_combined_section_pdf_names_both_slots_distinctly(monkeypatch, world):
    """Two checksheets for one family must appear as two clearly-named sections, so a signature
    cannot be read as covering one position when it covered the other."""
    from app.services.pdf_service import PdfService

    db = world["db"]
    _adopt(db)
    _freeze(monkeypatch, world)
    headers = [_checksheet(world, code, status="APPROVED") for code in ALL_CODES]
    for header in headers:
        db.refresh(header)

    class _Signoff:
        shed_visit_id = VISIT_ID
        section_name_snapshot = "M2-HR"
        locomotive_number_snapshot = "30542"
        technology = "3_PHASE"
        schedule_variant = "IA"
        locomotive = None

    title, metadata, sections, _banner, _extra = (
        PdfService()._build_minor_section_signoff_document(_Signoff(), headers, "M2 Supervisor")
    )

    titles = " | ".join(str(s.get("title", "")) for s in sections)
    for _slot1, _slot2, name1, name2 in PAIRS:
        assert name1 in titles, name1
        assert name2 in titles, name2
    assert metadata["Equipment Checksheets"] == 6


def test_an_amc_slot_is_named_in_the_pdf_rather_than_silently_absent(monkeypatch, world):
    """An AMC position has no checksheet to sign, so it cannot appear among the inspected sections -
    but omitting it would make the document read as if that position were never part of the work."""
    from app.services.pdf_service import PdfService

    db = world["db"]
    _adopt(db)
    _freeze(monkeypatch, world, amc=("G2",))
    headers = [_checksheet(world, code, status="APPROVED")
               for code in ALL_CODES if code != "G2"]

    class _Signoff:
        shed_visit_id = VISIT_ID
        section_name_snapshot = "M2-HR"
        locomotive_number_snapshot = "30542"
        technology = "3_PHASE"
        schedule_variant = "IA"
        locomotive = None

    _t, metadata, sections, _b, _e = PdfService()._build_minor_section_signoff_document(
        _Signoff(), headers, "M2 Supervisor",
        amc_equipment=["Central Electronics Rack-2"],
    )

    amc_block = next(s for s in sections if "UNDER AMC" in str(s.get("title", "")))
    rendered = " ".join(" ".join(str(x) for x in row) for row in amc_block["rows"])
    assert "Central Electronics Rack-2" in rendered
    assert "Firm Staff" in rendered
    assert metadata["Under AMC"] == "1 equipment (Firm Staff)"
    # Slot-1 is still an inspected section, not folded in with its AMC sibling.
    assert any("Central Electronics Rack-1" in str(s.get("title", "")) for s in sections)


# ====================================================== history is untouched (item 9) ===========


def test_an_existing_visit_keeps_exactly_its_own_checksheets(monkeypatch, world):
    """An older visit frozen before the split carries only the canonical slots. Nothing about the new
    equipment existing adds to it."""
    db = world["db"]
    for code in ("G", "H", "I"):
        _checksheet(world, code, status="APPROVED", visit_id=OTHER_VISIT_ID, signed=True)

    before = db.query(ChecksheetHeader).filter(
        ChecksheetHeader.shed_visit_id == OTHER_VISIT_ID).count()
    signatures_before = db.query(DigitalSignature).count()
    pdfs_before = db.query(ChecksheetHeader).filter(
        ChecksheetHeader.shed_visit_id == OTHER_VISIT_ID,
        ChecksheetHeader.pdf_path.isnot(None)).count()

    # A NEW visit gets all six. The old one is evaluated from its OWN package.
    _freeze(monkeypatch, world)
    frozen_work_package.fetch(VISIT_ID)

    assert db.query(ChecksheetHeader).filter(
        ChecksheetHeader.shed_visit_id == OTHER_VISIT_ID).count() == before == 3
    assert db.query(DigitalSignature).count() == signatures_before == 3
    assert db.query(ChecksheetHeader).filter(
        ChecksheetHeader.shed_visit_id == OTHER_VISIT_ID,
        ChecksheetHeader.pdf_path.isnot(None)).count() == pdfs_before == 3


def test_an_old_visits_package_decides_its_scope_not_the_live_directory(monkeypatch, world):
    """Item 2, at the BL end: a visit frozen with three requirements still has three, even though six
    equipment rows now exist. Scope comes from the package, never from the current directory."""
    _freeze(monkeypatch, world, codes=("G", "H", "I"))
    package = frozen_work_package.fetch(OTHER_VISIT_ID)

    workable = package.workable(frozen_work_package.SCHEDULE_INSPECTION)
    assert len(workable) == 3
    assert {r.minor_inspection_equipment_id for r in workable} == {
        world["equipment"][c].id for c in ("G", "H", "I")
    }
    # The new slots are not reachable from that visit at all.
    for code in ("G2", "H2", "I2"):
        assert package.inspection_requirement(
            world["equipment"][code].id, world["templates"][code].id
        ) is None


def test_readiness_for_an_old_visit_requires_only_its_three_slots(monkeypatch, world):
    db = world["db"]
    _adopt(db, OTHER_VISIT_ID)
    _freeze(monkeypatch, world, codes=("G", "H", "I"))
    for code in ("G", "H", "I"):
        _checksheet(world, code, status="APPROVED", visit_id=OTHER_VISIT_ID)

    readiness = signoff_service.evaluate_section(db, OTHER_VISIT_ID, world["section"].id)
    assert readiness.total == 3
    assert readiness.ready is True


# ============================================================ the pair definitions match ========


def test_each_pair_shares_an_identical_field_definition(world):
    """What migration 079 clones. Compared on everything except identity."""
    db = world["db"]
    for slot1, slot2, _n1, _n2 in PAIRS:
        def shape(code):
            return [
                (f.field_key, f.field_label, f.field_type, f.required, f.display_order,
                 f.unit, f.options, f.standard_value)
                for f in db.query(TemplateField)
                .filter(TemplateField.template_id == world["templates"][code].id)
                .order_by(TemplateField.display_order)
            ]

        assert shape(slot1) == shape(slot2), f"{slot1} vs {slot2}"


def test_each_pair_shares_an_identical_checkpoint_definition(world):
    db = world["db"]
    for slot1, slot2, _n1, _n2 in PAIRS:
        def shape(code):
            return [
                (c.source_serial_no, c.source_schedule_label, c.display_order, c.is_active,
                 tuple(c.schedule_variants))
                for c in db.query(MinorInspectionCheckpoint)
                .filter(MinorInspectionCheckpoint.minor_inspection_equipment_id
                        == world["equipment"][code].id)
                .order_by(MinorInspectionCheckpoint.display_order)
            ]

        assert shape(slot1) == shape(slot2), f"{slot1} vs {slot2}"


def test_display_order_is_unique_and_the_pairs_are_adjacent(world):
    db = world["db"]
    rows = (
        db.query(MinorInspectionEquipment)
        .filter(MinorInspectionEquipment.section_id == world["section"].id,
                MinorInspectionEquipment.technology == "3_PHASE")
        .order_by(MinorInspectionEquipment.display_order)
        .all()
    )
    orders = [r.display_order for r in rows]
    assert len(orders) == len(set(orders))
    assert [r.source_code for r in rows] == ["G", "G2", "H", "H2", "I", "I2"]


def test_slot_2_codes_are_not_presented_as_printed(world):
    """The performa prints one letter per family, so slot-2's code is synthetic and must never be
    shown. display_label is what people see."""
    for slot1, slot2, name1, name2 in PAIRS:
        assert world["equipment"][slot1].display_label == f"{slot1} - {name1}"
        assert world["equipment"][slot2].display_label == name2


# ========================= the production failure: G/H/I exist in BOTH technologies =============


@pytest.fixture()
def world_with_conventional(world):
    """The production shape that broke migration 079.

    M2-HR reuses the printed letters G/H/I in BOTH technologies - source_code is unique only within
    (section_id, technology), which uq_minor_inspection_equipment_code states exactly. Production has:

        3_PHASE       G -> equipment 27,  template 246 (MINSP-M2HR-3PH-G)
        CONVENTIONAL  G -> equipment 134, template 386 (MINSP-M2HR-CONV-G)

    079's template pre-flight counted active templates by letter WITHOUT filtering technology, saw 6
    where it expected 3, concluded each family had two alternative performas and refused to run.

    The Conventional definitions are deliberately DIFFERENT from the 3-phase ones (two fields, not
    one), so a query that conflated them produces a visibly wrong count rather than a plausible one.
    """
    db = world["db"]
    # The REAL M2-HR CONVENTIONAL rows, from migration 045. 'TK-2 Resistance' is here deliberately:
    # a guard that pattern-matched "split-like" names (name ~ '-[12](\s|$|&)') matched its '-2 ' and
    # aborted migration 079 in production on a row it was written to protect. A fixture without the
    # real names cannot catch a guard that mis-reads them.
    for code, name, order in (("A", "TK-2 Resistance", 1),
                              ("B", "PC-8 Relay", 2),
                              ("G", "TMDDS", 7),
                              ("H", "Pressure Relays, Pressure Switches", 8),
                              ("I", "Air Flow Relays", 9)):
        eq = MinorInspectionEquipment(
            section_id=world["section"].id, technology="CONVENTIONAL", source_code=code,
            source_code_is_printed=True, name=name, display_order=order, is_active=True,
        )
        db.add(eq)
        db.commit()
        template = ChecksheetTemplate(
            template_code=f"MINSP-M2HR-CONV-{code}", version=1, section_id=world["section"].id,
            equipment_id=None, technology="CONVENTIONAL",
            template_name=f"M2-HR Minor Inspection (Conventional) - {code} - {name}",
            is_active=True, minor_inspection_equipment_id=eq.id,
        )
        db.add(template)
        db.commit()
        for n in (1, 2):
            db.add(TemplateField(
                template_id=template.id, field_key=f"conv_{code.lower()}_cp{n}",
                field_label=f"Conventional check {code} point {n}", field_type="select",
                required=True, display_order=n, options='["OK", "Not OK"]'))
        db.commit()
        world["equipment"][f"CONV_{code}"] = eq
        world["templates"][f"CONV_{code}"] = template
    return world


def test_the_same_source_code_exists_in_both_technologies(world_with_conventional):
    """The precondition for the whole class of bug. If this ever stopped being true, the tests below
    would pass for the wrong reason."""
    db = world_with_conventional["db"]
    rows = (
        db.query(MinorInspectionEquipment)
        .filter(MinorInspectionEquipment.section_id == world_with_conventional["section"].id,
                MinorInspectionEquipment.source_code == "G")
        .all()
    )
    assert len(rows) == 2
    assert {r.technology for r in rows} == {"3_PHASE", "CONVENTIONAL"}
    # Two different equipment rows, so two different identities - not one row with two technologies.
    assert len({r.id for r in rows}) == 2


def test_conventional_g_h_i_do_not_inflate_the_3_phase_template_count(world_with_conventional):
    """THE REGRESSION. Counting active templates for G/H/I by letter alone returns 6; scoped to
    3_PHASE it returns 3. The first number is what made 079's pre-flight refuse."""
    db = world_with_conventional["db"]
    section_id = world_with_conventional["section"].id

    def active_templates(technology=None):
        query = (
            db.query(ChecksheetTemplate)
            .join(MinorInspectionEquipment,
                  MinorInspectionEquipment.id == ChecksheetTemplate.minor_inspection_equipment_id)
            .filter(MinorInspectionEquipment.section_id == section_id,
                    MinorInspectionEquipment.source_code.in_(["G", "H", "I"]),
                    ChecksheetTemplate.is_active.is_(True))
        )
        if technology is not None:
            query = query.filter(MinorInspectionEquipment.technology == technology)
        return query.count()

    # Unscoped: the number the broken pre-flight saw.
    assert active_templates() == 6
    # Scoped: what it should have seen, and what the fixed migration asserts.
    assert active_templates("3_PHASE") == 3
    assert active_templates("CONVENTIONAL") == 3


def test_the_two_technologies_hold_genuinely_different_definitions(world_with_conventional):
    """So a migration that cloned the wrong one would be caught, rather than producing something that
    merely looked plausible."""
    db = world_with_conventional["db"]

    def field_count(key):
        return (
            db.query(TemplateField)
            .filter(TemplateField.template_id == world_with_conventional["templates"][key].id)
            .count()
        )

    for code in ("G", "H", "I"):
        assert field_count(code) == 1          # the 3-phase pair definition in this fixture
        assert field_count(f"CONV_{code}") == 2
        assert field_count(code) != field_count(f"CONV_{code}")


def test_the_split_pairs_belong_only_to_the_3_phase_slots(world_with_conventional):
    """G2/H2/I2 exist in 3_PHASE only. The Conventional letters keep no second slot, because this is
    a 3_PHASE-only change."""
    db = world_with_conventional["db"]
    section_id = world_with_conventional["section"].id

    for code in ("G2", "H2", "I2"):
        rows = (
            db.query(MinorInspectionEquipment)
            .filter(MinorInspectionEquipment.section_id == section_id,
                    MinorInspectionEquipment.source_code == code)
            .all()
        )
        assert len(rows) == 1, code
        assert rows[0].technology == "3_PHASE"


def test_a_conventional_slot_is_never_in_a_3_phase_visits_work_list(monkeypatch,
                                                                   world_with_conventional):
    """Scope at the workflow level too: a 3-phase visit's frozen package contains the six 3-phase
    slots and no Conventional row, even though three of them share its printed letters."""
    world = world_with_conventional
    _freeze(monkeypatch, world)
    package = frozen_work_package.fetch(VISIT_ID)

    equipment_ids = {r.minor_inspection_equipment_id
                     for r in package.workable(frozen_work_package.SCHEDULE_INSPECTION)}
    assert equipment_ids == {world["equipment"][c].id for c in ALL_CODES}
    for code in ("G", "H", "I"):
        assert world["equipment"][f"CONV_{code}"].id not in equipment_ids


# ================== the second production failure: a legitimate "-2" Conventional name ==========


LEGITIMATE_HYPHEN_TWO_NAMES = ("TK-2 Resistance",)

#: The ONLY identities migration 079 may introduce. A guard must enumerate these, never pattern-match
#: for a "-2" anywhere in a name.
NEW_SPLIT_SOURCE_CODES = ("G2", "H2", "I2")
NEW_SPLIT_NAMES = (
    "Central Electronics Rack-2",
    "Auxiliary Converter-2&3",
    "Traction Converter-2 (SR)",
)


def test_conventional_holds_a_legitimate_name_containing_hyphen_two(world_with_conventional):
    """The precondition for the regression below. M2-HR CONVENTIONAL really does contain
    'TK-2 Resistance' - migration 045 seeds it as source_code A, display_order 1."""
    db = world_with_conventional["db"]
    row = (
        db.query(MinorInspectionEquipment)
        .filter(MinorInspectionEquipment.section_id == world_with_conventional["section"].id,
                MinorInspectionEquipment.technology == "CONVENTIONAL",
                MinorInspectionEquipment.name == "TK-2 Resistance")
        .one()
    )
    assert row.source_code == "A"
    assert "-2" in row.name


def test_a_wildcard_hyphen_two_guard_would_reject_a_legitimate_row(world_with_conventional):
    r"""THE REGRESSION, stated as the defect itself.

    This asserts that the broad predicate migration 079 used - name ~ '-[12](\s|$|&)' - DOES match a
    legitimate Conventional row. That is what made the migration abort. If someone reintroduces
    pattern matching into the Conventional guard, this test documents exactly why it fails.
    """
    import re

    broken = re.compile(r"-[12](\s|$|&)")
    matched = [n for n in LEGITIMATE_HYPHEN_TWO_NAMES if broken.search(n)]
    assert matched == ["TK-2 Resistance"], (
        "the broad guard no longer matches the row it broke on - if the production name changed, "
        "this test needs updating rather than deleting"
    )

    # The exact guard the migration now uses rejects nothing legitimate.
    for name in LEGITIMATE_HYPHEN_TWO_NAMES:
        assert name not in NEW_SPLIT_NAMES


def test_the_exact_guard_accepts_every_real_conventional_row(world_with_conventional):
    """The corrected predicate, run over the whole Conventional directory: not one row is flagged."""
    db = world_with_conventional["db"]
    rows = (
        db.query(MinorInspectionEquipment)
        .filter(MinorInspectionEquipment.section_id == world_with_conventional["section"].id,
                MinorInspectionEquipment.technology == "CONVENTIONAL")
        .all()
    )
    assert rows, "the fixture should carry Conventional rows"
    flagged = [r.name for r in rows
               if r.source_code in NEW_SPLIT_SOURCE_CODES or r.name in NEW_SPLIT_NAMES]
    assert flagged == []


def test_the_exact_guard_still_catches_a_real_violation(world_with_conventional):
    """It must not have been loosened into uselessness. A Conventional row that genuinely carried one
    of the new identities would be caught."""
    db = world_with_conventional["db"]
    intruder = MinorInspectionEquipment(
        section_id=world_with_conventional["section"].id, technology="CONVENTIONAL",
        source_code="G2", source_code_is_printed=False,
        name="Central Electronics Rack-2", display_order=99, is_active=True,
    )
    db.add(intruder)
    db.commit()

    rows = (
        db.query(MinorInspectionEquipment)
        .filter(MinorInspectionEquipment.section_id == world_with_conventional["section"].id,
                MinorInspectionEquipment.technology == "CONVENTIONAL")
        .all()
    )
    flagged = [r.name for r in rows
               if r.source_code in NEW_SPLIT_SOURCE_CODES or r.name in NEW_SPLIT_NAMES]
    assert flagged == ["Central Electronics Rack-2"]


def test_the_conventional_g_h_i_are_completely_different_equipment(world_with_conventional):
    """Not variants of the 3-phase families - different machines that happen to share a printed
    letter. This is why a letter can never identify a target on its own."""
    world = world_with_conventional
    assert world["equipment"]["CONV_G"].name == "TMDDS"
    assert world["equipment"]["CONV_H"].name == "Pressure Relays, Pressure Switches"
    assert world["equipment"]["CONV_I"].name == "Air Flow Relays"
    # The 3-phase side, for contrast.
    assert world["equipment"]["G"].name == "Central Electronics Rack-1"
    assert world["equipment"]["H"].name == "Auxiliary Converter-1"
    assert world["equipment"]["I"].name == "Traction Converter-1 (SR)"
