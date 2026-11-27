"""Restore rejects invalid snapshots before touching an existing application DB."""
import hashlib
import importlib.util
from pathlib import Path
import sqlite3

import pytest

from app.batches import import_batch
from app.db import SCHEMA, init_db


SCRIPT = Path(__file__).resolve().parents[2] / "q3_deploy/scripts/restore_db.py"
CSV = b"case_ref,applicant_name,id_number,dob,issue_date,image_ref\nRESTORED,Test,TEST-ID-1,1990-01-01,2020-01-01,image.jpg\n"


def restore(source, target):
    assert SCRIPT.is_file(), "Validated restore implementation is missing"
    spec = importlib.util.spec_from_file_location("restore_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.restore_snapshot(source, target)


def references(database):
    with sqlite3.connect(database) as connection:
        return connection.execute("SELECT case_ref FROM cases ORDER BY case_ref").fetchall()


@pytest.mark.parametrize("kind", ["empty", "unrelated", "corrupt", "missing_table", "broken_reference"])
def test_rejected_snapshot_preserves_existing_target(tmp_path, kind):
    source, target = tmp_path / "snapshot.sqlite3", tmp_path / "live.db"
    init_db(str(target))
    import_batch(CSV.replace(b"RESTORED", b"SENTINEL"), db_path=str(target))
    if kind == "empty":
        source.touch()
    elif kind == "corrupt":
        source.write_bytes(b"this is not sqlite")
    elif kind == "unrelated":
        with sqlite3.connect(source) as connection:
            connection.execute("CREATE TABLE unrelated(value TEXT)")
    else:
        init_db(str(source))
        import_batch(CSV, db_path=str(source))
        with sqlite3.connect(source) as connection:
            if kind == "missing_table":
                connection.execute("DROP TABLE metadata")
            else:
                connection.execute("UPDATE cases SET batch_id='absent'")
    with pytest.raises(ValueError, match="snapshot|Snapshot"):
        restore(source, target)
    assert references(target) == [("SENTINEL",)]


def test_valid_snapshot_restores_schema_and_records_without_changing_source(tmp_path):
    source, target = tmp_path / "snapshot.sqlite3", tmp_path / "live.db"
    init_db(str(source))
    import_batch(CSV, db_path=str(source))
    init_db(str(target))
    import_batch(CSV.replace(b"RESTORED", b"OLD"), db_path=str(target))
    original_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    result = restore(source, target)
    assert result["restored_cases"] == 1
    assert references(target) == [("RESTORED",)]
    assert hashlib.sha256(source.read_bytes()).hexdigest() == original_hash


def test_valid_snapshot_after_sqlite_table_rename_round_trip(tmp_path):
    source, target = tmp_path / "snapshot.sqlite3", tmp_path / "live.db"
    init_db(str(source))
    import_batch(CSV, db_path=str(source))
    with sqlite3.connect(source) as connection:
        connection.execute("ALTER TABLE batches RENAME TO temporarily_unavailable")
        connection.execute("ALTER TABLE temporarily_unavailable RENAME TO batches")
    assert restore(source, target)["restored_cases"] == 1
    assert references(target) == [("RESTORED",)]


def test_invalid_snapshot_does_not_create_target(tmp_path):
    source, target = tmp_path / "empty.sqlite3", tmp_path / "missing" / "live.db"
    source.touch()
    with pytest.raises(ValueError):
        restore(source, target)
    assert not target.exists()


def test_source_cannot_be_its_own_restore_target(tmp_path):
    source = tmp_path / "snapshot.sqlite3"
    init_db(str(source))
    import_batch(CSV, db_path=str(source))
    with pytest.raises(ValueError):
        restore(source, source)
    assert references(source) == [("RESTORED",)]


@pytest.mark.parametrize("change", ["required_column", "unique", "default", "foreign_key", "trigger"])
def test_incompatible_constraints_cannot_replace_the_live_database(tmp_path, change):
    source, target = tmp_path / "snapshot.sqlite3", tmp_path / "live.db"
    init_db(str(target))
    import_batch(CSV.replace(b"RESTORED", b"SENTINEL"), db_path=str(target))
    substitutions = {
        "required_column": ("case_ref TEXT NOT NULL,", "required_value TEXT NOT NULL, case_ref TEXT NOT NULL,"),
        "unique": ("UNIQUE (batch_id, case_ref),", ""),
        "default": ("DEFAULT 'pending'", "DEFAULT 'exported'"),
        "foreign_key": ("REFERENCES batches (batch_id)", ""),
    }
    with sqlite3.connect(source) as connection:
        for statement in SCHEMA:
            if change in substitutions:
                statement = statement.replace(*substitutions[change])
            connection.execute(statement)
        if change == "trigger":
            connection.execute("CREATE TRIGGER unexpected AFTER INSERT ON batches BEGIN DELETE FROM cases; END")
    with pytest.raises(ValueError, match="schema"):
        restore(source, target)
    assert references(target) == [("SENTINEL",)]
