"""Publish only validated online snapshots, then retain the newest seven."""
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import NamedTemporaryFile
from uuid import uuid4

from scripts.restore_db import validate_snapshot


def create_backup(source: Path, directory: Path) -> dict:
    source, directory = Path(source).resolve(), Path(directory)
    with NamedTemporaryFile(dir=directory, prefix=".backup-", suffix=".tmp", delete=False) as temp:
        temporary = Path(temp.name)
    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as live:
            with closing(sqlite3.connect(temporary)) as backup:
                live.backup(backup)
                validate_snapshot(backup)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        snapshot = directory / f"app-{stamp}-{uuid4().hex}.sqlite3"
        temporary.replace(snapshot)
    finally:
        temporary.unlink(missing_ok=True)

    owned = re.compile(r"app-\d{8}T\d{12}Z-[0-9a-f]{32}\.sqlite3")

    def snapshots_in_directory():
        return sorted(path for path in directory.iterdir()
                      if owned.fullmatch(path.name) and not path.is_symlink() and path.is_file())

    snapshots = snapshots_in_directory()
    for expired in snapshots[:-7]:
        expired.unlink(missing_ok=True)
    return {"backup": snapshot.name,
            "before_retention": [path.name for path in snapshots],
            "retained": [path.name for path in snapshots_in_directory()]}


if __name__ == "__main__":
    try:
        print(json.dumps(create_backup(Path(os.environ["DATABASE_PATH"]), Path("/backups"))))
    except (ValueError, OSError, sqlite3.Error, KeyError) as error:
        sys.exit(f"Backup failed: {error}")
