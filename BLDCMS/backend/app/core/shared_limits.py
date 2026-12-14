"""Rate and concurrency limits shared by ALL gunicorn workers on this host.

app.core.rate_limit keeps its counters inside each worker process, so with N workers a "120 per
5 min" limit is really up to N x 120. This module enforces ONE limit across every worker using a
small SQLite file: Python standard library, no new service or package.

* Location: one path for every worker - BLDCMS_SHARED_LIMITS_DB, default
  <backend>/run/shared-limits.sqlite3 (beside app/, never inside it, so swapping app/ on deploy or
  rollback leaves it in place). The directory is kept 0700 and the database, -wal and -shm files
  0600, owned by the service user.
* Creation is safe under concurrency: every worker may open a missing file at the same moment.
  The switch to WAL is retried within the busy timeout (SQLite does not wait for it by itself),
  and the schema is created inside a `BEGIN IMMEDIATE` transaction and stamped with SCHEMA_VERSION
  (PRAGMA user_version); a file with any other schema is refused (fail closed, category
  "schema_mismatch"), never silently reused.
* Atomicity: admission is ONE `BEGIN IMMEDIATE` transaction (SQLite's database-wide write lock,
  across processes). Pruning, counting and recording happen together, so two workers can never
  both take the last slot or the last request of a window. The busy timeout is BUSY_TIMEOUT_S; a
  lock not obtained in time is a store failure, never a silent admit.
* Slots are owned by a worker identity (boot id + PID + process start time) and carry a lease that
  the owner renews while its request runs. A slot is removed only when
    (a) its owner releases it after the provider answered (or was never contacted), or
    (b) its owner is NOT a live worker - process gone or a zombie, PID reused, other boot, or the
        slot was released in QUARANTINE - AND its lease has lapsed.
  A live worker's slot is never removed by anyone else, whatever its lease says: failed renewals
  cannot let a replacement in beside a running call.
* Quarantine: when a call's outcome at the provider is unknown (timeout after sending, unexpected
  error, worker died), the provider may still be processing it although our side has stopped. Its
  slot stays counted for a further lease (released with hold_seconds, or - for a dead worker - until
  the lease it last renewed lapses), so a replacement does not start beside it at once.
* Growth is bounded: every admission deletes window entries older than the window (for every
  employee) and every removable slot. The file never holds more than one window of
  (employee id, timestamp) rows plus the in-flight and quarantined slots.
* Store failure (cannot open / write / lock in time / wrong schema): raises SharedLimiterUnavailable
  with a category. The caller REFUSES the request (fail closed); it does not fall back to
  per-worker limits. Nothing is cached in a broken state: the next request opens afresh.
"""
from __future__ import annotations

import math
import os
import sqlite3
import stat
import threading
import time
import uuid
from pathlib import Path

from app.core.logging import BACKEND_DIR

DB_PATH = Path(os.getenv("BLDCMS_SHARED_LIMITS_DB", str(BACKEND_DIR / "run" / "shared-limits.sqlite3")))
BUSY_TIMEOUT_S = 2.0
SCHEMA_VERSION = 1
QUARANTINE = "quarantine"            # owner of a slot whose provider outcome is unknown
_SCHEMA = {
    "hits": ["action", "key", "ts"],
    "slots": ["token", "action", "key", "owner", "expires"],
}
_local = threading.local()
_pending_lock = threading.Lock()
_pending_release: dict[str, float] = {}   # token -> hold seconds, for releases that failed


class SharedLimiterUnavailable(Exception):
    """The shared store could not be used - the caller must refuse the request."""

    def __init__(self, category: str):
        super().__init__(category)
        self.category = category        # lock_timeout | schema_mismatch | io_error | db_error


class Refused(Exception):
    def __init__(self, reason: str, retry_after: int):
        super().__init__(reason)
        self.reason = reason            # "rate" | "concurrency"
        self.retry_after = retry_after


def _boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return "unknown-boot"


def _start_time(pid: int) -> str | None:
    """Kernel start time of a running `pid` (field 22 of /proc/<pid>/stat); None if there is no such
    process or it is a zombie (it has exited and only awaits reaping)."""
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    except OSError:
        return None
    return None if fields[0] in ("Z", "X", "x") else fields[19]


def worker_identity(pid: int | None = None) -> str:
    pid = os.getpid() if pid is None else pid
    return f"{_boot_id()}:{pid}:{_start_time(pid)}"


def _owner_alive(owner: str) -> bool:
    try:
        boot, pid, start = owner.rsplit(":", 2)
        return boot == _boot_id() and _start_time(int(pid)) == start
    except ValueError:                  # QUARANTINE, or anything unrecognised
        return False


class _SchemaMismatch(Exception):
    pass


def _tighten(path: Path, mode: int) -> None:
    try:
        if stat.S_IMODE(path.stat().st_mode) != mode:
            os.chmod(path, mode)
    except FileNotFoundError:
        pass


def _enable_wal(con: sqlite3.Connection) -> None:
    """Switching a NEW file to WAL needs an exclusive lock, and SQLite reports SQLITE_BUSY for it at
    once - the busy timeout does not apply. With several workers opening a missing file together
    (cold start), some would fail. Retry within the same BUSY_TIMEOUT_S bound instead."""
    deadline = time.monotonic() + BUSY_TIMEOUT_S
    while True:
        try:
            if con.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() == "wal":
                return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) and "busy" not in str(exc):
                raise
            if time.monotonic() >= deadline:
                raise
        if time.monotonic() >= deadline:
            raise sqlite3.OperationalError("database is locked (journal mode not switched to WAL)")
        time.sleep(0.02)


def _create_or_check_schema(con: sqlite3.Connection) -> None:
    con.execute("BEGIN IMMEDIATE")
    try:
        (version,) = con.execute("PRAGMA user_version").fetchone()
        tables = {name: [c[1] for c in con.execute(f"PRAGMA table_info({name})")] for name in _SCHEMA}
        if version == 0 and not any(tables.values()):
            con.execute("CREATE TABLE hits (action TEXT NOT NULL, key TEXT NOT NULL, ts REAL NOT NULL)")
            con.execute("CREATE INDEX hits_by_key ON hits (action, key, ts)")
            con.execute("CREATE TABLE slots (token TEXT PRIMARY KEY, action TEXT NOT NULL, key TEXT NOT NULL,"
                        " owner TEXT NOT NULL, expires REAL NOT NULL)")
            con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        elif version != SCHEMA_VERSION or tables != _SCHEMA:
            raise _SchemaMismatch(f"user_version={version}")
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def _connection() -> sqlite3.Connection:
    path = str(DB_PATH)
    con = getattr(_local, "con", None)
    if con is not None and getattr(_local, "path", None) == path:
        return con
    DB_PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _tighten(DB_PATH.parent, 0o700)
    con = sqlite3.connect(path, timeout=BUSY_TIMEOUT_S, isolation_level=None)
    try:
        _enable_wal(con)
        con.execute("PRAGMA synchronous=NORMAL")
        _create_or_check_schema(con)
        for suffix in ("", "-wal", "-shm"):
            _tighten(Path(path + suffix), 0o600)
    except BaseException:
        con.close()
        raise
    _local.con, _local.path = con, path
    return con


def _fail(exc: BaseException) -> SharedLimiterUnavailable:
    con, _local.con = getattr(_local, "con", None), None
    if con is not None:
        try:
            con.close()
        except sqlite3.Error:
            pass
    if isinstance(exc, _SchemaMismatch):
        return SharedLimiterUnavailable("schema_mismatch")
    if isinstance(exc, sqlite3.OperationalError) and ("locked" in str(exc) or "busy" in str(exc)):
        return SharedLimiterUnavailable("lock_timeout")
    if isinstance(exc, OSError):
        return SharedLimiterUnavailable("io_error")
    return SharedLimiterUnavailable("db_error")


def _apply_release(con: sqlite3.Connection, token: str, hold_seconds: float) -> None:
    if hold_seconds > 0:
        con.execute("UPDATE slots SET owner = ?, expires = ? WHERE token = ?",
                    (QUARANTINE, time.time() + hold_seconds, token))
    else:
        con.execute("DELETE FROM slots WHERE token = ?", (token,))


def admit(action: str, key: str, *, max_requests: int, window_seconds: int, max_in_flight: int,
          lease_seconds: float) -> str:
    """Counts one request and takes one concurrency slot, atomically across all workers.
    Returns the slot token. Raises Refused, or SharedLimiterUnavailable (refuse the request)."""
    try:
        con = _connection()
        with _pending_lock:
            pending = dict(_pending_release)
        con.execute("BEGIN IMMEDIATE")
        now = time.time()                       # read AFTER the lock: one consistent clock
        try:
            for token, hold in pending.items():  # this worker's earlier releases that failed
                _apply_release(con, token, hold)
            con.execute("DELETE FROM hits WHERE action = ? AND ts <= ?", (action, now - window_seconds))
            removable = [tok for tok, owner, exp in con.execute("SELECT token, owner, expires FROM slots WHERE action = ?", (action,))
                         if exp <= now and not _owner_alive(owner)]
            con.executemany("DELETE FROM slots WHERE token = ?", [(t,) for t in removable])
            count, oldest = con.execute("SELECT COUNT(*), MIN(ts) FROM hits WHERE action = ? AND key = ?", (action, key)).fetchone()
            (in_flight,) = con.execute("SELECT COUNT(*) FROM slots WHERE action = ? AND key = ?", (action, key)).fetchone()
            refused = token = None
            if count >= max_requests:
                refused = Refused("rate", max(1, math.floor(oldest + window_seconds - now) + 1))
            elif in_flight >= max_in_flight:
                refused = Refused("concurrency", 2)
            else:
                token = uuid.uuid4().hex
                con.execute("INSERT INTO hits (action, key, ts) VALUES (?, ?, ?)", (action, key, now))
                con.execute("INSERT INTO slots (token, action, key, owner, expires) VALUES (?, ?, ?, ?, ?)",
                            (token, action, key, worker_identity(), now + lease_seconds))
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    except (sqlite3.Error, OSError, _SchemaMismatch) as exc:
        raise _fail(exc) from exc
    with _pending_lock:
        for t in pending:
            _pending_release.pop(t, None)
    if refused is not None:
        raise refused
    return token


def renew(token: str, lease_seconds: float) -> bool:
    """Extends a live slot's lease. False if the slot is gone or the store is unusable. A failed
    renewal never frees the slot (its owner is alive); it only shortens the quarantine that would
    follow if this worker then died."""
    try:
        cur = _connection().execute("UPDATE slots SET expires = ? WHERE token = ? AND owner != ?",
                                    (time.time() + lease_seconds, token, QUARANTINE))
        return cur.rowcount == 1
    except (sqlite3.Error, OSError, _SchemaMismatch) as exc:
        _fail(exc)
        return False


def release(token: str, hold_seconds: float = 0.0) -> bool:
    """Frees a slot, or with hold_seconds > 0 keeps it counted in QUARANTINE for that long (the
    provider may still be working on the call). If the store cannot be written, the release is
    queued and applied by this worker's next admission; until then the slot stays held (the owner
    is alive), which errs towards refusing, never towards over-admitting. True if applied now."""
    try:
        _apply_release(_connection(), token, hold_seconds)
        return True
    except (sqlite3.Error, OSError, _SchemaMismatch) as exc:
        _fail(exc)
        with _pending_lock:
            _pending_release[token] = hold_seconds
        return False


class LeaseKeeper:
    """Renews a slot's lease every `every` seconds until stopped (the request finished)."""

    def __init__(self, token: str, lease_seconds: float, every: float):
        self._token, self._lease, self._every = token, lease_seconds, every
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="shared-limit-lease", daemon=True)

    def _run(self) -> None:
        while not self._stop.wait(self._every):
            renew(self._token, self._lease)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join(timeout=self._every + 1)
