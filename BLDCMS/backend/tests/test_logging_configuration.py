"""Production logging levels, handler safety and rotation ownership.

application.log and database.log grew to ~6 GB in two days (2026-09-21/22). The cause was not
`echo=True`: app/core/logging.py set the "sqlalchemy.engine" logger to INFO, and SQLAlchemy logs
every statement it runs whenever that logger is INFO-enabled. Each statement was written to
database.log, propagated to application.log, and printed to the console into the journal
(~545 k of BL-DCMS's ~1.09 M journal lines in those two days were SQL).

What is pinned here:
  * SQLAlchemy engine/pool/orm/dialects at WARNING, opt-in via SQL_ECHO_LEVEL;
  * the application, API, auth, security and activity loggers at INFO - the audit trail is intact;
  * errors still reach error.log and database.log;
  * every file handler is a WatchedFileHandler, because Gunicorn runs several workers against the
    same files and in-process rotation would race; rotation belongs to logrotate.
"""

import importlib
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
LOGROTATE = BACKEND / "deploy" / "logrotate" / "bldcms-logs"
JOURNALD = BACKEND / "deploy" / "journald" / "99-bldcms-journal-cap.conf"


@pytest.fixture()
def configured(tmp_path, monkeypatch):
    """configure_logging() against a throwaway log directory, restored afterwards."""

    def _configure(**env):
        import app.core.logging as blog

        for key in ("DEBUG", "SQL_ECHO_LEVEL"):
            monkeypatch.delenv(key, raising=False)
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        blog = importlib.reload(blog)
        monkeypatch.setattr(blog, "LOG_DIR", tmp_path)
        blog.configure_logging(enable_console=False)
        return blog

    yield _configure

    import app.core.logging as blog

    importlib.reload(blog)
    logging.getLogger().handlers.clear()
    for name in ("sqlalchemy.engine", "app.api", "app.auth", "app.security", "app.activity"):
        logging.getLogger(name).handlers.clear()


def _handlers(name: str):
    return logging.getLogger(name).handlers


# ============================================================== SQLAlchemy is not an INFO firehose ==

def test_sqlalchemy_does_not_log_statements_at_info_by_default(configured):
    configured()
    engine_logger = logging.getLogger("sqlalchemy.engine")
    assert engine_logger.level == logging.WARNING
    # SQLAlchemy's own gate: it emits SQL only while this is true.
    assert logging.getLogger("sqlalchemy.engine.Engine").isEnabledFor(logging.INFO) is False
    for noisy in ("sqlalchemy.pool", "sqlalchemy.dialects", "sqlalchemy.orm"):
        assert logging.getLogger(noisy).getEffectiveLevel() >= logging.WARNING, noisy


def test_a_development_box_can_opt_back_into_sql_logging(configured):
    blog = configured(SQL_ECHO_LEVEL="INFO")
    assert blog.SQLALCHEMY_LOG_LEVEL == logging.INFO
    assert logging.getLogger("sqlalchemy.engine.Engine").isEnabledFor(logging.INFO) is True


def test_database_errors_are_still_logged(configured, tmp_path):
    configured()
    logging.getLogger("sqlalchemy.engine").error("connection pool exhausted")
    for handler in _handlers("sqlalchemy.engine"):
        handler.flush()
    assert "connection pool exhausted" in (tmp_path / "database.log").read_text()


def test_routine_sql_would_not_reach_database_log(configured, tmp_path):
    configured()
    logging.getLogger("sqlalchemy.engine.Engine").info("SELECT template_fields.id FROM template_fields")
    for handler in _handlers("sqlalchemy.engine"):
        handler.flush()
    assert (tmp_path / "database.log").read_text() == ""


# ====================================================================== application levels stay INFO ==

def test_production_default_is_info_not_debug(configured):
    blog = configured()
    assert blog.DEBUG is False
    assert logging.getLogger().level == logging.INFO


def test_debug_is_opt_in(configured):
    blog = configured(DEBUG="true")
    assert blog.DEBUG is True
    assert logging.getLogger().level == logging.DEBUG


@pytest.mark.parametrize("name,filename", [("app.auth", "auth.log"), ("app.api", "api.log"),
                                           ("app.security", "security.log"), ("app.activity", "activity.log")])
def test_audit_loggers_keep_info_and_their_own_file(configured, tmp_path, name, filename):
    configured()
    logger = logging.getLogger(name)
    assert logger.level == logging.INFO
    logger.info("audit line", extra={"action": "TEST"})
    for handler in logger.handlers:
        handler.flush()
    assert "audit line" in (tmp_path / filename).read_text()


def test_errors_reach_error_log(configured, tmp_path):
    configured()
    logging.getLogger("app.services.x").error("boom")
    for handler in logging.getLogger().handlers:
        handler.flush()
    assert "boom" in (tmp_path / "error.log").read_text()
    assert "boom" in (tmp_path / "application.log").read_text()


# ============================================================== log lines carry their own offset ==

def test_pipe_format_lines_are_aware_utc_iso8601(configured, tmp_path):
    """A downloaded log must be readable without knowing which timezone the server runs in."""
    configured()
    logging.getLogger("app.services.demo").warning("format probe")
    for handler in logging.getLogger().handlers:
        handler.flush()

    line = (tmp_path / "application.log").read_text().strip().splitlines()[-1]
    stamp = line.split(" | ")[0]
    parsed = datetime.fromisoformat(stamp)
    assert parsed.tzinfo is not None, stamp
    assert parsed.utcoffset() == timedelta(hours=5, minutes=30), stamp   # IST standardisation: explicit +05:30
    # Rendered from record.created (a real UTC epoch), so the server's own zone cannot leak in.
    assert abs(parsed - datetime.now(timezone.utc)) < timedelta(minutes=5)


def test_the_vite_log_keeps_its_explicit_ist_format(configured, tmp_path):
    configured()
    logging.getLogger("app.vite").info("[Dashboard] connected")
    for handler in _handlers("app.vite"):
        handler.flush()
    assert " IST]" in (tmp_path / "vite_connection.log").read_text()


# ============================================================ rotation is safe for several workers ==

def test_file_handlers_are_multiprocess_safe_and_never_rotate_in_process(configured):
    configured()
    import logging.handlers as handlers

    seen = []
    for name in ("", "app.api", "app.auth", "app.security", "app.activity", "sqlalchemy.engine",
                 "app.vite", "uvicorn", "uvicorn.error", "uvicorn.access", "app.digital_signature_v2"):
        for handler in _handlers(name):
            if isinstance(handler, logging.FileHandler):
                seen.append(handler)
                assert isinstance(handler, handlers.WatchedFileHandler), name
                assert not isinstance(handler, handlers.RotatingFileHandler), name
                assert not isinstance(handler, handlers.TimedRotatingFileHandler), name
    assert seen, "expected file handlers to be configured"


def test_logrotate_config_owns_rotation_with_the_agreed_policy():
    body = LOGROTATE.read_text()
    assert "su elsbl bldcms-admin" in body
    # One owner: logrotate rotates, the application only reopens (WatchedFileHandler), so
    # copytruncate - which can lose lines - is not used.
    assert "\n    copytruncate" not in body
    assert "create 0664 elsbl bldcms-admin" in body
    assert body.count("rotate 14") == 3
    assert "compress" in body and "delaycompress" in body

    hundred = body[body.index("application.log"):body.index("auth.log")]
    assert "size 100M" in hundred
    for name in ("application.log", "api.log", "activity.log"):
        assert name in hundred, name

    fifty = body[body.index("auth.log"):]
    assert "size 50M" in fifty
    for name in ("auth.log", "security.log", "database.log", "error.log", "uvicorn.log"):
        assert name in fifty, name


def test_every_configured_log_file_is_covered_by_logrotate(configured, tmp_path):
    configured()
    body = LOGROTATE.read_text()
    written = {handler.baseFilename.rsplit("/", 1)[-1]
               for name in ("", "app.api", "app.auth", "app.security", "app.activity", "sqlalchemy.engine",
                            "app.vite", "uvicorn", "uvicorn.error", "uvicorn.access", "app.digital_signature_v2")
               for handler in _handlers(name) if isinstance(handler, logging.FileHandler)}
    missing = sorted(name for name in written if name not in body)
    assert not missing, f"log files with no rotation rule: {missing}"


def test_a_test_run_never_writes_into_the_live_log_directory():
    """tests/conftest.py sets BLDCMS_LOG_DIR; without it, importing the app appends test traffic
    to production's application.log/api.log (it did - 273 lines on 23 Sep 2026)."""
    import app.core.logging as blog

    assert blog.LOG_DIR != BACKEND / "logs", "pytest is configured to write into the live logs/"
    assert str(blog.LOG_DIR) == os.environ["BLDCMS_LOG_DIR"]


def test_journald_cap_is_proposed_separately_from_app_rotation():
    body = JOURNALD.read_text()
    assert "[Journal]" in body and "SystemMaxUse=2G" in body
    assert "SEPARATE from application log rotation" in body
    # It is a proposal for an administrator to install, not something the app applies.
    assert "/etc/systemd/journald.conf.d/" in body
