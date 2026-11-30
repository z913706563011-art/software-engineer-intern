"""Local dotenv helpers: parse assignments as data, never execute a shell file."""
import os
from pathlib import Path
import re


KEYS = ("STAFF_IDENTITIES_JSON", "STAFF_OFFICER_TOKEN", "STAFF_SUPERVISOR_TOKEN")


def read_env(path):
    values = {}
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        value = line.strip()
        if not value or value.startswith("#") or "=" not in value:
            continue
        key, value = value.removeprefix("export ").split("=", 1)
        key, value = key.strip(), value.strip()
        if key not in KEYS:
            continue
        if value[:1] in ("'", '"'):
            if len(value) < 2 or value[-1] != value[0]:
                raise ValueError("Invalid staff dotenv quoting")
            value = value[1:-1]
        values[key] = value
    return values


def load_staff_tokens(path):
    values = read_env(path) if Path(path).is_file() else {}
    tokens = {role: os.environ.get(key, values.get(key, "")) for role, key in
              (("officer", "STAFF_OFFICER_TOKEN"), ("supervisor", "STAFF_SUPERVISOR_TOKEN"))}
    if any(not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", value) for value in tokens.values()):
        raise ValueError("Run python3 scripts/configure_staff.py before the smoke test")
    return tokens
