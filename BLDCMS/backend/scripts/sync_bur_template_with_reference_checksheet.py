"""
Synchronizes the M2-HR Auxiliary Converter (BUR) template (checksheet_templates.id == BUR_TEMPLATE_ID)
with the physically filled reference checksheet supplied for this equipment (TRS/ELS/BL/M2HR/3
Phase/Auxiliary Converter/Check sheet/2, as per SMI-332 & TC 142 Rev 1, Loco 37684, updated
27/01/2026), so every checking point S.No. 1-27 on that document is represented, correctly typed,
and in document order.

Run once: `venv/bin/python scripts/sync_bur_template_with_reference_checksheet.py`

Why NOT a full delete-and-rebuild (unlike scripts/sync_tmb_template_with_reference_checksheet.py,
which explicitly only did that because zero checksheet_value rows existed for that template at the
time): this template already has 2 real submitted checksheets (ids 153, 162) whose values reference
EVERY one of its 41 fields. A hard DELETE on any of those fields would raise a ForeignKeyViolation
on checksheet_value.field_id. Instead this script follows
app.services.template_field_service.delete_field's own established convention for a field that must
be removed but is in use: archive it (is_active=False, is_deleted=True, deleted_at=now) rather than
deleting the row - historical checksheets keep reading it fine via a direct FK lookup (see
checksheet_service._serialize_detail), while get_fields_by_template (template editing) and
checksheet_template_service._compose_fields (new checksheets) both already filter archived fields
out.

Fields whose meaning is unchanged from the reference document are updated in place (same id) -
this preserves checksheet_value continuity perfectly, exactly as intended by is_deleted's own
docstring in the schema.

Changes made, comparing the live production fields against the reference document:
  - REMOVED (archived, not in the document's 27 numbered checking points):
      blower_fans_check ("Check the Working of Blower Fans...")
      focs_db_loss_meter ("Check the FOCs of Auxiliary Converter with DB Loss Meter")
      gasket_dc_link_capacitor_bank (the document's point 13 only covers Rectifier/Inverter/
        Battery Charger gaskets now, not a separate DC Link Capacitor Bank gasket checkpoint)
  - REMOVED from Must Change Items (the document lists only 2 items, not 4):
      gasket_dc_link_capacitor
      gasket_rectifier_inverter_battery_charger_module
  - ADDED:
      mfg (header field - the document shows "MFG: FBB/2024" as distinct from "Make: ALSTOM")
      condition_checking_churning_fans (document's new point 27, "Condition checking of Churning
        Fans (BHEL)" - not present in the template at all before)
  - RESTRUCTURED: dc_link_capacitance_value (point 14) - the document now asks for actual recorded
    capacitor readings from TWO separate 4-capacitor banks (Hirect and BHEL), not just a Checked/
    Not Checked confirmation. Converted from a single `select` field into a `group` with 8
    `number` leaf fields (Hirect Capacitor 1-4 Value, BHEL Capacitor 1-4 Value), none required -
    plain `number`, not `numeric_range`, because the two brands' expected magnitudes differ by
    orders of magnitude (BHEL DC link bank: 15 milliFarad +-20%, i.e. 12-18 mF; ATIL/Hirect
    snubber: 0.47 microFarad +-10%) so a single numeric range would be meaningless across brands -
    the applicable spec is recorded in the group's own authority_reference text instead, exactly
    as the document itself presents it.
  - UPDATED (label wording made more complete/faithful to the document, same field id/meaning):
      inspect_cubicle_mechanical_electrical, security_bolted_terminals_rectifier_inverter,
      cable_ties_ofc_condition
  - "Make" options: added ALSTOM (the document's actual filled sample uses it, and it was not
    previously in the ABB/ATIL/BHEL/CGL/HIRECT/MEDHA/SIEMENS list).
  - UNCHANGED (already live-customized beyond the original seed script, not addressed by anything
    in this document, so left exactly as-is): the aux_cubicle group/cub radio pair (a supervisor
    already consolidated the document's separate "Cubical 1"/"Cubical 2" checkboxes into one
    radio choice - this document doesn't call for reverting that), schedule, equip_sr_no,
    received/updated_software_version, remarks, and every checking point not listed above.

NOT added: the document's blank "Modifications in any:" line (distinct from "Remarks:") was left
entirely blank in the actual filled sample, so there's no evidence of real usage to justify adding
a new field for it - flagged for a human decision rather than silently added.

Idempotent: safe to re-run - each field is looked up by field_key and either updated or (for the
two brand-new keys) created only if missing.
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database.database import SessionLocal
from app.models.checksheet_template import ChecksheetTemplate
from app.models.template_field import TemplateField

BUR_TEMPLATE_ID = 162
BUR_EQUIPMENT_ID = 162

FIELDS_TO_ARCHIVE = [
    "blower_fans_check",
    "focs_db_loss_meter",
    "gasket_dc_link_capacitor_bank",
    "gasket_dc_link_capacitor",
    "gasket_rectifier_inverter_battery_charger_module",
]

LABEL_UPDATES = {
    "inspect_cubicle_mechanical_electrical": (
        "Inspect the Cubicle with Respect to Mechanical and Electrical Integrity. Check All "
        "Fixings for Security and Tightness and All Wiring Are Secured, and Insulations Are Not "
        "Damaged, Burnt or Eroded. Visually Inspect All Components for Physical Damage."
    ),
    "security_bolted_terminals_rectifier_inverter": (
        "Check the Security of Bolted Terminals and Mechanical Mounting of Large Modules/"
        "Components of Aux. Rectifier (Rectifier Module) and Aux. Inverter Module"
    ),
    "cable_ties_ofc_condition": (
        "Ensure All Cable Ties Are Tight and Intact OFC Cables Are in Good Condition (BHEL)"
    ),
}


def main():
    db = SessionLocal()
    try:
        template = db.query(ChecksheetTemplate).filter(ChecksheetTemplate.id == BUR_TEMPLATE_ID).first()
        if template is None or template.equipment_id != BUR_EQUIPMENT_ID:
            raise SystemExit(f"Expected template id={BUR_TEMPLATE_ID} to be the BUR (Auxiliary Converter) "
                              f"equipment template - aborting.")

        fields_by_key = {
            f.field_key: f
            for f in db.query(TemplateField).filter(
                TemplateField.template_id == BUR_TEMPLATE_ID,
                TemplateField.is_deleted.is_(False),
            ).all()
        }

        archived = archive_removed_fields(db, fields_by_key)
        updated = apply_label_updates(fields_by_key)
        add_mfg_field(db, fields_by_key)
        add_churning_fan_field(db, fields_by_key)
        restructure_capacitance_field(db, fields_by_key)
        add_alstom_make_option(fields_by_key)
        renumber_display_order(db, template.id)

        db.commit()
        print(f"BUR template (id={template.id}) synchronized with reference checksheet.")
        print(f"  Archived: {archived}")
        print(f"  Label updated: {updated}")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def archive_removed_fields(db, fields_by_key):
    archived = []
    for key in FIELDS_TO_ARCHIVE:
        field = fields_by_key.get(key)
        if field is None:
            continue
        field.is_active = False
        field.is_deleted = True
        field.deleted_at = datetime.now(timezone.utc)
        archived.append(key)
        del fields_by_key[key]
    return archived


def apply_label_updates(fields_by_key):
    updated = []
    for key, new_label in LABEL_UPDATES.items():
        field = fields_by_key.get(key)
        if field is None:
            continue
        field.field_label = new_label
        updated.append(key)
    return updated


def add_mfg_field(db, fields_by_key):
    if "mfg" in fields_by_key:
        return
    equip_sr_no = fields_by_key.get("equip_sr_no")
    field = TemplateField(
        template_id=BUR_TEMPLATE_ID,
        field_key="mfg",
        field_label="MFG",
        field_type="text",
        display_order=(equip_sr_no.display_order if equip_sr_no else 3) + 1,
        required=False,
        page_number=equip_sr_no.page_number if equip_sr_no else 1,
    )
    db.add(field)
    db.flush()
    fields_by_key["mfg"] = field


def add_churning_fan_field(db, fields_by_key):
    if "condition_checking_churning_fans" in fields_by_key:
        return
    anchor = fields_by_key.get("abnormality_damage_address")
    field = TemplateField(
        template_id=BUR_TEMPLATE_ID,
        field_key="condition_checking_churning_fans",
        field_label="Condition Checking of Churning Fans (BHEL)",
        field_type="select",
        display_order=(anchor.display_order if anchor else 36) + 1,
        required=False,
        standard_value="Checked",
        options="Checked, Not Applicable",
        page_number=anchor.page_number if anchor else 1,
    )
    db.add(field)
    db.flush()
    fields_by_key["condition_checking_churning_fans"] = field


def restructure_capacitance_field(db, fields_by_key):
    group = fields_by_key.get("dc_link_capacitance_value")
    if group is None:
        return

    group.field_type = "group"
    # Kept under template_fields.field_label's 255-char limit - the procedural detail (how to
    # clean the terminal insulators) moved to help_text (unlimited length) instead.
    group.field_label = (
        "Check the Value of DC Link Capacitance Bank (In BHEL), Battery Charger Capacitance and "
        "Snubber Capacitance (In ATIL) & Record It and Ensure Within Permissible Range."
    )
    group.help_text = (
        "Remove dust deposits on the terminal insulators of the capacitors by blowing/brushing "
        "with a metallic brush or by rubbing with a cloth."
    )
    group.authority_reference = (
        "DC link capacitance bank in BHEL STD: 15 Milli Farad +-20% (i.e. between 12 and 18 Milli "
        "Farad). Snubber capacitors in ATIL (Hirect) STD: 0.47 microFarad +-10%."
    )
    group.standard_value = None
    group.options = None
    group.negative_values = None

    # The document shows TWO separate 4-capacitor banks under this point - "Hirect" and "BHEL" -
    # not one bank of 4. Corrected after an initial pass (which only modeled 4 generic
    # "Capacitor N Value" leaves) once a real technician had already submitted a checksheet
    # against those 4 fields with real readings (checksheet id 205, values 0.46/0.47/0.45/0.45,
    # consistent with the ATIL/Hirect 0.47 microFarad spec) - those 4 fields are relabeled as the
    # Hirect bank in place (preserving that real data's field mapping) rather than archived, and
    # the BHEL bank is added fresh alongside them. None of the 8 are required, per the document.
    existing_children = {
        f.field_key: f
        for f in fields_by_key.values()
        if f.parent_field_id == group.id
    }
    for i in range(1, 5):
        key = f"dc_link_capacitance_value_cap{i}"
        label = f"Hirect Capacitor {i} Value"
        if key in existing_children:
            existing_children[key].field_label = label
            continue
        child = TemplateField(
            template_id=BUR_TEMPLATE_ID, field_key=key, field_label=label, field_type="number",
            display_order=group.display_order, required=False, parent_field_id=group.id,
            page_number=group.page_number,
        )
        db.add(child)
        db.flush()
        fields_by_key[key] = child

    for i in range(1, 5):
        key = f"dc_link_capacitance_value_bhel_cap{i}"
        if key in existing_children:
            continue
        child = TemplateField(
            template_id=BUR_TEMPLATE_ID, field_key=key, field_label=f"BHEL Capacitor {i} Value",
            field_type="number", display_order=group.display_order, required=False,
            parent_field_id=group.id, page_number=group.page_number,
        )
        db.add(child)
        db.flush()
        fields_by_key[key] = child


def add_alstom_make_option(fields_by_key):
    make = fields_by_key.get("make")
    if make is None or not make.options:
        return
    options = [o.strip() for o in make.options.split(",")]
    if "ALSTOM" in options:
        return
    options.append("ALSTOM")
    make.options = ",".join(sorted(options))


# Exact document order: header fields, then S.No. 1-27, then Must Change Items (+ its remaining
# children), then Remarks. New leaf children (capacitor 1-4) sort immediately after their parent.
DOCUMENT_ORDER_KEYS = [
    "schedule", "make", "equip_sr_no", "mfg", "received_software_version",
    "updated_software_version", "aux_cubicle", "cub",
    "visual_inspect_insulators", "visual_inspect_mounting_hardware", "visual_check_electronic_cards",
    "visual_check_voltage_indicator", "clean_inside_cabinets_vacuum", "cleaning_heat_sink_duct_aux",
    "remove_dust_insulation_heat_convection", "inspect_cubicle_mechanical_electrical",
    "electronics_cards_physical_integrity", "tightness_dust_cables_busbar_cts_pts",
    "security_bolted_terminals_rectifier_inverter", "aux_converter_base_mounting_tightness",
    "gasket_rectifier_inverter_battery_charger", "dc_link_capacitance_value",
    "dc_link_capacitance_value_cap1", "dc_link_capacitance_value_cap2",
    "dc_link_capacitance_value_cap3", "dc_link_capacitance_value_cap4",
    "dc_link_capacitance_value_bhel_cap1", "dc_link_capacitance_value_bhel_cap2",
    "dc_link_capacitance_value_bhel_cap3", "dc_link_capacitance_value_bhel_cap4",
    "tightness_3phase_couplers", "mov_check_replace", "vlu_discharge_resistor_overheating",
    "cubicle_doors_covers_lock", "tightness_of_cards", "tightness_components_modules",
    "earthing_connections_check", "earth_cables_check", "tightness_control_power_cables_couplers",
    "mvb_connections_cables_check", "cable_ties_ofc_condition", "abnormality_damage_address",
    "condition_checking_churning_fans",
    "must_change_items", "internal_cooling_churning_fan", "seals_aux_converter_cabinets",
    "remarks",
]


def renumber_display_order(db, template_id):
    fields = {
        f.field_key: f
        for f in db.query(TemplateField).filter(
            TemplateField.template_id == template_id,
            TemplateField.is_deleted.is_(False),
        ).all()
    }
    missing = set(fields) - set(DOCUMENT_ORDER_KEYS)
    if missing:
        raise SystemExit(f"DOCUMENT_ORDER_KEYS is missing active field key(s): {missing}")
    for order, key in enumerate(DOCUMENT_ORDER_KEYS, start=1):
        if key in fields:
            fields[key].display_order = order
    db.flush()


if __name__ == "__main__":
    main()
