import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "q3_deploy/scripts/configure_staff.py"


def configure(env, identity):
    assert SCRIPT.exists(), "Local staff credential generator is missing"
    return subprocess.run([sys.executable, "-S", str(SCRIPT), "--env-file", str(env), "--identity-file", str(identity)],
                          text=True, capture_output=True, timeout=10)


def values(env):
    result = {}
    for line in env.read_text().splitlines():
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            result[key] = value.strip().strip("'")
    return result


def test_setup_generates_separate_local_credentials_without_printing_or_resetting_them(tmp_path):
    env, identity = tmp_path / ".env", tmp_path / "staff-identities.json"
    env.write_text("# keep my deployment settings\nPORT=8123\nBACKUP_DIR=./my-backups\nSTAFF_IDENTITIES_JSON=\nSTAFF_OFFICER_TOKEN=\nSTAFF_SUPERVISOR_TOKEN=\n")
    response = configure(env, identity)
    assert response.returncode == 0, response.stderr
    configured = values(env)
    assert configured["PORT"] == "8123" and configured["BACKUP_DIR"] == "./my-backups"
    officer, supervisor = configured["STAFF_OFFICER_TOKEN"], configured["STAFF_SUPERVISOR_TOKEN"]
    assert officer != supervisor and len(officer) >= 32 and len(supervisor) >= 32
    entries = json.loads(configured["STAFF_IDENTITIES_JSON"])
    assert json.loads(identity.read_text()) == entries
    assert {row["user_id"] for row in entries} == {"officer-demo", "supervisor-demo"}
    assert {row["token_sha256"] for row in entries} == {hashlib.sha256(value.encode()).hexdigest() for value in (officer, supervisor)}
    assert all(value not in response.stdout + response.stderr + identity.read_text() for value in (officer, supervisor))
    original = env.read_bytes(), identity.read_bytes()
    assert configure(env, identity).returncode == 0
    assert (env.read_bytes(), identity.read_bytes()) == original


@pytest.mark.parametrize("broken", ["STAFF_IDENTITIES_JSON=not-json\n", "STAFF_OFFICER_TOKEN=already-configured\n"])
def test_setup_does_not_silently_replace_partial_or_invalid_existing_credentials(tmp_path, broken):
    env, identity = tmp_path / ".env", tmp_path / "staff.json"
    env.write_text("PORT=8123\n" + broken)
    before = env.read_bytes()
    response = configure(env, identity)
    assert response.returncode != 0
    assert env.read_bytes() == before
    assert not identity.exists()


def test_setup_requires_an_explicit_existing_env_file(tmp_path):
    env, identity = tmp_path / "absent.env", tmp_path / "staff.json"
    response = configure(env, identity)
    assert response.returncode != 0
    assert not env.exists() and not identity.exists()


def test_smoke_accepts_complete_environment_tokens_without_an_env_file(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    from staff_config import load_staff_tokens
    expected = {"officer": "o" * 43, "supervisor": "s" * 43}
    for role, token in expected.items():
        monkeypatch.setenv("STAFF_" + role.upper() + "_TOKEN", token)
    assert load_staff_tokens(tmp_path / "absent.env") == expected
