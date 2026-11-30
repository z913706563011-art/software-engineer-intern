import hashlib
import importlib.util
from pathlib import Path
import sqlite3
from contextlib import closing

import pytest

from app.db import init_db

ROOT = Path(__file__).resolve().parents[2]
OLD_SQL = (Path(__file__).parent / "fixtures/schema_v1.sql").read_text()
CONTENT = b"case_id,case_ref\r\nC3,R3\r\n"


def legacy(path):
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript(OLD_SQL)
        connection.execute("INSERT INTO batches VALUES ('B',3,3,0,'[]')")
        for number, status in enumerate(("stage1_approved", "stage2_approved", "exported"), 1):
            connection.execute("""INSERT INTO cases(case_id,batch_id,source_line,case_ref,applicant_name,id_number,dob,issue_date,image_ref,status)
                VALUES(?,?,?,?,?,?,?,?,?,?)""", (f"C{number}", "B", number+1, f"R{number}", "Test", "TEST-ID-1", "1990-01-01", "2020-01-01", "image.jpg", status))
        connection.execute("""INSERT INTO exports(export_id,batch_id,file_name,content,sha256,idempotency_key,case_count)
            VALUES('E','B','EXPORT-old.csv',?,?, 'EXPORT-old.csv',1)""", (CONTENT, hashlib.sha256(CONTENT).hexdigest()))
        connection.execute("INSERT INTO export_cases VALUES ('E','C3')")


def migrate(source, target):
    script = ROOT / "q3_deploy/scripts/migrate_db.py"
    assert script.exists(), "Safe snapshot migration implementation missing"
    spec = importlib.util.spec_from_file_location("migration_under_test", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.migrate_snapshot(source, target)


def test_final_offline_capture_preserves_writes_since_an_earlier_online_backup(tmp_path):
    script = ROOT / "q3_deploy/scripts/migrate_db.py"
    spec = importlib.util.spec_from_file_location("cutover_under_test", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source, earlier, final, upgraded = (tmp_path / name for name in ("live.db", "earlier.db", "final.db", "v2.db"))
    legacy(source)
    with closing(sqlite3.connect(source)) as live, closing(sqlite3.connect(earlier)) as saved:
        live.backup(saved)
    with closing(sqlite3.connect(source)) as live, live:
        live.execute("INSERT INTO metadata VALUES('last_committed_receipt','must-survive')")
    capture = getattr(module, "capture_legacy_snapshot", None)
    assert callable(capture), "Upgrade must capture a final offline v1 snapshot after writers are stopped"
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    assert capture(source, final)["schema_version"] == 1
    with closing(sqlite3.connect(final)) as saved:
        assert saved.execute("SELECT value FROM metadata WHERE key='last_committed_receipt'").fetchone()[0] == "must-survive"
    migrate(final, upgraded)
    assert rows(source,"exports") == rows(upgraded,"exports")
    assert rows(source,"metadata") + [("schema_version","2")] == rows(upgraded,"metadata")
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    with pytest.raises(FileExistsError):
        capture(source, final)


def restore(source, target):
    spec = importlib.util.spec_from_file_location("restore_for_migration_test", ROOT / "q3_deploy/scripts/restore_db.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.restore_snapshot(source, target)


def rows(path, table):
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()


def test_legacy_database_is_not_silently_upgraded_on_startup(tmp_path):
    source = tmp_path / "v1.db"
    legacy(source)
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="migrat"):
        init_db(str(source))
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before


def test_migration_preserves_original_records_and_export_identity_without_inventing_history(tmp_path):
    source, target = tmp_path / "v1.db", tmp_path / "v2.db"
    legacy(source)
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    result = migrate(source, target)
    assert result["schema_version"] == 2
    assert result["cases"] == 3
    for table in ("batches", "cases", "exports", "export_cases", "ocr_jobs", "integration_attempts"):
        assert rows(target, table) == rows(source, table)
    assert rows(target, "review_events") == []
    with closing(sqlite3.connect(target)) as connection:
        assert connection.execute("SELECT case_id FROM review_history_gaps ORDER BY case_id").fetchall() == [("C1",), ("C2",), ("C3",)]
        assert connection.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone() == ("2",)
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    init_db(str(target))


@pytest.mark.parametrize("kind", ["empty", "unrelated", "corrupt", "broken_reference", "unknown_version"])
def test_invalid_migration_does_not_modify_source_or_create_target(tmp_path, kind):
    source, target = tmp_path / "source.db", tmp_path / "output.db"
    if kind == "empty":
        source.touch()
    elif kind == "corrupt":
        source.write_bytes(b"not sqlite")
    elif kind == "unrelated":
        with closing(sqlite3.connect(source)) as connection:
            connection.execute("CREATE TABLE unrelated(value TEXT)")
    else:
        legacy(source)
        with closing(sqlite3.connect(source)) as connection, connection:
            if kind == "broken_reference":
                connection.execute("UPDATE cases SET batch_id='absent'")
            else:
                connection.execute("INSERT INTO metadata VALUES ('schema_version','99')")
    before = source.read_bytes()
    with pytest.raises(ValueError):
        migrate(source, target)
    assert source.read_bytes() == before
    assert not target.exists()


def test_migration_never_overwrites_existing_target_or_source(tmp_path):
    source, target = tmp_path / "v1.db", tmp_path / "existing.db"
    legacy(source)
    target.write_bytes(b"keep existing target")
    with pytest.raises((ValueError, FileExistsError)):
        migrate(source, target)
    assert target.read_bytes() == b"keep existing target"
    before = source.read_bytes()
    with pytest.raises(ValueError):
        migrate(source, source)
    assert source.read_bytes() == before


def test_legacy_snapshot_requires_migration_before_current_restore(tmp_path):
    source, converted, live = tmp_path / "v1.db", tmp_path / "v2.db", tmp_path / "live.db"
    legacy(source)
    init_db(str(live))
    with pytest.raises(ValueError, match="migrat|schema"):
        restore(source, live)
    migrate(source, converted)
    assert restore(converted, live)["restored_cases"] == 3
    assert rows(live, "exports")[0][3] == CONTENT


def test_publication_race_cannot_overwrite_an_existing_file(tmp_path, monkeypatch):
    import os
    source, target = tmp_path / "v1.db", tmp_path / "target.db"
    legacy(source)
    original = os.link

    def race(source_path, target_path, *args, **kwargs):
        Path(target_path).write_bytes(b"another writer owns this")
        return original(source_path, target_path, *args, **kwargs)

    monkeypatch.setattr(os, "link", race)
    with pytest.raises(FileExistsError):
        migrate(source, target)
    assert target.read_bytes() == b"another writer owns this"
    assert not list(tmp_path.glob(".migration-*"))
