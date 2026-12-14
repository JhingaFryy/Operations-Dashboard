"""
=========================== EXECUTION AUTHORIZED ===========================
Staged Minor Schedule rollout - Step 3: populate `checksheet_template_applicability` for the
shared 3-Phase TEST_BEFORE / TEST_AFTER template (template_code='3PH-TBTA', seeded earlier by
scripts/seed_3phase_tb_ta_template.py). That script deliberately created ZERO applicability rows
- the template was inert until this later, separate, human-approved step.

This script creates EXACTLY SIX rows:

    3_PHASE + MINOR + {IA, IB, IC} x {TEST_BEFORE, TEST_AFTER}

All six point at the SAME template_id (resolved by template_code at runtime - NEVER hardcoded),
is_required=True, is_active=True. It creates NO SCHEDULE_INSPECTION rows and NO CONVENTIONAL
content of any kind - Minor Inspection applicability remains a deliberately separate, later step
(staged rollout: each of TEST_BEFORE / SCHEDULE_INSPECTION / TEST_AFTER may now be configured
independently - see app/services/checksheet_work_service.py's compute_test_after_availability).

Transactional: all six rows commit together or not at all.

Idempotent:
  - If all six target rows already exist exactly as specified, this is a no-op (prints and exits
    cleanly) - safe to re-run.
  - If some but not all six already exist (a partial/ambiguous prior run), this ABORTS loudly
    without writing anything - that state needs human review, not an automated guess.
  - Otherwise (the expected case: zero of the six exist) it inserts all six inside one
    transaction.

Never touches checksheet_templates.3PH-TBTA itself (its fields are untouched), never creates
SCHEDULE_INSPECTION or Conventional/TI/GC/MAJOR content, never hardcodes template_id 179 or
section_id 18.

Running `python scripts/seed_3phase_tbta_applicability.py` executes run_seed() directly.
==================================================================================
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

TEMPLATE_CODE = "3PH-TBTA"
SCHEDULE_FAMILY = "MINOR"
SCHEDULE_VARIANTS = ("IA", "IB", "IC")
WORKFLOW_STAGE_TYPES = ("TEST_BEFORE", "TEST_AFTER")


class TemplateNotFoundError(RuntimeError):
    """Raised when no active checksheet_templates row has template_code='3PH-TBTA'."""


class PartialApplicabilityStateError(RuntimeError):
    """Raised when some but not all of the six target rows already exist - an ambiguous prior
    state this script refuses to guess about. Nothing is written when this is raised."""


def target_keys(template_id: int) -> list[tuple[int, str, str, str]]:
    """The exact six (template_id, schedule_family, schedule_variant, workflow_stage_type)
    identities this script is authorized to create - nothing else."""
    return [
        (template_id, SCHEDULE_FAMILY, variant, stage)
        for variant in SCHEDULE_VARIANTS
        for stage in WORKFLOW_STAGE_TYPES
    ]


def run_seed() -> None:
    from app.database.database import SessionLocal
    from app.models.checksheet_template import ChecksheetTemplate
    from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability

    db = SessionLocal()
    try:
        template = (
            db.query(ChecksheetTemplate)
            .filter(ChecksheetTemplate.template_code == TEMPLATE_CODE, ChecksheetTemplate.is_active.is_(True))
            .first()
        )
        if template is None:
            raise TemplateNotFoundError(
                f"No active checksheet_templates row with template_code={TEMPLATE_CODE!r} found. "
                "Refusing to guess/hardcode a template_id - run "
                "scripts/seed_3phase_tb_ta_template.py first if it genuinely doesn't exist yet."
            )

        keys = target_keys(template.id)

        existing = (
            db.query(ChecksheetTemplateApplicability)
            .filter(
                ChecksheetTemplateApplicability.template_id == template.id,
                ChecksheetTemplateApplicability.schedule_family == SCHEDULE_FAMILY,
                ChecksheetTemplateApplicability.schedule_variant.in_(SCHEDULE_VARIANTS),
                ChecksheetTemplateApplicability.workflow_stage_type.in_(WORKFLOW_STAGE_TYPES),
            )
            .all()
        )
        existing_keys = {
            (row.template_id, row.schedule_family, row.schedule_variant, row.workflow_stage_type)
            for row in existing
        }

        if existing_keys == set(keys):
            print(
                "All six 3-Phase TB/TA applicability rows already exist exactly as specified - "
                "nothing to do (idempotent no-op).\n"
                f"  template_id = {template.id}\n"
                f"  rows        = {sorted(existing_keys)}"
            )
            return

        if existing_keys:
            raise PartialApplicabilityStateError(
                f"{len(existing_keys)} of the 6 target rows already exist, but not all 6 - "
                f"refusing to write anything. existing={sorted(existing_keys)!r} "
                f"target={sorted(keys)!r}. This ambiguous state needs human review outside this "
                "script before it can be safely re-run."
            )

        new_rows = [
            ChecksheetTemplateApplicability(
                template_id=template.id,
                schedule_family=SCHEDULE_FAMILY,
                schedule_variant=variant,
                workflow_stage_type=stage,
                is_required=True,
                is_active=True,
            )
            for variant in SCHEDULE_VARIANTS
            for stage in WORKFLOW_STAGE_TYPES
        ]
        db.add_all(new_rows)
        db.commit()

        for row in new_rows:
            db.refresh(row)

        print(
            "3-Phase TB/TA applicability seeded successfully:\n"
            f"  template_id   = {template.id} (template_code={TEMPLATE_CODE})\n"
            f"  rows created  = {len(new_rows)}\n"
            + "\n".join(
                f"    id={r.id} schedule_variant={r.schedule_variant} "
                f"workflow_stage_type={r.workflow_stage_type} is_required={r.is_required} "
                f"is_active={r.is_active}"
                for r in new_rows
            )
        )
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    run_seed()
