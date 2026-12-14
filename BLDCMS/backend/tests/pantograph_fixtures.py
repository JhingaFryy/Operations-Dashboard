"""Apply the M1-HR Pantograph revision (migration 044) to a test (SQLite) session.

Mirrors the generated migration row for row, from the SAME loader and plan the generator uses
(scripts/build_pantograph_migration.py): the 3_PHASE slots keep their equipment ids and are renamed,
their active legacy templates and applicability are retired (never deleted), CONVENTIONAL gains its
two slots, and every (technology, slot, performa) gets one template - version 2 where the legacy code
already exists - with the same fields, controls, provenance, schedule rows, instance fields and
applicability the SQL writes.
"""

import importlib.util
from pathlib import Path

from app.domain.minor_inspection_schedule import MINOR_RUNTIME_VARIANTS
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.minor_inspection import (
    MinorInspectionCheckpoint,
    MinorInspectionCheckpointSchedule,
    MinorInspectionEquipment,
    MinorInspectionInstanceField,
)
from app.models.template_field import TemplateField
from tests.minor_inspection_fixtures import DATA

BACKEND = Path(__file__).resolve().parents[1]
LIBRARY_JSON = DATA / "m1hr_pantograph_common_v1.json"
SLOTS_JSON = DATA / "m1hr_pantograph_slots_v1.json"
AUDIT_JSON = DATA / "m1hr_pantograph_common_v1.audit.json"
MIGRATION = BACKEND / "migrations" / "044_m1hr_pantograph_common_revision.sql"

_spec = importlib.util.spec_from_file_location("build_pantograph_migration",
                                               BACKEND / "scripts" / "build_pantograph_migration.py")
panto = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(panto)

PERFORMAS = ("SCHUNK_WBL85HR", "FTRTIL_LX3600", "FTRTIL_LX3800", "MERSEN_MPS_HR20", "MINEL_HRP01_V5",
             "HS_IR03_AM92", "HS_IR01_AM12")
SLOTS = ("HRPT_PT_1", "HRPT_PT_2")


def load():
    library = panto.load_library(LIBRARY_JSON)
    slots = panto.load_slots(SLOTS_JSON, library)
    return library, slots, panto.plan(library, slots)


def apply_revision(db, section_id: int, technologies=("3_PHASE", "CONVENTIONAL")) -> dict:
    """Run migration 044's effect against `db`. Returns the slots, new templates and retired templates."""
    library, slots, built = load()
    names = built["names"]
    out = {"slots": {}, "templates": {}, "retired": [], "library": library}
    for cfg in slots["technologies"]:
        tech = cfg["technology"]
        if tech not in technologies:
            continue
        slot_eq = {}
        for s in cfg.get("existing_slots", []):
            eq = (db.query(MinorInspectionEquipment)
                  .filter_by(section_id=section_id, technology=tech, source_code=s["code"]).one())
            eq.name = names[s["code"]]
            for tpl in db.query(ChecksheetTemplate).filter_by(minor_inspection_equipment_id=eq.id, is_active=True):
                tpl.is_active = False
                for row in db.query(ChecksheetTemplateApplicability).filter_by(template_id=tpl.id):
                    row.is_active = False
                out["retired"].append(tpl)
            slot_eq[s["code"]] = eq
        for s in cfg.get("new_slots", []):
            eq = MinorInspectionEquipment(section_id=section_id, technology=tech, source_code=s["code"],
                                          source_code_is_printed=False, name=names[s["code"]],
                                          display_order=s["display_order"], is_active=True)
            db.add(eq)
            slot_eq[s["code"]] = eq
        db.flush()
        for t in built["templates"]:
            if t["technology"] != tech:
                continue
            eq = slot_eq[t["slot"]]
            perf = library["performas"][t["performa"]]
            tpl = ChecksheetTemplate(template_code=t["template_code"], version=t["version"], equipment_id=None,
                                     section_id=section_id, technology=tech, template_name=t["template_name"],
                                     description=panto.DESCRIPTION_PREFIX + library["source"]["document"],
                                     is_active=True, minor_inspection_equipment_id=eq.id,
                                     minor_inspection_performa_variant=t["variant"])
            db.add(tpl)
            db.flush()
            by_order = {}
            for c in perf["checkpoints"]:
                ftype, options = panto._field_control(c)
                f = TemplateField(template_id=tpl.id, field_key=f"cp_{c['display_order']:02d}",
                                  field_label=c["activity"], field_type=ftype, options=options,
                                  display_order=c["display_order"], required=not c["is_group"],
                                  standard_value=c.get("standard"), page_number=1, is_active=True,
                                  parent_field_id=by_order[c["parent_order"]].id if c["parent_order"] is not None else None)
                db.add(f)
                db.flush()
                by_order[c["display_order"]] = f
                cp = MinorInspectionCheckpoint(minor_inspection_equipment_id=eq.id, template_field_id=f.id,
                                               template_id=tpl.id, source_serial_no=c.get("sr"),
                                               source_schedule_label=c.get("sch"), source_page=c["page"],
                                               display_order=c["display_order"], is_active=True)
                db.add(cp)
                db.flush()
                for v in c["variants"]:
                    db.add(MinorInspectionCheckpointSchedule(checkpoint_id=cp.id, schedule_variant=v))
            for mf in perf["instance_fields"]:
                field = TemplateField(template_id=tpl.id, field_key=f"meta_{mf['key'].lower()}", field_label=mf["label"],
                                      field_type=panto.seed.RESULT_FIELD_TYPE, display_order=mf["display_order"] - 1000,
                                      required=False, standard_value=None, help_text=mf.get("help"), page_number=1,
                                      is_active=True)
                db.add(field)
                db.flush()
                db.add(MinorInspectionInstanceField(template_id=tpl.id, template_field_id=field.id,
                                                   source_group_label=mf.get("group"), source_prompt=mf["prompt"],
                                                   source_page=mf.get("page"), display_order=mf["display_order"]))
            for v in MINOR_RUNTIME_VARIANTS:
                db.add(ChecksheetTemplateApplicability(template_id=tpl.id, schedule_family="MINOR", schedule_variant=v,
                                                       workflow_stage_type="SCHEDULE_INSPECTION", is_required=True,
                                                       is_active=True))
            out["templates"][(tech, t["slot"], t["performa"])] = tpl
        out["slots"][tech] = slot_eq
    db.commit()
    return out
