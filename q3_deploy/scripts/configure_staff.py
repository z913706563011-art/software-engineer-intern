"""Generate local demo credentials; keep existing valid keys and other settings."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "q1_api"))
from app.staff_settings import StaffAuth
from staff_config import KEYS, read_env


def atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=".staff-", delete=False, mode="w", encoding="utf-8", newline="\n") as stream:
        temporary = Path(stream.name)
        stream.write(text)
    try:
        os.chmod(temporary, 0o600)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def configure(env_file, identity_file):
    env_file, identity_file = Path(env_file), Path(identity_file)
    if not env_file.is_file() or env_file.is_symlink() or identity_file.is_symlink():
        raise ValueError("Copy .env.example to an ordinary local .env file first")
    if env_file.resolve() == identity_file.resolve():
        raise ValueError("Native identity file must differ from .env")
    original = env_file.read_text(encoding="utf-8-sig")
    values = read_env(env_file)
    configured = [bool(values.get(key)) for key in KEYS]
    if not any(configured):
        tokens = {role: secrets.token_urlsafe(32) for role in ("officer", "supervisor")}
        entries = [{"user_id": role + "-demo", "roles": [role],
                    "token_sha256": hashlib.sha256(token.encode()).hexdigest()} for role, token in tokens.items()]
        values = {"STAFF_IDENTITIES_JSON": json.dumps(entries, separators=(",", ":")),
                  "STAFF_OFFICER_TOKEN": tokens["officer"], "STAFF_SUPERVISOR_TOKEN": tokens["supervisor"]}
    elif not all(configured):
        raise ValueError("Existing staff configuration is partial; no keys were replaced")
    config = StaffAuth.from_text(values["STAFF_IDENTITIES_JSON"])
    if any(not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", values[key]) for key in KEYS[1:]):
        raise ValueError("Demo tokens must be locally generated URL-safe secrets")
    officer = config.authenticate(values["STAFF_OFFICER_TOKEN"])
    supervisor = config.authenticate(values["STAFF_SUPERVISOR_TOKEN"])
    if (officer is None or supervisor is None or officer.user_id == supervisor.user_id
            or "officer" not in officer.roles or "supervisor" not in supervisor.roles):
        raise ValueError("Demo tokens must authenticate two different staff identities with the correct roles")
    kept = [line for line in original.splitlines()
            if line.strip().removeprefix("export ").split("=", 1)[0].strip() not in KEYS]
    text = "\n".join(kept).rstrip() + "\n"
    for key in KEYS:
        value = values[key]
        text += key + "=" + ("'" + value + "'" if key == "STAFF_IDENTITIES_JSON" else value) + "\n"
    atomic_write(env_file, text)
    atomic_write(identity_file, json.dumps(json.loads(values["STAFF_IDENTITIES_JSON"]), indent=2) + "\n")
    return {"configured": True, "staff_count": len(config.entries),
            "env_file": str(env_file), "identity_file": str(identity_file), "secrets_printed": False}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path, default=ROOT / "q3_deploy/.env")
    parser.add_argument("--identity-file", type=Path, default=ROOT / ".local/staff-identities.json")
    args = parser.parse_args()
    try:
        print(json.dumps(configure(args.env_file, args.identity_file)))
    except (ValueError, OSError) as error:
        sys.exit(f"Staff configuration failed: {error}")


if __name__ == "__main__":
    main()
