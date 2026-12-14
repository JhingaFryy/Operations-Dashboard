"""JWT signing-key configuration: environment only, no fallback, fail fast.

app/security/jwt.py used to fall back to a literal key in source when JWT_SECRET_KEY was unset, so a
process started without its configuration signed tokens with a key anyone holding the source could
use to forge them - Admin tokens included. These tests pin the replacement behaviour.

The key is read at IMPORT time, so the missing/empty cases run in a fresh subprocess each: an
already-imported module in this test process would otherwise mask the failure entirely.
"""

import ast
import os
import secrets
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
JWT_SOURCE = BACKEND / "app" / "security" / "jwt.py"


def _import_jwt_in_subprocess(jwt_value):
    """Imports app.security.jwt in a clean interpreter with JWT_SECRET_KEY set to `jwt_value`
    (None = absent). Every other variable is inherited, so only the key differs."""
    env = dict(os.environ)
    env.pop("JWT_SECRET_KEY", None)
    if jwt_value is not None:
        env["JWT_SECRET_KEY"] = jwt_value
    return subprocess.run(
        [sys.executable, "-c", "import app.security.jwt"],
        cwd=BACKEND, env=env, capture_output=True, text=True, timeout=60,
    )


# =============================================================================================
# 1-2. Fail fast.
# =============================================================================================


def test_missing_key_refuses_to_import():
    result = _import_jwt_in_subprocess(None)
    assert result.returncode != 0
    assert "RuntimeError" in result.stderr
    assert "JWT_SECRET_KEY is required but not configured" in result.stderr


def test_empty_key_refuses_to_import():
    result = _import_jwt_in_subprocess("")
    assert result.returncode != 0
    assert "JWT_SECRET_KEY is required but not configured" in result.stderr


def test_the_failure_never_echoes_a_secret_from_the_environment():
    """The message is fixed text. Planting a recognisable value in ANOTHER variable proves the
    error path does not dump the environment either."""
    sentinel = "SENTINEL" + secrets.token_hex(8)
    env = dict(os.environ)
    env.pop("JWT_SECRET_KEY", None)
    env["UNRELATED_SECRET_FOR_TEST"] = sentinel
    result = subprocess.run(
        [sys.executable, "-c", "import app.security.jwt"],
        cwd=BACKEND, env=env, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode != 0
    assert sentinel not in result.stderr and sentinel not in result.stdout


def test_a_present_key_imports_cleanly():
    result = _import_jwt_in_subprocess(secrets.token_hex(32))
    assert result.returncode == 0, result.stderr[-400:]


# =============================================================================================
# 3. An explicit key signs and verifies.
# =============================================================================================


def test_the_module_key_is_exactly_the_environment_value():
    from app.security import jwt as jwt_module

    assert jwt_module.SECRET_KEY == os.environ["JWT_SECRET_KEY"]


def test_round_trip_with_the_configured_key():
    from app.security.jwt import create_access_token, decode_access_token

    token = create_access_token({"sub": "EMP001", "role": "Admin"}, expires_delta=timedelta(minutes=5))
    payload = decode_access_token(token)
    assert payload is not None
    assert payload["sub"] == "EMP001"
    assert payload["role"] == "Admin"


def test_a_token_signed_with_any_other_key_is_rejected():
    """The property the fix exists for: a token forged with a key that is not the configured one
    - such as the old source-known default - must not verify."""
    from jose import jwt as jose_jwt

    from app.security.jwt import ALGORITHM, decode_access_token

    forged = jose_jwt.encode({"sub": "EMP001", "role": "Admin", "exp": 4102444800},
                             "not-the-configured-key", algorithm=ALGORITHM)
    assert decode_access_token(forged) is None


# =============================================================================================
# 4. No default key remains in the source.
# =============================================================================================


def _secret_key_assignment():
    tree = ast.parse(JWT_SOURCE.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "SECRET_KEY" for t in node.targets):
            return node
    raise AssertionError("SECRET_KEY assignment not found in app/security/jwt.py")


def test_secret_key_is_read_with_no_default_argument():
    call = _secret_key_assignment().value
    assert isinstance(call, ast.Call), "SECRET_KEY must come from an os.getenv(...) call"
    assert ast.unparse(call.func) in ("os.getenv", "os.environ.get")
    assert len(call.args) == 1, "a second positional argument would be a fallback key"
    assert call.keywords == [], "a default= keyword would be a fallback key"
    assert isinstance(call.args[0], ast.Constant) and call.args[0].value == "JWT_SECRET_KEY"


def test_no_long_string_literal_in_jwt_py_could_be_a_key():
    """Any string constant that is not a docstring, a log/error message or a claim name is
    suspicious. Messages contain spaces; a key does not."""
    tree = ast.parse(JWT_SOURCE.read_text(encoding="utf-8"))
    suspicious = [
        node.value for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        and len(node.value) >= 16 and " " not in node.value
    ]
    assert suspicious == [], f"{len(suspicious)} key-shaped literal(s) in jwt.py"


def test_only_one_env_name_is_used_for_the_signing_key():
    """JWT_SECRET_KEY is the production name. A second accepted name (JWT_SECRET, SECRET_KEY) would
    be a silent alternative configuration path."""
    source = JWT_SOURCE.read_text(encoding="utf-8")
    assert 'getenv("JWT_SECRET")' not in source
    assert 'getenv("SECRET_KEY")' not in source
    assert source.count("getenv(") == 1
