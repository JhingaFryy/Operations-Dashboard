import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base

# DATABASE_URL comes from the environment ONLY. In production systemd supplies it (see
# deploy/systemd/bldcms-backend.service -> EnvironmentFile=/etc/bldcms/bldcms-backend.env); tests and
# scripts set it explicitly.
#
# There is deliberately NO fallback. This used to default to a hardcoded production connection
# string, which (a) put a live database credential in source control and (b) meant a process started
# without its configuration silently connected to production instead of failing. A missing value is
# now an immediate, explicit startup error. The message never includes the URL, a host or a password.
DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError(
        "DATABASE_URL is required but not configured. Set it in the service EnvironmentFile "
        "(production) or export it explicitly (tests, scripts)."
    )

# TIMEZONE OF THE CONNECTION - this app's tables are `timestamp without time zone` and the contract
# everywhere (models, services, PDFs, API) is that they hold UTC wall clock. Both write paths derive
# that wall clock from the CONNECTION's timezone: PostgreSQL renders now() in it, and casts an aware
# datetime (timestamptz) down to timestamp with it. The rdcms database carries a database-level
# `SET TimeZone` to Asia/Kolkata, so from the moment that was set, every write silently began storing
# IST wall clock instead - a 19:27 IST submission stored as 19:27 and then read back as 19:27 UTC,
# which is what the Dashboard printed as "23 Sep 2026, 12:57 AM". Pinning the timezone here makes the
# storage contract independent of whatever the database or role defaults say. Display-time conversion
# to Asia/Kolkata happens at the edge (app/core/ist_time.py, Dashboard/src/utils/formatDate.ts).
_CONNECT_ARGS = {"options": "-c timezone=utc"} if DATABASE_URL.startswith("postgres") else {}

engine = create_engine(
    DATABASE_URL,
    connect_args=_CONNECT_ARGS,
    # Module 43: the previous defaults (pool_size=5, max_overflow=10 - i.e. no explicit args at
    # all) cap this app at 15 concurrent DB connections. Load-tested: 60 concurrent requests
    # against a real endpoint made every single one time out at 30s
    # (sqlalchemy.exc.TimeoutError: QueuePool limit ... reached) even though the server process
    # itself stayed up and responded normally right after - the app was fully unresponsive to new
    # requests for the whole burst, not gracefully degraded. Raised to a size with real headroom
    # under Postgres's max_connections=100 (confirmed live), leaving room for the admin CLI and
    # Postgres's own reserved superuser connections. pool_pre_ping=True also fixes a separate,
    # independently-observed issue: a long-idle pooled connection going stale
    # (psycopg2.OperationalError: SSL connection has been closed unexpectedly) and crashing
    # whichever request happened to draw it first - pre_ping tests each connection with a cheap
    # SELECT 1 before handing it out, transparently discarding and replacing a dead one instead.
    pool_size=20,
    max_overflow=30,
    pool_pre_ping=True,
    pool_recycle=1800,
)
# Deliberately not echo=True: that flag makes SQLAlchemy check its own per-engine logger
# (named "sqlalchemy.engine.Engine", not "sqlalchemy.engine") for handlers, and if it finds none,
# attaches its own StreamHandler(sys.stdout) directly (sqlalchemy.log._add_default_handler) -
# completely bypassing app.core.logging's centralized setup (root/console/file handlers,
# admin_cli's console suppression, etc.). SQL query logging is still fully controlled via that
# module instead: app.core.logging.configure_logging() owns the "sqlalchemy.engine" logger's level
# and its database.log handler, and the per-engine child logger inherits that level and propagates
# through the normal logging hierarchy - one logging configuration instead of two independent ones.
# That level is WARNING in production (SQLALCHEMY_LOG_LEVEL): at INFO the engine logs every
# statement it runs, which is what grew database.log/application.log by ~6 GB in two days. Set
# SQL_ECHO_LEVEL=INFO on a development box to get the statements back.

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)


def initialize_db():
    import app.models.activity_log  # noqa: F401
    import app.models.checksheet_header  # noqa: F401
    import app.models.checksheet_template  # noqa: F401
    # BL-DCMS Integration Phase 2.1: the table already exists in production (migration 020,
    # applied manually - see migrations/020_checksheet_template_applicability.sql). This import
    # only registers the model with SQLAlchemy's metadata so create_all() below recognizes it;
    # create_all() is checkfirst=True by default, so for an already-existing table this is a
    # no-op - it does NOT alter the live table's columns/constraints to match the model.
    import app.models.checksheet_template_applicability  # noqa: F401
    import app.models.checksheet_value  # noqa: F401
    import app.models.device_info  # noqa: F401
    import app.models.digital_signature  # noqa: F401
    import app.models.equipment  # noqa: F401
    import app.models.locomotive  # noqa: F401
    import app.models.minor_inspection  # noqa: F401 - migrations/028 (exists in production)
    import app.models.notification  # noqa: F401
    import app.models.section  # noqa: F401
    import app.models.section_equipment_map  # noqa: F401
    import app.models.system_setting  # noqa: F401
    import app.models.template_field  # noqa: F401
    import app.models.user  # noqa: F401
    import app.models.user_session  # noqa: F401

    Base.metadata.create_all(bind=engine)


initialize_db()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
