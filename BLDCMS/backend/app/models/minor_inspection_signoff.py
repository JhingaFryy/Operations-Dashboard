"""Section-level Minor Inspection sign-off (migrations/076).

A Supervisor reviews each Minor Inspection equipment checksheet individually and APPROVES or
REJECTS it, but signs ONCE per section: when every required checksheet for their section of one
shed visit is APPROVED, a single combined document is generated and DSC-signed, and that signed
PDF is the final artifact for (shed visit + section + schedule).

The individual checksheet_header rows are untouched by this - they remain the underlying
working/audit records, are never merged or deleted, and are never given a fake signature. What
this module adds is the section-level artifact and the exact set of checksheets it covers.

WHY THE DSC COLUMNS ARE NOT digital_signatures: that table's checksheet_id is NOT NULL and
UNIQUE, so it is 1:1 with one checksheet by construction. A sign-off is not a checksheet. The
columns here deliberately mirror it type for type (TEXT for the Distinguished Names, because an
X.501 DN has no fixed upper bound - see migrations/016).

Mirrors the live constraints so the SQLite test schema enforces the same rules as production. The
one thing it cannot mirror is trg_minor_signoff_checksheet_is_minor, a plpgsql trigger; the
service layer applies the same rule (see minor_inspection_signoff_service) and a test asserts it.
"""

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    text,
)
from sqlalchemy import event
from sqlalchemy.orm import relationship
from sqlalchemy.orm.attributes import get_history
from sqlalchemy.sql import func

from app.database.base import Base

# BIGSERIAL in PostgreSQL. SQLite has no BIGINT rowid alias, so an autoincrementing primary key
# must be plain INTEGER there or inserts fail - the standard SQLAlchemy variant, not a behaviour
# difference: both are autoincrementing integer surrogate keys.
_BigPk = BigInteger().with_variant(Integer, "sqlite")

STATUS_READY_TO_SIGN = "READY_TO_SIGN"
STATUS_SIGNED = "SIGNED"
SIGNOFF_STATUSES = (STATUS_READY_TO_SIGN, STATUS_SIGNED)

# Cutover marker values - see ShedVisitChecksheetSignoffMode below.
MODE_PER_CHECKSHEET_DSC = "PER_CHECKSHEET_DSC"
MODE_SECTION_SIGNOFF = "SECTION_SIGNOFF"
SIGNOFF_MODES = (MODE_PER_CHECKSHEET_DSC, MODE_SECTION_SIGNOFF)


class MinorInspectionSectionSignoff(Base):
    __tablename__ = "minor_inspection_section_signoff"
    __table_args__ = (
        CheckConstraint(
            "status IN ('READY_TO_SIGN', 'SIGNED')",
            name="chk_minor_signoff_status",
        ),
        # A SIGNED row is fully populated or it is not SIGNED. This is what stops a half-written
        # signature - PDF stored but certificate columns empty, or the reverse - from ever being
        # read back as a valid signed artifact.
        CheckConstraint(
            "(status = 'READY_TO_SIGN'"
            " AND signed_by_user_id IS NULL AND signed_at IS NULL AND signed_pdf_path IS NULL"
            " AND document_hash IS NULL AND certificate_thumbprint IS NULL"
            " AND signature_hash IS NULL AND verification_status IS NULL AND provider IS NULL)"
            " OR "
            "(status = 'SIGNED'"
            " AND signed_by_user_id IS NOT NULL AND signed_by_name IS NOT NULL"
            " AND signed_by_employee_id IS NOT NULL AND signed_at IS NOT NULL"
            " AND signed_pdf_path IS NOT NULL AND document_hash IS NOT NULL"
            " AND certificate_subject IS NOT NULL AND certificate_issuer IS NOT NULL"
            " AND certificate_serial_number IS NOT NULL AND certificate_thumbprint IS NOT NULL"
            " AND certificate_valid_from IS NOT NULL AND certificate_valid_to IS NOT NULL"
            " AND signature_hash IS NOT NULL AND verification_status IS NOT NULL"
            " AND provider IS NOT NULL)",
            name="chk_minor_signoff_signed_completeness",
        ),
        CheckConstraint(
            "schedule_variant IN ('IA', 'IA0', 'IB', 'IC', 'IC0', 'TOH', 'IOH')",
            name="chk_minor_signoff_variant",
        ),
        CheckConstraint(
            "technology IN ('3_PHASE', 'CONVENTIONAL')",
            name="chk_minor_signoff_technology",
        ),
        # One sign-off per section per visit. This is what makes a duplicate concurrent sign
        # impossible at the storage layer rather than merely unlikely: the losing transaction
        # fails on this index even if both passed their eligibility checks at the same instant.
        # Migration 094: one CURRENT sign-off per (visit, section); earlier scope versions are kept.
        Index("uq_minor_signoff_visit_section", "shed_visit_id", "section_id", unique=True,
              postgresql_where=text("superseded_at IS NULL"), sqlite_where=text("superseded_at IS NULL")),
        Index("uq_minor_signoff_visit_section_scope", "shed_visit_id", "section_id", "scope_version", unique=True),
        Index("ix_minor_signoff_visit", "shed_visit_id"),
        Index("ix_minor_signoff_section", "section_id", "status"),
    )

    id = Column(_BigPk, primary_key=True, autoincrement=True)

    # Visit identity, not loco_number + schedule text: the same locomotive has IA many times over
    # its life. Deliberately NOT a ForeignKey - that table belongs to Operations Dashboard; same
    # cross-system convention as ChecksheetHeader.shed_visit_id (see migrations/021).
    shed_visit_id = Column(BigInteger, nullable=False)
    section_id = Column(Integer, ForeignKey("sections.id"), nullable=False)

    # Immutable audit snapshots taken at signing time. These duplicate derivable values, and that
    # is the point: the signed PDF asserts them, so the record of what was signed must not drift
    # when a locomotive is renumbered or a schedule corrected later.
    schedule_variant = Column(String(20), nullable=False)
    technology = Column(String(20), nullable=False)
    locomotive_id = Column(Integer, ForeignKey("locomotives.id"), nullable=False)
    locomotive_number_snapshot = Column(String(50), nullable=False)
    section_name_snapshot = Column(String(100), nullable=False)

    status = Column(String(20), nullable=False, default=STATUS_READY_TO_SIGN)

    signed_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    signed_by_name = Column(String(100), nullable=True)
    signed_by_employee_id = Column(String(20), nullable=True)
    signed_at = Column(DateTime, nullable=True)

    # Path into the backend's PRIVATE storage directory, exactly like a signed checksheet PDF -
    # never a web-served location, released only through an authenticated route that re-confines
    # the path (see signed_document_service).
    signed_pdf_path = Column(Text, nullable=True)
    document_hash = Column(String(128), nullable=True)

    certificate_subject = Column(Text, nullable=True)
    certificate_issuer = Column(Text, nullable=True)
    certificate_serial_number = Column(String(100), nullable=True)
    certificate_thumbprint = Column(String(128), nullable=True)
    certificate_valid_from = Column(DateTime, nullable=True)
    certificate_valid_to = Column(DateTime, nullable=True)
    signature_hash = Column(String(128), nullable=True)
    verification_status = Column(String(30), nullable=True)
    provider = Column(String(30), nullable=True)

    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now())
    # Migration 094: the work-package scope version this sign-off attests; superseded by a revision.
    scope_version = Column(Integer, nullable=False, default=1, server_default="1")
    superseded_at = Column(DateTime(timezone=True), nullable=True)

    section = relationship("Section")
    locomotive = relationship("Locomotive")
    signed_by_user = relationship("User", foreign_keys=[signed_by_user_id])

    pinned = relationship(
        "MinorInspectionSectionSignoffChecksheet",
        back_populates="signoff",
        cascade="all, delete-orphan",
        order_by="MinorInspectionSectionSignoffChecksheet.display_order",
    )

    @property
    def is_signed(self) -> bool:
        return self.status == STATUS_SIGNED


class MinorInspectionSectionSignoffChecksheet(Base):
    """Exactly which individual checksheets one signature covers.

    Without this, "what did this signature cover?" would be answered by re-running a live query at
    read time, and that query would silently return a DIFFERENT set as soon as anything about the
    section changed. The signature is a commitment to specific rows, so those rows are pinned here
    in the same transaction that writes the signature.
    """

    __tablename__ = "minor_inspection_section_signoff_checksheet"
    __table_args__ = (
        PrimaryKeyConstraint("signoff_id", "checksheet_header_id"),
        # A checksheet belongs to at most ONE section sign-off, ever. Two sign-offs claiming the
        # same individual checksheet would make "what was signed" ambiguous.
        # Migration 094: once PER SCOPE VERSION (a compatibly carried checksheet may be attested again
        # by the new scope's sign-off); the database copies scope_version from the sign-off.
        Index("uq_minor_signoff_checksheet_once", "checksheet_header_id", "scope_version", unique=True),
        Index("ix_minor_signoff_checksheet_signoff", "signoff_id", "display_order"),
    )

    signoff_id = Column(
        _BigPk,
        ForeignKey("minor_inspection_section_signoff.id", ondelete="CASCADE"),
        nullable=False,
    )
    checksheet_header_id = Column(Integer, ForeignKey("checksheet_header.id"), nullable=False)

    # The equipment ordering used in the signed PDF, so the document can be re-rendered in its
    # signed order for audit even if display_order is reconfigured later.
    display_order = Column(Integer, nullable=False)
    scope_version = Column(Integer, nullable=False, default=1, server_default="1")  # migration 094

    created_at = Column(DateTime, nullable=False, server_default=func.now())

    signoff = relationship("MinorInspectionSectionSignoff", back_populates="pinned")
    checksheet = relationship("ChecksheetHeader")


class ShedVisitChecksheetSignoffMode(Base):
    """Which workflow governs a given shed visit - the cutover marker.

    A visit with NO row here is governed by the OLD workflow: its Minor checksheets are approved by
    individual DSC exactly as before, and no section sign-off is required or offered. That is the
    default for every visit that existed before migration 076, which is precisely why nothing
    historical changes and no old visit retroactively acquires a sign-off requirement.

    A row with mode = SECTION_SIGNOFF opts that visit into the new workflow. Rows are written when
    a visit's work package is frozen, from the migration forward - never backfilled onto a visit
    that is already part-way through the old workflow, whose checksheets may already carry
    individual signatures.
    """

    __tablename__ = "shed_visit_checksheet_signoff_mode"
    __table_args__ = (
        CheckConstraint(
            "mode IN ('PER_CHECKSHEET_DSC', 'SECTION_SIGNOFF')",
            name="chk_signoff_mode",
        ),
    )

    shed_visit_id = Column(BigInteger, primary_key=True, autoincrement=False)
    mode = Column(String(30), nullable=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())


class SignoffModeImmutableError(RuntimeError):
    """A visit's workflow mode was written once and cannot be changed."""


@event.listens_for(ShedVisitChecksheetSignoffMode, "before_update", propagate=True)
def _refuse_mode_update(_mapper, _connection, target) -> None:  # pragma: no cover - guard
    """Application-level half of the write-once guarantee.

    PostgreSQL enforces this with trg_signoff_mode_immutable (migrations/076), but that trigger
    cannot exist on the SQLite test schema, and a guard that only holds in production is a guard
    that is never exercised. This listener makes the same rule true everywhere, including in the
    tests that assert it.

    Why it matters: the production audit found visits that are PARTLY individually signed (visit
    25, IC, M2-HR: 17 required, 9 already DSC-signed). Moving such a visit to the section workflow
    would orphan signatures that are valid legal records, so the mode is assigned once and never
    revised - not upgraded, not downgraded, not corrected.
    """
    # target.mode is the ATTEMPTED value on a dirty instance, not the stored one. The message
    # has to name what is actually in the database, or it reads as if the visit were already in
    # the mode someone is trying to move it to - the opposite of the truth.
    history = get_history(target, "mode")
    stored = history.deleted[0] if history.deleted else target.mode
    raise SignoffModeImmutableError(
        f"shed_visit_checksheet_signoff_mode is write-once: visit {target.shed_visit_id} is "
        f"already {stored}, and a visit can never move between the per-checksheet and "
        f"section sign-off workflows"
    )


@event.listens_for(ShedVisitChecksheetSignoffMode, "before_delete", propagate=True)
def _refuse_mode_delete(_mapper, _connection, target) -> None:  # pragma: no cover - guard
    """Deleting the marker would make a marked visit look unmarked, which is precisely how a
    PER_CHECKSHEET_DSC visit could be re-adopted as SECTION_SIGNOFF."""
    raise SignoffModeImmutableError(
        f"shed_visit_checksheet_signoff_mode is write-once: the marker for visit "
        f"{target.shed_visit_id} cannot be deleted"
    )
