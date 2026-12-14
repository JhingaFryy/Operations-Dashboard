"""Signing limits and emBridge-helper diagnostics.

Nothing here reaches eMudhra: in-process tests replace httpx.post, and the multi-worker test runs a
real gunicorn (4 isolated worker processes) against a local provider stub. No DSC token is used."""
import http.client
import json
import logging
import multiprocessing
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import app.core.rate_limit as rl
from app.api import digital_signature_v2 as dsv2
from app.core import shared_limits
from app.security.dependencies import get_current_user

BACKEND = Path(__file__).resolve().parents[1]
BODY = {"requstedData": "ENCRYPTED-PAYLOAD-SECRET", "requestedDataType": "T", "requestMode": "enc", "version": "1"}
LIMITS = dsv2.HELPER_LIMITS


@pytest.fixture(autouse=True)
def isolated_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(shared_limits, "DB_PATH", tmp_path / "limits" / "shared.sqlite3")
    monkeypatch.setattr(shared_limits, "_local", threading.local())
    monkeypatch.setattr(rl, "_limiter", rl.RateLimiter())
    monkeypatch.setattr(rl, "_concurrency", rl.ConcurrencyLimiter())


@pytest.fixture
def upstream(monkeypatch):
    state = {"mode": "ok", "calls": 0}

    def fake_post(url, json=None, timeout=None):
        state["calls"] += 1
        mode = state["mode"]
        if mode == "timeout":
            raise httpx.ReadTimeout("timed out")
        if mode == "refused":
            raise httpx.ConnectError("refused")
        if mode == "throttled":
            return httpx.Response(429, headers={"Retry-After": "40"}, text="slow down")
        if mode == "503":
            return httpx.Response(503, text="busy")
        if mode == "garbage":
            return httpx.Response(200, text="<html>")
        return httpx.Response(200, json={"encryptedRequest": "x", "encryptionKeyID": "k", "errorMsg": None})
    monkeypatch.setattr(dsv2.httpx, "post", fake_post)
    return state


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(dsv2.router)
    def user(request: Request):
        return SimpleNamespace(employee_id=request.headers.get("x-emp", "E1"), role="Supervisor")
    app.dependency_overrides[get_current_user] = user
    return TestClient(app)


def helper(client, emp="E1"):
    return client.post("/checksheet/signature-v2/embridge-helper", json=BODY, headers={"x-emp": emp})


# ------------------------------------------------------------------ in-process behaviour --------


def test_a_legitimate_batch_fits(client, upstream):
    # 20 signatures x 6 helper calls (median 6 on 22 Oct); busiest real 5-min window was 101 calls
    assert all(helper(client).status_code == 200 for _ in range(120))


def test_excess_is_refused_locally_with_a_usable_retry_after(client, upstream, monkeypatch):
    clock = [1_000_000.0]
    monkeypatch.setattr(shared_limits.time, "time", lambda: clock[0])
    for _ in range(120):
        assert helper(client).status_code == 200
        clock[0] += 1.0
    refused = helper(client)
    assert refused.status_code == 429 and refused.headers["X-RateLimit-Scope"] == "local"
    assert upstream["calls"] == 120                        # the refused call never reached the provider
    clock[0] += int(refused.headers["Retry-After"])
    assert helper(client).status_code == 200               # waiting exactly Retry-After succeeds


def test_users_are_independent(client, upstream):
    for _ in range(120):
        helper(client, "E1")
    assert helper(client, "E1").status_code == 429
    assert helper(client, "E2").status_code == 200


def test_slots_are_released_after_each_request(client, upstream):
    for _ in range(10):
        assert helper(client).status_code == 200
    with sqlite3.connect(shared_limits.DB_PATH) as con:
        assert con.execute("SELECT COUNT(*) FROM slots").fetchone()[0] == 0


def test_a_live_owners_slot_is_never_taken_even_with_a_lapsed_lease(monkeypatch):
    # renewal failure must not let a 5th call in beside 4 that are still running
    clock = [5_000.0]
    monkeypatch.setattr(shared_limits.time, "time", lambda: clock[0])
    kw = dict(max_requests=1000, window_seconds=300, max_in_flight=4, lease_seconds=30)
    tokens = [shared_limits.admit("A", "E1", **kw) for _ in range(4)]   # this (live) process holds 4
    clock[0] += 3600                                                     # no renewal for an hour
    with pytest.raises(shared_limits.Refused) as busy:
        shared_limits.admit("A", "E1", **kw)
    assert busy.value.reason == "concurrency"
    shared_limits.release(tokens[0])
    shared_limits.admit("A", "E1", **kw)                                 # freed only by its owner


def _hold_slot_and_die(db_path, ready):
    shared_limits.DB_PATH = Path(db_path)
    shared_limits._local = threading.local()
    shared_limits.admit("A", "E9", max_requests=1000, window_seconds=300, max_in_flight=1, lease_seconds=30)
    ready.set()
    os._exit(0)                                                      # dies without releasing


def test_a_dead_workers_slot_is_quarantined_until_its_lease_lapses(monkeypatch):
    ctx = multiprocessing.get_context("fork")
    ready = ctx.Event()
    child = ctx.Process(target=_hold_slot_and_die, args=(str(shared_limits.DB_PATH), ready))
    child.start(); ready.wait(10); child.join(10)                    # dead and reaped
    kw = dict(max_requests=1000, window_seconds=300, max_in_flight=1, lease_seconds=30)
    with pytest.raises(shared_limits.Refused):                       # eMudhra may still be processing
        shared_limits.admit("A", "E9", **kw)
    later = time.time() + 31
    monkeypatch.setattr(shared_limits.time, "time", lambda: later)
    shared_limits.admit("A", "E9", **kw)                             # lease lapsed: freed


def test_a_zombie_worker_counts_as_dead(monkeypatch):
    kw = dict(max_requests=1000, window_seconds=300, max_in_flight=1, lease_seconds=30)
    shared_limits.admit("A", "Z0", **kw)                              # create the store before forking
    pid = os.fork()
    if pid == 0:
        shared_limits._local = threading.local()
        try:
            shared_limits.admit("A", "Z1", **kw)
        finally:
            os._exit(0)
    try:
        for _ in range(100):                                          # exited, NOT reaped: a zombie
            if Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                break
            time.sleep(0.05)
        later = time.time() + 31
        monkeypatch.setattr(shared_limits.time, "time", lambda: later)
        shared_limits.admit("A", "Z1", **kw)                          # zombie's lapsed slot freed
    finally:
        os.waitpid(pid, 0)


def test_store_unavailable_fails_closed(client, upstream, caplog, monkeypatch, tmp_path):
    blocked = tmp_path / "ro"; blocked.mkdir(); blocked.chmod(0o500)
    monkeypatch.setattr(shared_limits, "DB_PATH", blocked / "sub" / "shared.sqlite3")
    with caplog.at_level(logging.ERROR, logger="app.security"):
        response = helper(client)
    blocked.chmod(0o700)
    assert response.status_code == 503 and response.headers["Retry-After"] == "60"
    assert "X-RateLimit-Scope" not in response.headers                  # never auto-retried
    assert upstream["calls"] == 0                                        # nothing forwarded
    assert any("fail closed" in r.getMessage() and r.category == "io_error" for r in caplog.records)


def test_a_lock_timeout_is_a_store_failure_not_an_admit(client, upstream, monkeypatch, caplog):
    monkeypatch.setattr(shared_limits, "BUSY_TIMEOUT_S", 0.2)
    helper(client)                                                       # create the store
    holder = sqlite3.connect(shared_limits.DB_PATH, timeout=1, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")                                    # another process holds the lock
    monkeypatch.setattr(shared_limits, "_local", threading.local())     # fresh connection, new timeout
    try:
        with caplog.at_level(logging.ERROR, logger="app.security"):
            assert helper(client).status_code == 503
    finally:
        holder.execute("ROLLBACK"); holder.close()
    assert upstream["calls"] == 1
    assert any(getattr(r, "category", None) == "lock_timeout" for r in caplog.records)
    assert helper(client).status_code == 200                            # recovers once the lock is free


def test_a_reused_pid_or_another_boot_cannot_keep_a_slot(monkeypatch):
    kw = dict(max_requests=1000, window_seconds=300, max_in_flight=1, lease_seconds=30)
    shared_limits.admit("A", "E5", **kw)                                 # creates the store
    boot, pid, start = shared_limits.worker_identity().rsplit(":", 2)
    lapsed = time.time() - 1
    with sqlite3.connect(shared_limits.DB_PATH) as con:
        con.execute("DELETE FROM slots")
        con.execute("INSERT INTO slots VALUES ('reused', 'A', 'E5', ?, ?)", (f"{boot}:{pid}:{int(start) + 7}", lapsed))
        con.execute("INSERT INTO slots VALUES ('oldboot', 'A', 'E6', ?, ?)", (f"other-boot:{pid}:{start}", lapsed))
        con.execute("INSERT INTO slots VALUES ('mine', 'A', 'E7', ?, ?)", (f"{boot}:{pid}:{start}", lapsed))
    shared_limits.admit("A", "E5", **kw)                                 # same live PID, different start time: freed
    shared_limits.admit("A", "E6", **kw)                                 # same PID and start time, other boot: freed
    with pytest.raises(shared_limits.Refused):                           # really this live process: kept
        shared_limits.admit("A", "E7", **kw)


def test_renewal_keeps_a_long_running_call_and_blocks_replacements():
    kw = dict(max_requests=1000, window_seconds=300, max_in_flight=1, lease_seconds=1.0)
    token = shared_limits.admit("A", "LONG", **kw)
    with shared_limits.LeaseKeeper(token, 1.0, 0.2):
        time.sleep(2.5)                                                  # 2.5 x the lease, still renewing
        with pytest.raises(shared_limits.Refused) as busy:
            shared_limits.admit("A", "LONG", **kw)
        assert busy.value.reason == "concurrency"                        # active slot was NOT pruned
    shared_limits.release(token)
    shared_limits.admit("A", "LONG", **kw)


@pytest.mark.parametrize("mode,held", [("timeout", True), ("refused", False), ("503", False), ("ok", False)])
def test_unknown_provider_outcome_keeps_the_slot_in_quarantine(client, upstream, monkeypatch, mode, held):
    # timeout after sending: eMudhra may still be working -> slot stays counted for one more lease;
    # no connection, or any answer (even an error): freed at once
    clock = [20_000.0]
    monkeypatch.setattr(shared_limits.time, "time", lambda: clock[0])
    upstream["mode"] = mode
    helper(client)
    with sqlite3.connect(shared_limits.DB_PATH) as con:
        rows = con.execute("SELECT owner, expires FROM slots").fetchall()
    if not held:
        assert rows == []
        return
    assert rows == [(shared_limits.QUARANTINE, clock[0] + LIMITS["lease_seconds"])]
    for _ in range(LIMITS["max_in_flight"] - 1):
        helper(client)                                                  # 4 timeouts: 4 quarantined
    upstream["mode"] = "ok"
    refused = helper(client)
    assert refused.status_code == 429 and refused.headers["X-RateLimit-Scope"] == "local"
    clock[0] += LIMITS["lease_seconds"]
    assert helper(client).status_code == 200                            # quarantine over


def test_a_failed_release_is_retried_and_holds_the_slot_meanwhile(monkeypatch):
    kw = dict(max_requests=1000, window_seconds=300, max_in_flight=1, lease_seconds=30)
    token = shared_limits.admit("A", "R1", **kw)
    real = shared_limits._apply_release
    def broken(con, tok, hold):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(shared_limits, "_apply_release", broken)
    assert shared_limits.release(token) is False                        # store refused the write
    monkeypatch.setattr(shared_limits, "_apply_release", real)
    with sqlite3.connect(shared_limits.DB_PATH) as con:
        assert con.execute("SELECT COUNT(*) FROM slots").fetchone()[0] == 1   # still held: errs safe
    shared_limits.admit("A", "R1", **kw)                                # next admission applies it first
    assert shared_limits._pending_release == {}


def _first_open(db_path, barrier, out):
    shared_limits.DB_PATH = Path(db_path)
    shared_limits._local = threading.local()
    barrier.wait()
    try:
        shared_limits.release(shared_limits.admit("A", f"K{os.getpid()}", max_requests=1000, window_seconds=300,
                                                  max_in_flight=100, lease_seconds=30))
        out.put("ok")
    except Exception as exc:                                         # noqa: BLE001 - report, don't hide
        out.put(f"{type(exc).__name__}:{getattr(exc, 'category', exc)}")


def _race(db_path, n):
    ctx = multiprocessing.get_context("fork")
    barrier, out = ctx.Barrier(n), ctx.Queue()
    procs = [ctx.Process(target=_first_open, args=(str(db_path), barrier, out)) for _ in range(n)]
    [p.start() for p in procs]
    results = [out.get(timeout=30) for _ in procs]
    [p.join(10) for p in procs]
    return results


def test_concurrent_first_use_cold_start_and_restart_never_fail(tmp_path):
    # Production creates the store on first use, in whichever workers get requests first. Race
    # 8 processes (2x production's workers) through first-open on a missing file, 30 times, then
    # again on the existing file (restart). Every one must be admitted - no 503 at cold start.
    failures = []
    for round_ in range(30):
        db = tmp_path / f"r{round_}" / "run" / "shared-limits.sqlite3"
        failures += [r for r in _race(db, 8) if r != "ok"]               # cold start: no file, no dir
        failures += [r for r in _race(db, 8) if r != "ok"]               # restart: file exists
    assert failures == []
    with sqlite3.connect(db) as con:
        assert con.execute("PRAGMA user_version").fetchone()[0] == shared_limits.SCHEMA_VERSION
        assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_store_permissions_are_private(tmp_path, monkeypatch):
    run = tmp_path / "run"; run.mkdir(mode=0o755); run.chmod(0o755)     # pre-existing, too open
    monkeypatch.setattr(shared_limits, "DB_PATH", run / "shared-limits.sqlite3")
    shared_limits.admit("A", "P1", max_requests=10, window_seconds=300, max_in_flight=1, lease_seconds=30)
    modes = {p.name: oct(p.stat().st_mode & 0o777) for p in [run, *run.iterdir()]}
    assert modes == {"run": "0o700", "shared-limits.sqlite3": "0o600",
                     "shared-limits.sqlite3-wal": "0o600", "shared-limits.sqlite3-shm": "0o600"}


@pytest.mark.parametrize("ddl", [
    "CREATE TABLE slots (token TEXT PRIMARY KEY, action TEXT, key TEXT, pid INTEGER, expires REAL)",  # earlier draft
    "PRAGMA user_version = 99",                                                                        # a future schema
])
def test_an_incompatible_store_fails_closed_with_a_clear_category(client, upstream, caplog, ddl):
    shared_limits.DB_PATH.parent.mkdir(parents=True)
    with sqlite3.connect(shared_limits.DB_PATH) as con:
        con.execute(ddl)
    with caplog.at_level(logging.ERROR, logger="app.security"):
        response = helper(client)
    assert response.status_code == 503 and upstream["calls"] == 0
    assert any(getattr(r, "category", None) == "schema_mismatch" for r in caplog.records)


def test_cleanup_prunes_expired_entries_for_every_employee(monkeypatch):
    clock = [10_000.0]
    monkeypatch.setattr(shared_limits.time, "time", lambda: clock[0])
    kw = dict(max_requests=1000, window_seconds=300, max_in_flight=100, lease_seconds=30)
    for emp in ("OLD1", "OLD2", "OLD3"):
        shared_limits.release(shared_limits.admit("A", emp, **kw))
    clock[0] += 301
    shared_limits.release(shared_limits.admit("A", "NEW", **kw))
    with sqlite3.connect(shared_limits.DB_PATH) as con:
        assert [r[0] for r in con.execute("SELECT key FROM hits")] == ["NEW"]
        assert con.execute("SELECT COUNT(*) FROM slots").fetchone()[0] == 0


def test_admission_latency(capsys):
    kw = dict(max_requests=100000, window_seconds=300, max_in_flight=100, lease_seconds=30)
    shared_limits.release(shared_limits.admit("A", "LAT", **kw))
    samples = []
    for _ in range(200):
        t0 = time.perf_counter(); tok = shared_limits.admit("A", "LAT", **kw); shared_limits.release(tok)
        samples.append((time.perf_counter() - t0) * 1000)
    samples.sort()
    with capsys.disabled():
        print(f"\n  admit+release latency: p50 {samples[100]:.2f} ms, p99 {samples[198]:.2f} ms")
    assert samples[198] < 250


@pytest.mark.parametrize("mode,category,status,scope", [
    ("timeout", "timeout", 502, None),
    ("refused", "connect_error", 502, None),
    ("503", "upstream_status", 502, None),
    ("garbage", "invalid_response", 502, None),
    ("throttled", "upstream_throttled", 429, "upstream"),
])
def test_failures_are_categorised_sanitised_and_distinguished(client, upstream, caplog, mode, category, status, scope):
    upstream["mode"] = mode
    with caplog.at_level(logging.WARNING, logger="app.digital_signature_v2"):
        response = helper(client)
    assert response.status_code == status
    assert response.headers.get("X-RateLimit-Scope") == scope        # upstream throttling != local
    assert "(ref " in response.json()["detail"]
    record = "\n".join(r.getMessage() for r in caplog.records if r.name == "app.digital_signature_v2")
    assert f"category={category}" in record and "latency_ms=" in record and "mode=enc" in record
    assert "ENCRYPTED-PAYLOAD-SECRET" not in record and "ENCRYPTED-PAYLOAD-SECRET" not in response.text


def test_prepare_and_complete_keep_their_own_separate_limit(client, upstream):
    for _ in range(120):
        helper(client)
    # RATE_LIMIT_DIGITAL_SIGNATURE (20 per 5 min, unchanged) is untouched by the helper's budget
    for _ in range(20):
        rl._limiter.check("E1", 20, 300, "RATE_LIMIT_DIGITAL_SIGNATURE")
    with pytest.raises(Exception) as refused:
        rl._limiter.check("E1", 20, 300, "RATE_LIMIT_DIGITAL_SIGNATURE")
    assert refused.value.status_code == 429 and refused.value.headers["X-RateLimit-Scope"] == "local"


# ------------------------------------------------------------- four real worker processes --------


class _Stub(BaseHTTPRequestHandler):
    delay = {"slow": 3.0, "long": 6.0, "hang": 30.0}
    in_flight = 0
    lock = threading.Lock()

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with _Stub.lock:
            _Stub.in_flight += 1
        try:
            time.sleep(self.delay.get(body.get("requestedDataType"), 0))
            data = b'{"encryptedRequest":"x","encryptionKeyID":"k","errorMsg":null}'
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
        finally:
            with _Stub.lock:
                _Stub.in_flight -= 1


def _unix(sock_path):
    class UnixConnection(http.client.HTTPConnection):
        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); self.sock.settimeout(60)
            self.sock.connect(sock_path)
    return UnixConnection("localhost")


def _ping(sock_path):
    """A request that never touches the limiter (404), so the shared store is NOT created by it."""
    conn = _unix(sock_path); conn.request("GET", "/not-a-route"); r = conn.getresponse(); r.read()
    return r.getheader("X-Worker-PID")


def _post(sock_path, emp, kind="T"):
    conn = _unix(sock_path)
    body = json.dumps({**BODY, "requestedDataType": kind})
    conn.request("POST", "/checksheet/signature-v2/embridge-helper", body=body,
                 headers={"Content-Type": "application/json", "x-emp": emp})
    r = conn.getresponse(); text = r.read().decode()
    reason = "concurrency" if "in progress" in text else "rate" if r.status == 429 else None
    return r.status, r.getheader("X-Worker-PID"), r.getheader("X-RateLimit-Scope"), reason


@pytest.fixture
def four_workers(tmp_path):
    stub = ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    sock = tmp_path / "g.sock"
    env = {**os.environ, "STUB_URL": f"http://127.0.0.1:{stub.server_port}/helper",
           "BLDCMS_SHARED_LIMITS_DB": str(tmp_path / "shared.sqlite3"), "DATABASE_URL": f"sqlite:///{tmp_path}/t.db",
           "JWT_SECRET_KEY": "test-only", "BLDCMS_LOG_DIR": str(tmp_path / "logs"),
           "BLDCMS_HELPER_LEASE_SECONDS": "2", "BLDCMS_HELPER_LEASE_RENEW_SECONDS": "0.5"}
    # The APP database (not the limiter's store): app.database.database runs create_all() on import.
    # This harness gives it a brand-new empty SQLite file, so 4 importing workers can race to create
    # its tables. Production cannot hit that: it is PostgreSQL with every table already present, so
    # create_all() only checks (0 boot failures in 739 worker boots, 1 Sep-24 Oct). Create them once
    # here. The limiter's OWN store is deliberately left uncreated - see the cold-start test below.
    subprocess.run([sys.executable, "-c", "import app.database.database"], cwd=BACKEND, env=env, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proc = subprocess.Popen(
        [str(Path(sys.executable).parent / "gunicorn"), "-w", "4", "-k", "uvicorn.workers.UvicornWorker",
         "--bind", f"unix:{sock}", "--chdir", str(BACKEND), "--graceful-timeout", "2", "tests._helper_limit_app:app"],
        env=env, stdout=subprocess.DEVNULL, stderr=open(tmp_path / "gunicorn.err", "w"), start_new_session=True)
    ready = False
    for _ in range(450):                                   # up to 90 s for 4 workers to import the app
        workers = subprocess.run(["pgrep", "-P", str(proc.pid)], capture_output=True, text=True).stdout.split()
        if sock.exists() and len(workers) == 4:
            try:
                _ping(str(sock)); time.sleep(1.0)             # let every worker finish importing
                ready = True; break
            except OSError:
                pass
        time.sleep(0.2)
    assert ready, "gunicorn did not bring up 4 workers:\n" + (tmp_path / "gunicorn.err").read_text()[-1500:]
    yield SimpleNamespace(sock=str(sock), db=tmp_path / "shared.sqlite3", proc=proc)
    os.killpg(proc.pid, signal.SIGTERM); proc.wait(15); stub.shutdown()


def _burst(sock, emp, n, kind="T", threads=16):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(threads) as pool:
        return list(pool.map(lambda _: _post(sock, emp, kind), range(n)))


def test_four_workers_enforce_one_aggregate_rate_limit(four_workers):
    # 4 clients, each sending its next call as soon as the last is answered: exactly the in-flight
    # cap, so only the RATE limit may refuse. (A slot released only AFTER the response was sent
    # made this flaky: answered calls still counted as in flight - see scope="function".)
    results = _burst(four_workers.sock, "AGG", 200, threads=4)
    ok = [r for r in results if r[0] == 200]; refused = [r for r in results if r[0] == 429]
    assert len({r[1] for r in results}) >= 3                            # really spread over workers
    assert len(ok) == LIMITS["max_requests"] and len(refused) == 200 - LIMITS["max_requests"]
    assert all(r[2] == "local" and r[3] == "rate" for r in refused)


def test_four_workers_enforce_one_aggregate_concurrency_cap(four_workers):
    results = _burst(four_workers.sock, "CONC", 10, kind="slow", threads=10)
    ok = [r for r in results if r[0] == 200]
    assert len(ok) == LIMITS["max_in_flight"], results                  # 4, not 4 per worker
    assert all(r[3] == "concurrency" for r in results if r[0] == 429)
    assert len({r[1] for r in results}) >= 2


def _workers(proc, want=4, timeout=90):
    for _ in range(int(timeout / 0.2)):
        pids = set(subprocess.run(["pgrep", "-P", str(proc.pid)], capture_output=True, text=True).stdout.split())
        if len(pids) == want:
            return pids
        time.sleep(0.2)
    raise AssertionError(f"expected {want} workers")


def test_four_workers_cold_start_and_reload_never_fail_closed(four_workers):
    # The store does not exist yet. 16 simultaneous first requests (different employees, so no
    # limit applies) land on all 4 workers, each opening/creating the store at once: all must pass.
    from concurrent.futures import ThreadPoolExecutor
    assert not four_workers.db.exists()
    barrier = threading.Barrier(16)
    def first(i):
        barrier.wait(); return _post(four_workers.sock, f"COLD{i}")
    with ThreadPoolExecutor(16) as pool:
        results = list(pool.map(first, range(16)))
    assert [r[0] for r in results] == [200] * 16, results
    assert len({r[1] for r in results}) >= 3                            # several workers raced
    # Reload (what a deploy does): new workers open the EXISTING store; the window survives.
    old = _workers(four_workers.proc)
    os.kill(four_workers.proc.pid, signal.SIGHUP)
    for _ in range(450):
        new = set(subprocess.run(["pgrep", "-P", str(four_workers.proc.pid)], capture_output=True, text=True).stdout.split())
        if len(new) == 4 and not (new & old):
            break
        time.sleep(0.2)
    assert len(new) == 4 and not (new & old), "workers were not replaced"
    time.sleep(1.0)
    barrier = threading.Barrier(16)
    with ThreadPoolExecutor(16) as pool:
        results = list(pool.map(first, range(16)))
    assert [r[0] for r in results] == [200] * 16, results
    with sqlite3.connect(four_workers.db) as con:
        assert con.execute("SELECT COUNT(*) FROM hits WHERE key LIKE 'COLD%'").fetchone()[0] == 32


def test_a_killed_workers_slots_are_quarantined_then_freed(four_workers):
    # 4 calls the provider takes 30 s to answer fill the cap. Kill ONE worker holding some of them:
    # locally its calls are over, but the provider may still be processing them, so their slots stay
    # counted until the lease that worker last renewed lapses (2 s here, 30 s in production) - and
    # are then freed without any restart. Live workers' slots are untouched throughout.
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(4)
    [pool.submit(_post, four_workers.sock, "CRASH", "hang") for _ in range(4)]
    owners = []
    for _ in range(100):
        try:
            with sqlite3.connect(four_workers.db) as con:
                owners = [o for (o,) in con.execute("SELECT owner FROM slots WHERE key='CRASH'")]
        except sqlite3.OperationalError:
            pass                                       # store not created yet (no table): keep polling
        if len(owners) == 4:
            break
        time.sleep(0.1)
    assert len(owners) == 4, owners
    assert _post(four_workers.sock, "CRASH")[0] == 429                  # cap reached
    victim = owners[0]; victim_pid = int(victim.rsplit(":", 2)[1])
    held_by_victim = owners.count(victim)
    os.kill(victim_pid, signal.SIGKILL); killed_at = time.monotonic()
    status, _, scope, reason = _post(four_workers.sock, "CRASH")          # immediately after the kill
    with sqlite3.connect(four_workers.db) as con:
        still = [o for (o,) in con.execute("SELECT owner FROM slots WHERE key='CRASH'")]
    if time.monotonic() - killed_at < 1.4:                               # well inside the 1.5-2 s quarantine
        assert (status, scope, reason) == (429, "local", "concurrency")  # dead worker's slots still count
        assert still.count(victim) == held_by_victim
    for _ in range(50):                                                  # quarantine ends <= one lease later
        time.sleep(0.2)
        status = _post(four_workers.sock, "CRASH")[0]
        if status == 200:
            break
    assert status == 200 and time.monotonic() - killed_at <= 2.0 + 3.0
    # Each slot's quarantine ends when ITS last renewal lapses (renewals run on separate timers), so a
    # victim holding several slots frees them up to one renewal interval apart. Every one must be
    # gone within lease + margin; each admission attempt (even a refused one) prunes.
    while True:
        with sqlite3.connect(four_workers.db) as con:
            remaining = [o for (o,) in con.execute("SELECT owner FROM slots WHERE key='CRASH'")]
        if victim not in remaining or time.monotonic() - killed_at > 2.0 + 3.0:
            break
        time.sleep(0.2); _post(four_workers.sock, "CRASH")
    assert victim not in remaining                                       # freed: no restart needed
    assert len([o for o in remaining if o != victim]) >= 4 - held_by_victim  # live workers kept theirs
    # The limit: the PROVIDER (stub) is still working on the dead worker's orphaned calls. The
    # quarantine is a time bound, not knowledge of the provider: work it continues beyond the
    # lease (here 30 s > 2 s) can overlap a new admission. Locally, never more than 4 at once.
    assert _Stub.in_flight >= 4
    pool.shutdown(wait=False, cancel_futures=True)


def test_four_workers_a_call_outliving_its_lease_keeps_its_slot(four_workers):
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(4)
    calls = [pool.submit(_post, four_workers.sock, "LONGCALL", "long") for _ in range(4)]   # 6 s each; lease 2 s
    time.sleep(4.0)                                         # past 2 lease lengths, calls still running
    assert _post(four_workers.sock, "LONGCALL")[0] == 429   # renewed leases still count: no 5th admitted
    assert all(f.result(timeout=30)[0] == 200 for f in calls)
    assert _post(four_workers.sock, "LONGCALL")[0] == 200   # released once they finished
