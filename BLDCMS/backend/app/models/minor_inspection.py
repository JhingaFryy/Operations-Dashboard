"""Minor Schedule Inspection directory + checkpoint provenance (migrations/028).

Mirrors the live constraints so the SQLite test schema enforces the same identity rules. The one
exception is chk_minor_inspection_equipment_source_code (a PostgreSQL regex, `~`), which SQLite
cannot express; the seed layer validates codes against the same pattern (SOURCE_CODE_PATTERN).

Migration 030 generalized 028 beyond M2-HR: synthetic section-local codes, alternative performas
(several templates per equipment), checkpoints owned by their template, and unprinted serials.

Checkpoint text and the printed Standard live on the linked template_fields row (field_label /
standard_value) - the existing value engine - so they are never stored twice.
"""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    PrimaryKeyConstraint,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from sqlalchemy.types import JSON, TypeDecorator

from app.database.base import Base

MINOR_INSPECTION_TECHNOLOGIES = ("3_PHASE", "CONVENTIONAL")


class LocoModelList(TypeDecorator):
    """minor_inspection_equipment.loco_models (migration 053): TEXT[] on PostgreSQL; JSON on the
    SQLite test schema, which has no array type. Always a Python list (or None) to callers."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(postgresql.ARRAY(Text))
        return dialect.type_descriptor(JSON())


def canonical_loco_model(value: str | None) -> str | None:
    """The one canonical model key (BL-DCMS's existing normalization, locomotive_service
    .normalize_loco_model): upper case, no hyphens or surrounding space - 'WAP-7' and Loco Master's
    'WAP7' are both 'WAP7'. None for a missing/blank model."""
    if value is None or not str(value).strip():
        return None
    return str(value).strip().upper().replace("-", "")
SOURCE_CODE_PATTERN = r"^[A-Z][A-Z0-9_]{0,39}$"


class MinorInspectionEquipment(Base):
    __tablename__ = "minor_inspection_equipment"
    __table_args__ = (
        CheckConstraint("technology IN ('3_PHASE', 'CONVENTIONAL')", name="chk_minor_inspection_equipment_technology"),
        CheckConstraint("trim(name) <> ''", name="chk_minor_inspection_equipment_name"),
        CheckConstraint("display_order > 0", name="chk_minor_inspection_equipment_display_order"),
        UniqueConstraint("section_id", "technology", "source_code", name="uq_minor_inspection_equipment_code"),
        UniqueConstraint("section_id", "technology", "display_order", name="uq_minor_inspection_equipment_order"),
        CheckConstraint("loco_models IS NULL OR loco_models <> '[]'", name="chk_minor_inspection_equipment_loco_models"),
    )

    id = Column(Integer, primary_key=True)
    section_id = Column(Integer, ForeignKey("sections.id"), nullable=False)
    technology = Column(String(20), nullable=False)
    # Stable section-local identifier: the performa's printed letter (M2-HR "A") or a synthetic code
    # (M1-HR "HB_CUBICLE_1"). Unique only within section + technology.
    source_code = Column(String(40), nullable=False)
    # TRUE when the code is printed on the source performa - only then is it shown to people.
    source_code_is_printed = Column(Boolean, nullable=False, default=False)
    name = Column(String(200), nullable=False)
    display_order = Column(Integer, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now())
    # Migration 053: model scope. NULL = every locomotive model of `technology` (every row seeded
    # before 053). Non-NULL = only the listed canonical models (canonical_loco_model), e.g. ["WAP7"]
    # for M9-HR's WAP-7-only Hotel Load Converter. A locomotive whose model is unknown never matches
    # a model-scoped row (fail closed).
    loco_models = Column(LocoModelList, nullable=True)

    def applies_to_loco_model(self, loco_model: str | None) -> bool:
        if self.loco_models is None:
            return True
        model = canonical_loco_model(loco_model)
        return model is not None and model in self.loco_models

    checkpoints = relationship(
        "MinorInspectionCheckpoint",
        back_populates="equipment",
        foreign_keys="MinorInspectionCheckpoint.minor_inspection_equipment_id",
        order_by="MinorInspectionCheckpoint.display_order",
    )

    @property
    def display_label(self) -> str:
        """"A - VCD" for a printed code, otherwise just the name (a synthetic code is not shown)."""
        return f"{self.source_code} - {self.name}" if self.source_code_is_printed else self.name


class MinorInspectionCheckpoint(Base):
    __tablename__ = "minor_inspection_checkpoint"
    __table_args__ = (
        CheckConstraint("source_serial_no IS NULL OR trim(source_serial_no) <> ''", name="chk_minor_inspection_checkpoint_serial"),
        CheckConstraint("source_schedule_label IS NULL OR trim(source_schedule_label) <> ''", name="chk_minor_inspection_checkpoint_label"),
        CheckConstraint("display_order > 0", name="chk_minor_inspection_checkpoint_display_order"),
        UniqueConstraint("template_field_id", name="uq_minor_inspection_checkpoint_field"),
        UniqueConstraint("template_id", "display_order", name="uq_minor_inspection_checkpoint_order"),
        ForeignKeyConstraint(
            ["template_field_id", "template_id"], ["template_fields.id", "template_fields.template_id"],
            name="fk_minor_inspection_checkpoint_field_template",
        ),
        ForeignKeyConstraint(
            ["template_id", "minor_inspection_equipment_id"],
            ["checksheet_templates.id", "checksheet_templates.minor_inspection_equipment_id"],
            name="fk_minor_inspection_checkpoint_template_equipment",
        ),
    )

    id = Column(Integer, primary_key=True)
    minor_inspection_equipment_id = Column(Integer, ForeignKey("minor_inspection_equipment.id"), nullable=False)
    template_field_id = Column(Integer, ForeignKey("template_fields.id"), nullable=False)
    # The performa (template) this checkpoint belongs to (migration 030).
    template_id = Column(Integer, ForeignKey("checksheet_templates.id"), nullable=False)
    # Printed Sr. No., verbatim text (not always contiguous - never renumbered). NULL = not printed.
    source_serial_no = Column(String(10), nullable=True)
    # Printed Sch. label (e.g. "IA/IB/IC", "IC"), provenance only - runtime uses `schedules`.
    # NULL for a group heading printed without one (its schedules are the union of its rows).
    source_schedule_label = Column(String(30), nullable=True)
    source_page = Column(SmallInteger, nullable=True)
    display_order = Column(Integer, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())

    # Explicit foreign_keys: each of these columns also takes part in a composite FK (migration 030).
    equipment = relationship("MinorInspectionEquipment", back_populates="checkpoints",
                             foreign_keys=[minor_inspection_equipment_id])
    field = relationship("TemplateField", foreign_keys=[template_field_id])
    template = relationship("ChecksheetTemplate", foreign_keys=[template_id])
    schedules = relationship(
        "MinorInspectionCheckpointSchedule", cascade="all, delete-orphan", back_populates="checkpoint"
    )

    @property
    def schedule_variants(self) -> list[str]:
        return sorted(s.schedule_variant for s in self.schedules)


class MinorInspectionCheckpointSchedule(Base):
    __tablename__ = "minor_inspection_checkpoint_schedule"
    __table_args__ = (
        CheckConstraint(
            "schedule_variant IN ('IA', 'IA0', 'IB', 'IC', 'IC0')",
            name="chk_minor_inspection_checkpoint_schedule_variant",
        ),
        PrimaryKeyConstraint("checkpoint_id", "schedule_variant", name="pk_minor_inspection_checkpoint_schedule"),
    )

    checkpoint_id = Column(Integer, ForeignKey("minor_inspection_checkpoint.id", ondelete="CASCADE"), nullable=False)
    schedule_variant = Column(String(10), nullable=False)

    checkpoint = relationship("MinorInspectionCheckpoint", back_populates="schedules")


class MinorInspectionInstanceField(Base):
    """Instance-level metadata prompt printed on a performa (migration 031) - e.g. pantograph
    "PT Details: S.N.". Its template_field is an ordinary optional text field whose value lives on the
    checksheet instance; it is NOT a checkpoint (no schedule rows, never counted, never required)."""

    __tablename__ = "minor_inspection_instance_field"
    __table_args__ = (
        ForeignKeyConstraint(
            ["template_field_id", "template_id"], ["template_fields.id", "template_fields.template_id"],
            name="fk_minor_inspection_instance_field_field_template",
        ),
        UniqueConstraint("template_field_id", name="uq_minor_inspection_instance_field_field"),
        UniqueConstraint("template_id", "display_order", name="uq_minor_inspection_instance_field_order"),
        CheckConstraint("trim(source_prompt) <> ''", name="chk_minor_inspection_instance_field_prompt"),
        CheckConstraint("source_group_label IS NULL OR trim(source_group_label) <> ''", name="chk_minor_inspection_instance_field_group"),
        CheckConstraint("display_order > 0", name="chk_minor_inspection_instance_field_order"),
    )

    id = Column(Integer, primary_key=True)
    template_id = Column(Integer, ForeignKey("checksheet_templates.id"), nullable=False)
    template_field_id = Column(Integer, nullable=False)
    source_group_label = Column(String(60), nullable=True)
    source_prompt = Column(String(60), nullable=False)
    source_page = Column(SmallInteger, nullable=True)
    display_order = Column(Integer, nullable=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())

    field = relationship("TemplateField", primaryjoin="foreign(MinorInspectionInstanceField.template_field_id) == TemplateField.id",
                         viewonly=True)


class MinorInspectionStageConfiguration(Base):
    """Whether EVERY section required for a technology's Minor Inspection has been configured.
    Absent or FALSE means the Inspection stage can never be satisfied (Test After stays locked),
    no matter how many configured sections are complete."""

    __tablename__ = "minor_inspection_stage_configuration"
    __table_args__ = (
        CheckConstraint(
            "technology IN ('3_PHASE', 'CONVENTIONAL')", name="chk_minor_inspection_stage_configuration_technology"
        ),
    )

    technology = Column(String(20), primary_key=True)
    all_required_sections_configured = Column(Boolean, nullable=False, default=False)
    note = Column(Text, nullable=True)
    updated_at = Column(DateTime, nullable=False, server_default=func.now())
