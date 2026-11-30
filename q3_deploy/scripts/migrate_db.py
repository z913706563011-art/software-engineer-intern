"""Convert a validated v1 snapshot into a new v2 copy; never overwrite a file."""
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import NamedTemporaryFile

from app.schema import AUDIT_SCHEMA, validate_snapshot


def _copy_legacy(source: Path, target: Path, *, upgrade: bool) -> dict:
    source, target = Path(source).resolve(), Path(target).resolve()
    if source == target:
        raise ValueError("Migration requires a different new target")
    if target.exists():
        raise FileExistsError("Migration target already exists")
    try:
        saved = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
    except sqlite3.Error as error:
        raise ValueError(f"Snapshot cannot be opened: {error}") from error
    with closing(saved):
        validate_snapshot(saved, version=1)
        target.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=target.parent, prefix=".migration-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
        try:
            with closing(sqlite3.connect(temporary)) as converted:
                saved.backup(converted)
                validate_snapshot(converted, version=1)
                if upgrade:
                    _upgrade_copy(converted)
                count = validate_snapshot(converted, version=2 if upgrade else 1)
                gaps = converted.execute("SELECT count(*) FROM review_history_gaps").fetchone()[0] if upgrade else None
            # Same-directory hard-link creation is atomic and fails if a racing
            # writer has claimed target. rename/replace would overwrite on POSIX.
            os.link(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    result = {"source": source.name, "target": target.name, "schema_version": 2 if upgrade else 1, "cases": count}
    if upgrade:
        result["history_gaps"] = gaps
    return result


def _upgrade_copy(converted):
    with converted:
        converted.execute("PRAGMA foreign_keys=ON")
        converted.execute("BEGIN IMMEDIATE")
        for statement in AUDIT_SCHEMA:
            converted.execute(statement)
        migrated_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        converted.execute("""INSERT INTO review_history_gaps(case_id,migrated_at)
            SELECT case_id,? FROM cases WHERE status IN
            ('stage1_approved','stage1_rejected','stage2_approved','stage2_rejected','exported')""", (migrated_at,))
        converted.execute("INSERT OR REPLACE INTO metadata(key,value) VALUES('schema_version','2')")


def migrate_snapshot(source: Path, target: Path) -> dict:
    return _copy_legacy(source, target, upgrade=True)


def capture_legacy_snapshot(source: Path, target: Path) -> dict:
    """Copy the final v1 database after the shell guard has stopped both writers."""
    return _copy_legacy(source, target, upgrade=False)


def main():
    if len(sys.argv) != 3 or any(Path(value).name != value or value in (".", "..") for value in sys.argv[1:]):
        sys.exit("Supply OLD NEW basenames, or --capture FINAL-v1, inside /backups")
    capture = sys.argv[1] == "--capture"
    names = sys.argv[2:] if capture else sys.argv[1:]
    paths = [(Path("/backups") / value).resolve() for value in names]
    if any(path.parent != Path("/backups") for path in paths):
        sys.exit("Snapshots must stay inside /backups")
    try:
        if capture:
            print(json.dumps(capture_legacy_snapshot(Path(os.environ["DATABASE_PATH"]), paths[0])))
        else:
            print(json.dumps(migrate_snapshot(*paths)))
    except (ValueError, OSError, sqlite3.Error) as error:
        sys.exit(f"Migration failed: {error}")


if __name__ == "__main__":
    main()
