"""ASGI app for tests/test_signing_rate_limits.py ONLY - run by a real gunicorn with several workers.

The real emBridge-helper router and limits; identity comes from an `x-emp` header (no login, no
token, no database user), and the provider URL points at a local stub (env STUB_URL) - nothing is
ever sent to eMudhra. Each response says which worker served it (X-Worker-PID)."""
import os
from types import SimpleNamespace

from fastapi import FastAPI, Request

from app.api import digital_signature_v2 as dsv2
from app.security.dependencies import get_current_user

dsv2.EMBRIDGE_HELPER_URL = os.environ["STUB_URL"]

app = FastAPI()
app.include_router(dsv2.router)


def _user(request: Request):
    return SimpleNamespace(employee_id=request.headers.get("x-emp", "E1"), role="Supervisor")


app.dependency_overrides[get_current_user] = _user


@app.middleware("http")
async def _worker_pid(request, call_next):
    response = await call_next(request)
    response.headers["X-Worker-PID"] = str(os.getpid())
    return response
