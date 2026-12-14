from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.sql import func

from app.database.base import Base


class OperationsHandoffCode(Base):
    """A single-use, short-lived code that hands a BL-DCMS identity to the Operations Dashboard.

    The two applications cannot share a session: different JWT signing secrets, different claim
    shapes, different origins. They share this database and its `users` rows, so a handoff record
    is the smallest safe bridge - see migration 075 for the full reasoning.

    `code_hash` is a SHA-256 of the opaque code; the code itself is never stored, so a leaked row
    cannot be replayed. The code carries no user data and no secret of its own.
    """

    __tablename__ = "operations_handoff_codes"
    __table_args__ = (
        UniqueConstraint("code_hash", name="uq_operations_handoff_code_hash"),
        CheckConstraint("expires_at > created_at", name="chk_operations_handoff_ttl"),
        # chk_operations_handoff_ttl_max ("expires_at <= created_at + INTERVAL '5 minutes'")
        # is declared by migration 075 and NOT mirrored here: INTERVAL is PostgreSQL syntax and
        # the test suite builds its schema on SQLite. Production is what that ceiling guards,
        # and production is what the migration creates - re-declaring it here would only break
        # the in-memory schema while adding nothing.
    )

    id = Column(Integer, primary_key=True)
    code_hash = Column(String(64), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    employee_id = Column(String(20), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    expires_at = Column(DateTime(timezone=True), nullable=False)
    redeemed_at = Column(DateTime(timezone=True), nullable=True)
    created_ip = Column(String(45), nullable=True)
    created_user_agent = Column(Text, nullable=True)
