from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.database.base import Base

# Controlled vocabulary - kept here (not just in the migration) so app code and tests share one
# source of truth for what's valid, without needing a live DB round-trip to find out.
#
# schedule_family is MINOR-only for now: no other schedule family (e.g. MAJOR) has any defined
# meaning anywhere in this project yet - see the BL-DCMS Phase 1 architecture review. Adding one
# later is a small additive migration (new CHECK constraint value + this tuple), not a redesign.
VALID_SCHEDULE_FAMILIES = ("MINOR",)

# Minor schedule variants only (migration 026 added IA0/IC0 - distinct variants, exact-match
# resolved, never aliases of IA/IC).
VALID_SCHEDULE_VARIANTS = ("IA", "IA0", "IB", "IC", "IC0")

# The three active Operations Dashboard workflow stages this integration targets. Deliberately
# excludes SPECIAL_CHECKING, which is legacy/inactive there (see that project's Phase 3D scope
# correction) and is not part of what BL-DCMS needs to resolve applicability against. Also
# deliberately does not include TEST_BEFORE/TEST_AFTER-as-schedule-variants confusion: these are
# workflow stages, not Minor schedule variants (IA/IB/IC) - the two axes are independent.
VALID_WORKFLOW_STAGE_TYPES = ("TEST_BEFORE", "SCHEDULE_INSPECTION", "TEST_AFTER")


class ChecksheetTemplateApplicability(Base):
    """Maps a checksheet_templates row to the (schedule_family, schedule_variant,
    workflow_stage_type) combinations it's required or optional for - the dimension
    checksheet_templates itself has never modeled (it only knows equipment/section/technology/
    maintenance_type). One template may map to several combinations (e.g. the same template
    required for both IA and IB SCHEDULE_INSPECTION), so this is a separate table rather than
    more nullable columns on checksheet_templates - a single set of columns there couldn't
    express that many-to-many relationship without either duplicating the template row or
    losing it.

    Deliberately does NOT duplicate locomotive technology, section_id, or equipment_id: all
    three are already fixed, unambiguous properties of the checksheet_templates row a mapping
    points to (its `technology` column; its `equipment_id`/`section_id` per the existing
    equipment-specific vs section-wide "common page" distinction from Module 29.5) - resolving
    those dimensions is a join to checksheet_templates, not a second copy of the same data here.
    """

    __tablename__ = "checksheet_template_applicability"
    __table_args__ = (
        UniqueConstraint(
            "template_id",
            "schedule_family",
            "schedule_variant",
            "workflow_stage_type",
            name="uq_applicability_identity",
        ),
        CheckConstraint(
            "schedule_family IN ('MINOR')",
            name="chk_applicability_schedule_family",
        ),
        CheckConstraint(
            "schedule_variant IN ('IA', 'IA0', 'IB', 'IC', 'IC0')",
            name="chk_applicability_schedule_variant",
        ),
        CheckConstraint(
            "workflow_stage_type IN ('TEST_BEFORE', 'SCHEDULE_INSPECTION', 'TEST_AFTER')",
            name="chk_applicability_workflow_stage_type",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    template_id = Column(
        Integer,
        ForeignKey("checksheet_templates.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    schedule_family = Column(String(20), nullable=False)
    schedule_variant = Column(String(20), nullable=False)
    workflow_stage_type = Column(String(30), nullable=False)

    # No column-level default: every mapping is entered deliberately by an Admin (this table is
    # never auto-seeded), and a silently-defaulted required/optional value on a checklist gate is
    # exactly the kind of mistake worth making impossible to make by accident. The API layer
    # (ChecksheetTemplateApplicabilityCreate) requires this explicitly for the same reason.
    is_required = Column(Boolean, nullable=False)

    # Soft-deactivate, consistent with checksheet_templates.is_active / template_fields.is_active
    # elsewhere in this codebase - a mapping is retired by flipping this, never deleted, so
    # historical checksheets created under it stay explicable.
    is_active = Column(Boolean, nullable=False, default=True)

    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    template = relationship("ChecksheetTemplate")
