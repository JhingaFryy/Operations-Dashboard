from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.sql import func

from app.database.base import Base


class ChecksheetBuilderDraft(Base):
    """migrations/108: one Checksheet Builder configuration (basic information, equipment, template and
    fields) held as a single JSON document while it is being authored.

    WHY A SEPARATE TABLE. A draft may propose new equipment, a new section mapping and a new template.
    Writing those as rows before publication would put them where technician-facing resolvers already
    look (equipment lists, section mappings). Here nothing is written to any configuration table until
    publish, which applies the whole document in ONE transaction. No technician-facing endpoint reads
    this table.

    revision is bumped on every save (optimistic concurrency); publish must name the revision it
    validated, and the row is locked FOR UPDATE while publishing, so a repeated click or a concurrent
    request can never publish twice."""

    __tablename__ = "checksheet_builder_drafts"
    __table_args__ = (
        CheckConstraint("status IN ('DRAFT', 'SUBMITTED', 'RETURNED', 'PUBLISHED', 'DISCARDED')",
                        name="chk_builder_draft_status"),
        CheckConstraint("schedule_family IN ('MAJOR', 'MINOR')", name="chk_builder_draft_family"),
        CheckConstraint("(status = 'PUBLISHED') = (published_template_id IS NOT NULL AND published_at IS NOT NULL)",
                        name="chk_builder_draft_published"),
        CheckConstraint("status <> 'RETURNED' OR (review_note IS NOT NULL AND reviewed_by IS NOT NULL)",
                        name="chk_builder_draft_returned"),
    )

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    schedule_family = Column(String(10), nullable=False)
    section_id = Column(Integer, ForeignKey("sections.id"), nullable=True, index=True)
    payload = Column(JSON, nullable=False)
    status = Column(String(12), nullable=False, default="DRAFT", server_default="DRAFT")
    revision = Column(Integer, nullable=False, default=1, server_default="1")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    updated_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    published_template_id = Column(Integer, ForeignKey("checksheet_templates.id"), nullable=True)
    published_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    published_at = Column(DateTime(timezone=True), nullable=True)
    # Review cycle (author submits; an Admin returns with a note, or publishes).
    submitted_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    review_note = Column(Text, nullable=True)
    reviewed_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
