"""Validate an application snapshot completely before opening the live database."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys

from app.schema import schema_signature, validate_snapshot


def restore_snapshot(snapshot: Path, database: Path) -> dict:
    snapshot, database = Path(snapshot).resolve(), Path(database).resolve()
    if snapshot == database:
        raise ValueError("Snapshot and live database must be different files")
    try:
        saved = sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)
    except sqlite3.Error as error:
        raise ValueError(f"Snapshot cannot be opened: {error}") from error
    with closing(saved):
        count = validate_snapshot(saved)
        database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(database)) as live:
            saved.backup(live)
        return {"snapshot": snapshot.name, "restored_cases": count}


def main():
    if len(sys.argv) != 2 or Path(sys.argv[1]).name != sys.argv[1] or sys.argv[1] in (".", ".."):
        sys.exit("Supply one snapshot basename from /backups")
    snapshot = (Path("/backups") / sys.argv[1]).resolve()
    if snapshot.parent != Path("/backups"):
        sys.exit("Snapshot must stay inside /backups")
    try:
        result = restore_snapshot(snapshot, Path(os.environ["DATABASE_PATH"]))
    except (ValueError, OSError, sqlite3.Error, KeyError) as error:
        sys.exit(f"Restore failed: {error}")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
