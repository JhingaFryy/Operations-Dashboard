"""Seed Minor Inspection section content into a test (SQLite) session.

Normalizes the source JSON with the SAME loader the production seed generator uses
(scripts/build_minor_inspection_seed.py load()), and mirrors the generated migration's row shapes
one-to-one: one checksheet template per equipment performa (alternative performas carry their
variant), one template_field per printed row (text result with the printed Standard and no default,
or a non-required 'group' heading with children linked by parent_field_id), provenance rows with
template_id, explicit runtime schedule rows, and SCHEDULE_INSPECTION applicability for every MINOR
variant with is_required taken from the equipment's required flag.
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
    MinorInspectionStageConfiguration,
)
from app.models.template_field import TemplateField

BACKEND = Path(__file__).resolve().parents[1]
DATA = BACKEND / "scripts" / "data" / "minor_inspection"
SOURCE_JSON = DATA / "m2hr_3phase_v1.json"
M1HR_JSON = DATA / "m1hr_3phase_v1.json"

_spec = importlib.util.spec_from_file_location("build_minor_inspection_seed", BACKEND / "scripts" / "build_minor_inspection_seed.py")
generator = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(generator)


def load_source(path: Path = SOURCE_JSON) -> dict:
    return generator.load(path)


def seed_section(db, path: Path, section_id: int, section_code: str, prefix: str, technology: str = "3_PHASE",
                 declare_complete: bool = False, stage_configuration_row: bool = True,
                 variant_aware_applicability: bool = False, include_codes=None, exclude_codes=None) -> dict:
    data = generator.load(path)
    equipment_by_code, templates_by_code, fields_by_template = {}, {}, {}
    # Like the generator's --include-codes / --exclude-codes: display order stays the source's own.
    selected = [(order, e) for order, e in enumerate(data["equipment"], start=1)
                if (include_codes is None or e["code"] in include_codes)
                and (exclude_codes is None or e["code"] not in exclude_codes)]
    for order, e in selected:
        eq = MinorInspectionEquipment(section_id=section_id, technology=technology, source_code=e["code"],
                                      source_code_is_printed=e["code_is_printed"], name=e["name"],
                                      display_order=order, is_active=True, loco_models=e.get("loco_models"))
        db.add(eq)
        db.flush()
        equipment_by_code[e["code"]] = eq
        templates_by_code[e["code"]] = {}
        for perf in e["performas"]:
            tpl = ChecksheetTemplate(template_code=generator.template_code(prefix, e, perf), version=1, equipment_id=None,
                                     section_id=section_id, technology=technology,
                                     template_name=generator.template_name(section_code, e, perf), is_active=True,
                                     minor_inspection_equipment_id=eq.id, minor_inspection_performa_variant=perf["variant"])
            db.add(tpl)
            db.flush()
            templates_by_code[e["code"]][perf["key"]] = tpl
            by_order, fields = {}, []
            for c in perf["checkpoints"]:
                f = TemplateField(template_id=tpl.id, field_key=f"cp_{c['display_order']:02d}", field_label=c["activity"],
                                  field_type="group" if c["is_group"] else "text", display_order=c["display_order"],
                                  required=not c["is_group"], standard_value=c.get("standard"), page_number=1,
                                  is_active=True,
                                  parent_field_id=by_order[c["parent_order"]].id if c["parent_order"] is not None else None)
                db.add(f)
                db.flush()
                by_order[c["display_order"]] = f
                cp = MinorInspectionCheckpoint(minor_inspection_equipment_id=eq.id, template_field_id=f.id, template_id=tpl.id,
                                               source_serial_no=c.get("sr"), source_schedule_label=c.get("sch"),
                                               source_page=c["page"], display_order=c["display_order"], is_active=True)
                db.add(cp)
                db.flush()
                for v in c["variants"]:
                    db.add(MinorInspectionCheckpointSchedule(checkpoint_id=cp.id, schedule_variant=v))
                fields.append(f)
            for mf in perf["instance_fields"]:
                field = TemplateField(template_id=tpl.id, field_key=f"meta_{mf['key'].lower()}", field_label=mf["label"],
                                      field_type="text", display_order=mf["display_order"] - 1000, required=False,
                                      standard_value=None, help_text=mf.get("help"), page_number=1, is_active=True)
                db.add(field)
                db.flush()
                db.add(MinorInspectionInstanceField(template_id=tpl.id, template_field_id=field.id,
                                                   source_group_label=mf.get("group"), source_prompt=mf["prompt"],
                                                   source_page=mf.get("page"), display_order=mf["display_order"]))
            fields_by_template[tpl.id] = fields
            # Mirrors --variant-aware-applicability: only the variants with at least one applicable result.
            variants = generator.template_variants(perf) if variant_aware_applicability else MINOR_RUNTIME_VARIANTS
            for v in variants:
                db.add(ChecksheetTemplateApplicability(template_id=tpl.id, schedule_family="MINOR", schedule_variant=v,
                                                       workflow_stage_type="SCHEDULE_INSPECTION",
                                                       is_required=e["required"], is_active=True))
    # Mirrors the generated migration: a seed run with --no-stage-configuration-row (M1-HR
    # CONVENTIONAL) introduces no row at all, and a missing row reads as FALSE exactly like one.
    if stage_configuration_row and db.get(MinorInspectionStageConfiguration, technology) is None:
        db.add(MinorInspectionStageConfiguration(technology=technology, all_required_sections_configured=declare_complete))
    db.commit()
    return {"data": data, "equipment": equipment_by_code, "templates_by_performa": templates_by_code,
            "fields_by_template": fields_by_template,
            # single-performa convenience (M2-HR style): code -> template
            "templates": {code: next(iter(t.values())) for code, t in templates_by_code.items()}}


def seed_m2hr(db, section_id: int, technology: str = "3_PHASE", declare_complete: bool = False) -> dict:
    return seed_section(db, SOURCE_JSON, section_id, "M2-HR", "MINSP-M2HR-3PH", technology, declare_complete)


def seed_m1hr(db, section_id: int, technology: str = "3_PHASE", declare_complete: bool = False) -> dict:
    return seed_section(db, M1HR_JSON, section_id, "M1-HR", "MINSP-M1HR-3PH", technology, declare_complete)


def assert_source_generated_and_admin_managed(db, templates) -> int:
    """Every template is marked source-generated (provenance), is editable by an Admin, stays closed to
    other roles, and carries no active Minor requirement with nothing to fill. Returns the count."""
    from types import SimpleNamespace

    import pytest
    from fastapi import HTTPException

    from app.services.minor_template_authoring import empty_minor_requirements
    from app.services.source_controlled_templates import assert_admin_for_source_generated

    n = 0
    for tpl in templates:
        assert tpl.is_source_controlled is True, tpl.template_code
        assert_admin_for_source_generated(db, tpl.id, SimpleNamespace(role="Admin"))
        for role in ("Supervisor", "Technician"):
            with pytest.raises(HTTPException) as refused:
                assert_admin_for_source_generated(db, tpl.id, SimpleNamespace(role=role))
            assert refused.value.status_code == 403
        assert empty_minor_requirements(db, tpl.id) == [], tpl.template_code
        n += 1
    return n
