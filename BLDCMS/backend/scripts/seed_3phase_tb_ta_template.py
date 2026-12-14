"""
=========================== EXECUTION AUTHORIZED ===========================
This script creates ONLY the `checksheet_templates` row and its `template_fields` - it never
touches `checksheet_template_applicability` (see checksheet_template_applicability's own Phase 2
docstring for why that table is separate). A template with zero applicability rows is UNREACHABLE
by resolve_applicable_templates (app/services/checksheet_template_applicability_service.py) - so
even after this script runs, the new template is completely inert: no checksheet screen, Android
flow, or Operations Dashboard work-package will surface it. Applicability rows for TEST_BEFORE and
TEST_AFTER (both pointing at this same template_id, per the shared-template design established
with the business) remain a deliberately separate, later, human-approved step - NOT part of this
script.

Running `python scripts/seed_3phase_tb_ta_template.py` executes run_seed() directly. It is
transactional (template + all fields commit together or not at all) and existence-guarded: if a
'3PH-TBTA' template already exists it aborts loudly (TemplateAlreadyExistsError) rather than
overwriting or duplicating anything, so accidental re-execution is safe.
==================================================================================

Seeds the shared 3-Phase "Test Before / Test After" checksheet template - one `checksheet_templates`
row and its `template_fields`, derived MECHANICALLY from
scripts/data/3phase_tb_ta_template_model.csv (120 rows extracted verbatim from the approved
Western Railway "3 PHASE LOCO TEST BEFORE / AFTER PROFORMA").

Structural facts (established with the business - see the Module brief this script was written
against):
  - IA / IB / IC all share this SAME template. Schedule variant is visit context only; no
    per-variant content is created here.
  - TEST_BEFORE and TEST_AFTER share this ONE template_id (the source proforma's own two value
    columns, "Pre Testing" / "Final Testing", are proof they are structurally identical) - they
    remain separate checksheet rows (see app/models/checksheet_header.py's workflow_stage_type),
    each independently editable. This script creates the template once; applicability rows for
    both stages (added later, NOT by this script) both point at the same template_id.
  - technology = '3_PHASE' (verified live against the database - NOT '3PHASE').
  - equipment_id = NULL, section_id = 18 (verified live: `SELECT id, name FROM sections WHERE
    id = 18` = SHIFT) - this is a section-wide "common page" template, exactly like the M6-HR
    common template (see checksheet_template.py's own Module 29.5 docstring on equipment_id NULL).
  - Groups are the source's own 5 structurally-separated blocks (BLOCK_1..BLOCK_5) - the CSV's own
    group_key column. field_key (the stable machine identifier, e.g. "block_1") is derived
    directly from group_key and left untouched; field_label (the human-visible display title) uses
    the approved names in _BLOCK_DISPLAY_TITLES below instead of the raw "BLOCK_n" token. There is
    NO distinct Bogie group (the one row whose testing-time cell mentions "Bogie", BLOCK_4 SN 21,
    stays inside BLOCK_4 - see _ANOMALY_OVERRIDES below), and Electrical/Pneumatic are not split
    into separate top-level sections beyond the source's own 5 blocks.
  - SIGNATURE rows (group_key == "SIGNATURE") are excluded - not template fields, per the CSV's
    own flags column ("OUT OF FIELD SCOPE - handled by existing signature architecture").
  - Model-dependent standards (BC pressure / auto-brake timing differ per WAP-5/WAP-7/WAG-9) are
    preserved verbatim as this field's standard_value TEXT, never split into per-model templates
    and never collapsed into one invented numeric range.
  - Source anomalies (sub-item "d" absent from SN 20 in BLOCK_1; the VCB row's readings not being
    listed in sub_readings_columns; the two "N-cell grid" rows) are preserved exactly as the CSV
    documents them and flagged in this field's help_text - never silently corrected or
    back-filled. See _ANOMALY_OVERRIDES.

Mechanical derivation rules (applied uniformly to every CSV row - see build_field_specs, the pure,
DB-free function that implements them; a test can call it directly to check the exact field count
without touching any database):
  1. A row whose proposed_field_type is exactly "group" becomes a group TemplateField (a source
     sub-header, e.g. BLOCK_1 SN 8 "Air Dryer working to be check.") - its own display_order slot
     is reserved, and subsequent rows sharing its (group_key, source_sn) become its children.
  2. Every other row becomes one or more leaf TemplateField rows:
       - if sub_readings_columns contains "; ", split on it and create one leaf per token (field
         label / field_key both carry the token) - e.g. "Cab1; Cab2" -> two leaves.
       - if sub_readings_columns matches the literal pattern "<label> (<N>-cell grid)" (BLOCK_2
         HOG1/HOG2), create N leaves named "<label> - Cell 1".."<label> - Cell N", flagged
         ambiguous in help_text (see _ANOMALY_OVERRIDES's own comment on why this can't be
         resolved any more precisely than the source itself is).
       - otherwise (including a single descriptive token like "Both Cab", or no sub_readings_columns
         at all) the row becomes exactly ONE leaf field.
  3. A leaf's parent is the most recently opened group TemplateField that shares its (group_key,
     source_sn) - or, if none, the block's own top-level BLOCK_n group.
  4. field_key is deterministic: f"{block_slug}_sn{source_sn}{source_sub or ''}" plus a
     slugified reading-token suffix when the row expands into multiple leaves, e.g.
     "block_1_sn20c_cab1" / "block_1_sn20c_cab2". Rows with no source_sn (BLOCK_2's readings grid)
     key off a slug of checkpoint_text_verbatim instead.
  5. display_order is assigned strictly in CSV row order (source order preserved), incrementing
     once per TemplateField row created (both leaves and group headers consume a slot).

_ANOMALY_OVERRIDES below is NOT free-form editorial invention - every entry quotes/paraphrases the
CSV's own `flags` column for that exact row and only changes how MANY leaf fields a row expands
into (never the standard/range/unit text itself, which is always taken verbatim from the CSV).
"""
import csv
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CSV_PATH = Path(__file__).resolve().parent / "data" / "3phase_tb_ta_template_model.csv"

TECHNOLOGY = "3_PHASE"
SECTION_ID = 18  # SHIFT - verified live: SELECT id, name FROM sections WHERE id = 18
TEMPLATE_CODE = "3PH-TBTA"
TEMPLATE_NAME = "3 Phase Loco Test Before / Test After"
TEMPLATE_DESCRIPTION = (
    "Shared Test Before / Test After checksheet for 3-Phase locomotives (Minor IA/IB/IC), "
    "extracted verbatim from the Western Railway '3 PHASE LOCO TEST BEFORE / AFTER PROFORMA'. "
    "One template_id serves both the TEST_BEFORE and TEST_AFTER workflow stages."
)

# Documented, CSV-sourced exceptions to the generic "split on sub_readings_columns" rule -
# every key below is (group_key, source_sn, source_sub) from the CSV, every value is the literal
# reading-token list to use instead, and every comment quotes that row's own `flags` cell.
_ANOMALY_OVERRIDES: dict[tuple[str, str, str], list[str]] = {
    # BLOCK_3 SN 4 "VCB counting No./ Pressure in kg/cm2": sub_readings_columns is empty in the
    # source, but the checkpoint text and the row's own flags ("two distinct readings: count and
    # pressure") name two readings directly - both names are taken verbatim from the CSV's own
    # checkpoint_text_verbatim ("counting No." / "Pressure"), nothing invented.
    ("BLOCK_3", "7", ""): ["Counting No.", "Pressure"],
}

# Approved human-readable display titles for the 5 top-level source blocks. These replace ONLY
# the generic BLOCK_1..BLOCK_5 display label (field_label) - the stable machine identifier
# (field_key, e.g. "block_1") is derived from the CSV's own group_key and is left untouched, so
# nothing that references these groups by key is affected. Order, nesting, checkpoint text,
# standards, and display_order are all independent of this mapping.
_BLOCK_DISPLAY_TITLES: dict[str, str] = {
    "BLOCK_1": "Pneumatic / Air Brake Checks",
    "BLOCK_2": "Operational Readings & Standard Values",
    "BLOCK_3": "Electrical / Cab Checks",
    "BLOCK_4": "Contactors, Motors, Cooling & Brake Tests",
    "BLOCK_5": "Safety, HOG & Simulation Checks",
}

_GRID_PATTERN = re.compile(r"^(.*?)\s*\((\d+)-cell grid\)$")


def _slugify(text: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")
    return slug[:max_len].strip("_") or "field"


def _base_field_key(row: dict, block_slug: str, seen_keys: set[str]) -> str:
    sn, sub = row["source_sn"].strip(), row["source_sub"].strip()
    if sn:
        key = f"{block_slug}_sn{sn}{sub}"
    else:
        key = f"{block_slug}_{_slugify(row['checkpoint_text_verbatim'])}"
    # Guards against any residual collision (e.g. two no-SN rows slugifying to the same text) -
    # deterministic given a fixed CSV, since it only depends on row order.
    candidate = key
    n = 2
    while candidate in seen_keys:
        candidate = f"{key}_{n}"
        n += 1
    seen_keys.add(candidate)
    return candidate


def _reading_tokens(row: dict) -> list[str] | None:
    key = (row["group_key"].strip(), row["source_sn"].strip(), row["source_sub"].strip())
    if key in _ANOMALY_OVERRIDES:
        return _ANOMALY_OVERRIDES[key]

    raw = row["sub_readings_columns"].strip()
    if not raw:
        return None

    grid_match = _GRID_PATTERN.match(raw)
    if grid_match:
        label, count = grid_match.group(1), int(grid_match.group(2))
        return [f"{label} - Cell {i}" for i in range(1, count + 1)]

    if ";" in raw:
        return [tok.strip() for tok in raw.split(";") if tok.strip()]

    # A single descriptive token (e.g. "Both Cab") - not an enumerable split, stays one field.
    return None


def build_field_specs(csv_path: Path = CSV_PATH) -> list[dict]:
    """Pure, DB-free function: reads the CSV and returns the ordered list of TemplateField specs
    (dicts) this seed would create, per the mechanical rules in this module's own docstring. Kept
    separate from run_seed() so tests/verification can check the exact field count and structure
    without ever importing SQLAlchemy models or touching a database."""
    with open(csv_path, newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["group_key"].strip() and r["group_key"].strip() != "SIGNATURE"]

    specs: list[dict] = []
    seen_keys: set[str] = set()
    display_order = 0

    current_block_key = None
    block_group_key = None
    # open_subgroups[(group_key, source_sn)] = field_key of the currently open sub-group, so a
    # later row with a matching (group_key, source_sn) but non-empty source_sub attaches to it.
    open_subgroups: dict[tuple[str, str], str] = {}

    for row in rows:
        group_key = row["group_key"].strip()
        if group_key != current_block_key:
            # New source block - open its own top-level group. field_label is the CSV's own
            # neutral group_key verbatim (e.g. "BLOCK_1") - never renamed/invented.
            display_order += 1
            block_group_key = f"{group_key.lower()}"
            specs.append({
                "field_key": block_group_key,
                "field_label": _BLOCK_DISPLAY_TITLES.get(group_key, group_key),
                "field_type": "group",
                "display_order": display_order,
                "required": False,
                "parent_key": None,
                "help_text": row["group_source_note"].strip() or None,
            })
            seen_keys.add(block_group_key)
            current_block_key = group_key
            open_subgroups = {}

        block_slug = group_key.lower()
        sn, sub = row["source_sn"].strip(), row["source_sub"].strip()
        proposed_type = row["proposed_field_type"].strip()
        # Strip a "... x<N>" reading-count suffix (e.g. "numeric_range x4") down to the real
        # field_type - the count is redundant with the actual number of leaves this row expands
        # into (rule 2 above), never a distinct type of its own.
        field_type = re.split(r"\s+x\d+$", proposed_type)[0].strip() or "text"

        parent_key = open_subgroups.get((group_key, sn), block_group_key)

        if field_type == "group":
            display_order += 1
            own_key = _base_field_key(row, block_slug, seen_keys)
            specs.append({
                "field_key": own_key,
                "field_label": row["checkpoint_text_verbatim"].strip(),
                "field_type": "group",
                "display_order": display_order,
                "required": False,
                "parent_key": parent_key,
                "standard_value": row["stated_standard_or_range"].strip() or None,
                "help_text": row["flags"].strip() or None,
            })
            open_subgroups[(group_key, sn)] = own_key
            continue

        tokens = _reading_tokens(row)
        base_key = _base_field_key(row, block_slug, seen_keys)
        label = row["checkpoint_text_verbatim"].strip()
        unit = row["unit"].strip() or None
        standard = row["stated_standard_or_range"].strip() or None
        help_text = row["flags"].strip() or None

        if tokens is None:
            display_order += 1
            specs.append({
                "field_key": base_key,
                "field_label": label,
                "field_type": field_type,
                "display_order": display_order,
                "required": True,
                "parent_key": parent_key,
                "unit": unit,
                "standard_value": standard,
                "help_text": help_text,
            })
        else:
            for token in tokens:
                display_order += 1
                specs.append({
                    "field_key": f"{base_key}_{_slugify(token, max_len=20)}",
                    "field_label": f"{label} — {token}",
                    "field_type": field_type,
                    "display_order": display_order,
                    "required": True,
                    "parent_key": parent_key,
                    "unit": unit,
                    "standard_value": standard,
                    "help_text": help_text,
                })

    return specs


class TemplateAlreadyExistsError(RuntimeError):
    """Raised when a '3PH-TBTA' template already exists. run_seed() never overwrites or duplicates
    an existing template - this is the explicit, loud guard against accidental double-execution.
    """


def run_seed() -> None:
    """Transactional, existence-guarded on template_code. If a '3PH-TBTA' template already exists,
    this ABORTS with TemplateAlreadyExistsError and touches nothing - it never silently reuses,
    overwrites, or duplicates. On any failure partway through, the whole transaction rolls back:
    either the template row AND all of its template_fields commit together, or neither does.
    Deliberately never touches checksheet_template_applicability - see this module's header
    comment; the new template remains completely inert (unreachable by
    resolve_applicable_templates) until a later, separate, human-approved step adds applicability
    rows for TEST_BEFORE / TEST_AFTER.

    Uses the application's own DB session factory (app.database.database.SessionLocal) - the
    normal app config, not a hand-rolled connection string.
    """
    from app.database.database import SessionLocal
    from app.models.checksheet_template import ChecksheetTemplate
    from app.models.template_field import TemplateField

    specs = build_field_specs()

    db = SessionLocal()
    try:
        existing = db.query(ChecksheetTemplate).filter(ChecksheetTemplate.template_code == TEMPLATE_CODE).first()
        if existing is not None:
            raise TemplateAlreadyExistsError(
                f"Refusing to run: a template with template_code='{TEMPLATE_CODE}' already exists "
                f"(id={existing.id}). This seed never overwrites or duplicates an existing "
                f"template - if a re-seed is genuinely intended, that template must be reviewed "
                f"and removed deliberately first, outside this script."
            )

        template = ChecksheetTemplate(
            template_code=TEMPLATE_CODE,
            version=1,
            equipment_id=None,
            section_id=SECTION_ID,
            technology=TECHNOLOGY,
            template_name=TEMPLATE_NAME,
            description=TEMPLATE_DESCRIPTION,
            is_active=True,
        )
        db.add(template)
        db.flush()

        key_to_id: dict[str, int] = {}
        group_count = 0
        leaf_count = 0
        for spec in specs:
            spec = dict(spec)
            parent_key = spec.pop("parent_key")
            field = TemplateField(
                template_id=template.id,
                page_number=1,
                parent_field_id=key_to_id.get(parent_key) if parent_key else None,
                **spec,
            )
            db.add(field)
            db.flush()
            key_to_id[spec["field_key"]] = field.id
            if spec["field_type"] == "group":
                group_count += 1
            else:
                leaf_count += 1

        db.commit()
        print(
            "3-Phase TB/TA template seeded successfully:\n"
            f"  template_id      = {template.id}\n"
            f"  template_code    = {template.template_code}\n"
            f"  technology       = {template.technology}\n"
            f"  section_id       = {template.section_id}\n"
            f"  equipment_id     = {template.equipment_id!r}\n"
            f"  total fields     = {len(specs)}\n"
            f"  group fields     = {group_count}\n"
            f"  leaf fields      = {leaf_count}\n"
            "  applicability rows created = 0 (deliberately none - template is inert until a "
            "later, separate step)"
        )
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    run_seed()
