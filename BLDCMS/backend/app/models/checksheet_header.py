from sqlalchemy import BigInteger, CheckConstraint, Column, Index, Integer, String, ForeignKey, DateTime, Text, text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.database.base import Base


class ChecksheetHeader(Base):
    __tablename__ = "checksheet_header"
    __table_args__ = (
        CheckConstraint(
            "(ta_provisional_at IS NULL AND ta_recheck_confirmed_at IS NULL AND ta_recheck_confirmed_by IS NULL "
            "AND ta_values_basis IS NULL AND ta_evidence_basis IS NULL) "
            "OR workflow_stage_type = 'TEST_AFTER'",
            name="chk_checksheet_ta_recheck_stage",
        ),
        CheckConstraint(
            "(ta_recheck_confirmed_at IS NULL) = (ta_recheck_confirmed_by IS NULL) "
            "AND (ta_recheck_confirmed_at IS NULL "
            "OR (ta_provisional_at IS NOT NULL AND ta_recheck_confirmed_at >= ta_provisional_at))",
            name="chk_checksheet_ta_recheck_consistent",
        ),
        # Mirrors migrations/024_checksheet_family_aware_visit_integration.sql (variant sets widened
        # for IA0/IC0 by migrations/025_minor_variants_ia0_ic0.sql) exactly, so the
        # isolated SQLite test DB (Base.metadata.create_all) enforces the same rules as
        # production. See that migration's header comment for full rationale.
        CheckConstraint(
            "schedule_family IS NULL OR schedule_family IN ('MINOR', 'MAJOR')",
            name="chk_checksheet_schedule_family",
        ),
        CheckConstraint(
            "schedule_variant IS NULL OR schedule_variant IN ('IA', 'IA0', 'IB', 'IC', 'IC0', 'IOH', 'TOH')",
            name="chk_checksheet_schedule_variant",
        ),
        # These three remain the ONLY legal stage values - Major does not get a fourth, invented
        # one, it gets NULL.
        CheckConstraint(
            "workflow_stage_type IS NULL OR workflow_stage_type IN ('TEST_BEFORE', 'SCHEDULE_INSPECTION', 'TEST_AFTER')",
            name="chk_checksheet_workflow_stage_type",
        ),
        # Family-aware coherence. Each branch fully describes one kind of row, so a
        # half-populated row is impossible and a Minor/Major field mix (family MAJOR with a
        # TEST_BEFORE stage, family MINOR with variant IOH) is rejected outright.
        #
        # The explicit "x IS NOT NULL AND x = 'VALUE'" guards are NOT redundant. SQL is
        # three-valued and a CHECK only fails on FALSE - it PASSES on NULL. Written as a bare
        # "schedule_family = 'MINOR'", a row with shed_visit_id set but schedule_family NULL
        # evaluates every branch to NULL, the whole expression to NULL, and is silently ACCEPTED,
        # reintroducing the uncorrelated shape this constraint exists to forbid. The IS NOT NULL
        # guard short-circuits to FALSE instead (FALSE AND NULL is FALSE).
        CheckConstraint(
            "(shed_visit_id IS NULL AND schedule_family IS NULL AND schedule_variant IS NULL "
            " AND workflow_stage_type IS NULL) "
            "OR "
            "(shed_visit_id IS NOT NULL "
            " AND schedule_family IS NOT NULL AND schedule_family = 'MINOR' "
            " AND schedule_variant IS NOT NULL AND schedule_variant IN ('IA', 'IA0', 'IB', 'IC', 'IC0') "
            " AND workflow_stage_type IS NOT NULL "
            " AND workflow_stage_type IN ('TEST_BEFORE', 'SCHEDULE_INSPECTION', 'TEST_AFTER')) "
            "OR "
            "(shed_visit_id IS NOT NULL "
            " AND schedule_family IS NOT NULL AND schedule_family = 'MAJOR' "
            " AND schedule_variant IS NOT NULL AND schedule_variant IN ('IOH', 'TOH') "
            " AND workflow_stage_type IS NULL) "
            # Migration 096: Test Before / Test After recorded BEFORE PPIO planned the visit - the visit and
            # the stage, and NO schedule (none is invented).
            "OR "
            "(shed_visit_id IS NOT NULL AND schedule_family IS NULL AND schedule_variant IS NULL "
            " AND workflow_stage_type IS NOT NULL AND workflow_stage_type IN ('TEST_BEFORE', 'TEST_AFTER'))",
            name="chk_checksheet_visit_family_model",
        ),
        # migrations/028: a Minor Inspection equipment instance is always a visit-correlated MINOR
        # SCHEDULE_INSPECTION checksheet with no legacy equipment, and there is at most ONE per
        # (shed visit, stage, Minor Inspection equipment). TB/TA rows (NULL minor equipment) fall
        # outside the unique index entirely.
        CheckConstraint(
            "minor_inspection_equipment_id IS NULL "
            "OR (equipment_id IS NULL "
            " AND shed_visit_id IS NOT NULL "
            " AND schedule_family IS NOT NULL AND schedule_family = 'MINOR' "
            " AND workflow_stage_type IS NOT NULL AND workflow_stage_type = 'SCHEDULE_INSPECTION')",
            name="chk_checksheet_minor_inspection_identity",
        ),
        Index(
            "uq_checksheet_minor_inspection_instance",
            "shed_visit_id",
            "workflow_stage_type",
            "minor_inspection_equipment_id",
            unique=True,
            # Migration 094: a form superseded by a schedule revision is history and does not block a
            # fresh instance for the new scope.
            postgresql_where=text("minor_inspection_equipment_id IS NOT NULL AND superseded_at IS NULL"),
            sqlite_where=text("minor_inspection_equipment_id IS NOT NULL AND superseded_at IS NULL"),
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    locomotive_id = Column(Integer, ForeignKey("locomotives.id"), nullable=False)

    section_id = Column(Integer, ForeignKey("sections.id"), nullable=False)

    # Module 36: nullable as of migration 012 - sections with no equipment at all (M6-HR) submit
    # checksheets with equipment_id NULL, against a template that is itself equipment_id NULL
    # (see checksheet_templates.equipment_id's own Module 29.5 comment). Every other section's
    # checksheets continue to always set this, unchanged.
    equipment_id = Column(Integer, ForeignKey("equipment.id"), nullable=True)

    template_id = Column(Integer, ForeignKey("checksheet_templates.id"), nullable=False)

    technician_mobile = Column(String(15), nullable=False)

    work_type = Column(String(20))

    # Module 32: which of the locomotive's 6 physical traction motors this checksheet covers
    # (e.g. "TM-1".."TM-6"), and which template variant (e.g. "GC"/"OVERHAUL") was used to fill it
    # in. Both NULL for every equipment other than Traction Motor. Neither participates in the
    # status state machine or any other business logic - pure metadata, stored and displayed the
    # same way work_type already is.
    traction_motor_number = Column(String(20), nullable=True)
    maintenance_type = Column(String(20), nullable=True)

    # BL-DCMS Integration Phase 3: external correlation identifier for Operations Dashboard's
    # shed_visit_id - deliberately NOT a ForeignKey (that table belongs to a different system;
    # see migrations/021's header comment for why no cross-database FK is used even though both
    # currently share one Postgres instance). All four of these stay NULL together ("legacy") or
    # populated together ("integrated") - see chk_checksheet_visit_integration_all_or_none above;
    # never enforced at the Python attribute level, only at the DB constraint and the
    # ChecksheetHeaderCreate/Update Pydantic validators.
    shed_visit_id = Column(BigInteger, nullable=True)
    schedule_family = Column(String(20), nullable=True)
    schedule_variant = Column(String(20), nullable=True)
    workflow_stage_type = Column(String(30), nullable=True)
    # migrations/028: the Minor Inspection equipment this instance is for (new directory).
    minor_inspection_equipment_id = Column(Integer, ForeignKey("minor_inspection_equipment.id"), nullable=True)

    status = Column(String(20), default="DRAFT")

    submitted_at = Column(DateTime)
    submitted_by = Column(Integer, ForeignKey("users.id"), nullable=True)

    approved_at = Column(DateTime)
    approved_by = Column(Integer, ForeignKey("users.id"), nullable=True)

    rejected_at = Column(DateTime)
    rejected_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    rejection_reason = Column(Text)

    last_modified_at = Column(DateTime)
    last_modified_by = Column(Integer, ForeignKey("users.id"), nullable=True)

    # Migration 091 - parallel Test After with mandatory post-inspection recheck (TEST_AFTER only).
    # ta_provisional_at: first time readings were saved while the Schedule Inspection was not yet
    # complete (provisional). ta_recheck_confirmed_at/_by: the post-inspection SHIFT recheck that
    # makes them final. NULL everywhere for every checksheet that predates 091.
    ta_provisional_at = Column(DateTime(timezone=True), nullable=True)
    ta_recheck_confirmed_at = Column(DateTime(timezone=True), nullable=True)
    ta_recheck_confirmed_by = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    # Gate B3: maintenance-state digest of the current readings (NULL = taken before maintenance was
    # complete) and at final submission. Compared with Operations Dashboard's current digest at every gate.
    ta_values_basis = Column(String(64), nullable=True)
    ta_evidence_basis = Column(String(64), nullable=True)
    # Migration 094 (Phase 2B sets them): superseded by schedule revision N - kept, never reopened.
    superseded_at = Column(DateTime(timezone=True), nullable=True)
    superseded_by_revision_id = Column(BigInteger, nullable=True)

    pdf_path = Column(String)

    created_at = Column(DateTime, server_default=func.now())

    locomotive = relationship("Locomotive")
    section = relationship("Section")
    equipment = relationship("Equipment")
    minor_inspection_equipment = relationship("MinorInspectionEquipment")
    template = relationship("ChecksheetTemplate")
    submitted_by_user = relationship("User", foreign_keys=[submitted_by])
    approved_by_user = relationship("User", foreign_keys=[approved_by])
    rejected_by_user = relationship("User", foreign_keys=[rejected_by])
    last_modified_by_user = relationship("User", foreign_keys=[last_modified_by])
    ta_recheck_confirmed_by_user = relationship("User", foreign_keys=[ta_recheck_confirmed_by])

    # technician_mobile is not a real FK (the mobile-OTP login flow identifies technicians by
    # mobile number, not user id) - this read-only relationship lets the service layer resolve
    # the technician's name via a single LEFT JOIN instead of a per-row lookup (N+1).
    technician = relationship(
        "User",
        primaryjoin="foreign(ChecksheetHeader.technician_mobile) == User.mobile",
        viewonly=True,
        uselist=False
    )

    values = relationship(
        "ChecksheetValue",
        back_populates="header",
        cascade="all, delete-orphan"
    )
