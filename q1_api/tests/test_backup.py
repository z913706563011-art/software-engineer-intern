"""An unusable source cannot publish a backup or evict a recovery point."""
import hashlib
import importlib
from pathlib import Path
import sqlite3

import pytest

from app.batches import import_batch
from app.db import init_db


def backup_module(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "q3_deploy"))
    return importlib.import_module("scripts.backup_db")


@pytest.mark.parametrize("kind", ["missing", "empty", "unrelated", "corrupt", "incompatible"])
def test_rejected_source_preserves_all_seven_good_backups(tmp_path, monkeypatch, kind):
    source, directory = tmp_path / "source.db", tmp_path / "backups"
    directory.mkdir()
    for number in range(1, 8):
        init_db(str(directory / f"app-2001010{number}T000000000000Z-{'0' * 32}.sqlite3"))
    before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in directory.iterdir()}
    if kind == "empty":
        source.touch()
    elif kind == "corrupt":
        source.write_bytes(b"not a database")
    elif kind == "unrelated":
        with sqlite3.connect(source) as connection:
            connection.execute("CREATE TABLE unrelated(value TEXT)")
    elif kind == "incompatible":
        init_db(str(source))
        with sqlite3.connect(source) as connection:
            connection.execute("ALTER TABLE cases ADD COLUMN required_value TEXT NOT NULL")
    with pytest.raises((ValueError, sqlite3.Error)):
        backup_module(monkeypatch).create_backup(source, directory)
    after = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in directory.iterdir()}
    assert before == after


def test_valid_backup_retains_application_data(tmp_path, monkeypatch):
    source, directory = tmp_path / "source.db", tmp_path / "backups"
    directory.mkdir()
    init_db(str(source))
    import_batch(b"case_ref,applicant_name,id_number,dob,issue_date,image_ref\nBACKUP,Test,ID1,1990-01-01,2020-01-01,image.jpg\n", db_path=str(source))
    result = backup_module(monkeypatch).create_backup(source, directory)
    assert result["retained"] == [result["backup"]]
    with sqlite3.connect(directory / result["backup"]) as saved:
        assert saved.execute("SELECT case_ref FROM cases").fetchall() == [("BACKUP",)]
