"""Validate an application snapshot completely before opening the live database."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

from app.db import SCHEMA


def schema_signature(connection):
    rows = connection.execute("""SELECT type, name, tbl_name, sql FROM sqlite_master
        WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name""").fetchall()
    pattern = r"""'(?:[^']|'')*'|"(?:[^"]|"")*"|`(?:[^`]|``)*`|\[[^\]]*\]|\w+|[^\s]"""

    def normalize(token):
        if token.startswith("'"):
            return token  # Defaults and other string values must stay exact.
        if token[0] in ('"', '`'):
            token = token[1:-1].replace(token[0] * 2, token[0])
        elif token.startswith("["):
            token = token[1:-1]
        return token.casefold()

    # SQLite adds identifier quotes when a table is renamed and renamed back.
    # Ignore that spelling change while retaining every constraint/DDL token.
    return [(kind, name, table, tuple(map(normalize, re.findall(pattern, sql or ""))))
            for kind, name, table, sql in rows]


def validate_snapshot(saved: sqlite3.Connection) -> int:
    """Accept only intact snapshots created with this version's application DDL."""
    try:
        if saved.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("Snapshot failed its integrity check")
        with closing(sqlite3.connect(":memory:")) as expected:
            for statement in SCHEMA:
                expected.execute(statement)
            # Canonical DDL protects defaults, keys, constraints and triggers.
            # Cross-version snapshots need explicit migration.
            if schema_signature(saved) != schema_signature(expected):
                raise ValueError("Snapshot has an incompatible application schema")
        if saved.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ValueError("Snapshot contains broken application references")
        return saved.execute("SELECT count(*) FROM cases").fetchone()[0]
    except sqlite3.Error as error:
        raise ValueError(f"Snapshot validation failed: {error}") from error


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
