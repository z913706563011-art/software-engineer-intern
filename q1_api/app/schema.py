"""Versioned application schema and validated, non-destructive initialization."""
from contextlib import closing
from functools import lru_cache
import re
import sqlite3

SCHEMA_V1 = (
    """
    CREATE TABLE IF NOT EXISTS batches (
        batch_id TEXT PRIMARY KEY,
        input_rows INTEGER NOT NULL,
        accepted INTEGER NOT NULL,
        rejected INTEGER NOT NULL,
        errors TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cases (
        case_id TEXT PRIMARY KEY,
        batch_id TEXT NOT NULL REFERENCES batches (batch_id),
        source_line INTEGER NOT NULL,
        case_ref TEXT NOT NULL,
        applicant_name TEXT NOT NULL,
        id_number TEXT NOT NULL,
        dob TEXT NOT NULL,
        issue_date TEXT NOT NULL,
        image_ref TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        ocr_fields TEXT,
        ocr_failure_reason TEXT,
        UNIQUE (batch_id, case_ref),
        UNIQUE (batch_id, source_line)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS cases_batch_status_line
        ON cases (batch_id, status, source_line)
    """,
    """CREATE TABLE IF NOT EXISTS ocr_jobs (
        case_id TEXT PRIMARY KEY REFERENCES cases(case_id),
        state TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
        last_error TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS exports (
        export_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES batches(batch_id),
        file_name TEXT NOT NULL, content BLOB NOT NULL, sha256 TEXT NOT NULL,
        idempotency_key TEXT NOT NULL UNIQUE, case_count INTEGER NOT NULL,
        delivery_status TEXT NOT NULL DEFAULT 'pending', receipt TEXT,
        failure_reason TEXT, attempts INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS export_cases (
        export_id TEXT NOT NULL REFERENCES exports(export_id),
        case_id TEXT NOT NULL UNIQUE REFERENCES cases(case_id),
        PRIMARY KEY(export_id,case_id)
    )""",
    """CREATE TABLE IF NOT EXISTS integration_attempts (
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL, entity_id TEXT NOT NULL,
        attempt INTEGER NOT NULL, outcome TEXT NOT NULL, detail TEXT,
        elapsed_ms REAL NOT NULL, recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)""",
)

AUDIT_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS review_events (
        event_id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(case_id),
        actor_id TEXT NOT NULL, stage INTEGER NOT NULL CHECK(stage IN (1,2)),
        decision TEXT NOT NULL CHECK(decision IN ('approve','reject')),
        from_status TEXT NOT NULL, to_status TEXT NOT NULL, reason TEXT,
        occurred_at TEXT NOT NULL, request_id TEXT NOT NULL,
        UNIQUE(case_id,stage),
        CHECK(decision != 'reject' OR (reason IS NOT NULL AND length(trim(reason)) > 0))
    )""",
    """CREATE TABLE IF NOT EXISTS review_history_gaps (
        case_id TEXT PRIMARY KEY REFERENCES cases(case_id), migrated_at TEXT NOT NULL
    )""",
    """CREATE TRIGGER IF NOT EXISTS review_events_no_replace BEFORE INSERT ON review_events
        WHEN EXISTS(SELECT 1 FROM review_events WHERE event_id=NEW.event_id
            OR (case_id=NEW.case_id AND stage=NEW.stage))
        BEGIN SELECT RAISE(ABORT, 'review events are append-only'); END""",
    """CREATE TRIGGER IF NOT EXISTS review_events_no_update BEFORE UPDATE ON review_events
        BEGIN SELECT RAISE(ABORT, 'review events are append-only'); END""",
    """CREATE TRIGGER IF NOT EXISTS review_events_no_delete BEFORE DELETE ON review_events
        BEGIN SELECT RAISE(ABORT, 'review events are append-only'); END""",
)
SCHEMA = SCHEMA_V1 + AUDIT_SCHEMA
CURRENT_VERSION = 2


def schema_signature(connection):
    rows = connection.execute("""SELECT type,name,tbl_name,sql FROM sqlite_master
        WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name""").fetchall()
    pattern = r"""'(?:[^']|'')*'|"(?:[^"]|"")*"|`(?:[^`]|``)*`|\[[^\]]*\]|\w+|[^\s]"""

    def normalize(token):
        if token.startswith("'"):
            return token
        if token[0] in ('"', '`'):
            token = token[1:-1].replace(token[0] * 2, token[0])
        elif token.startswith("["):
            token = token[1:-1]
        return token.casefold()

    return tuple((kind,name,table,tuple(map(normalize,re.findall(pattern,sql or ""))))
                 for kind,name,table,sql in rows)


@lru_cache(maxsize=2)
def canonical_signature(version):
    with closing(sqlite3.connect(":memory:")) as expected:
        for statement in SCHEMA if version == 2 else SCHEMA_V1:
            expected.execute(statement)
        return schema_signature(expected)


def schema_version(connection):
    signature = schema_signature(connection)
    declared = None
    if signature == canonical_signature(2):
        declared = connection.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
        if declared is not None and declared[0] == "2":
            return 2
    elif signature == canonical_signature(1):
        declared = connection.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
        if declared is None or declared[0] == "1":
            return 1
    raise ValueError("Snapshot has an incompatible application schema or version")


def validate_snapshot(saved, *, version=2):
    try:
        if [tuple(row) for row in saved.execute("PRAGMA quick_check")] != [("ok",)]:
            raise ValueError("Snapshot failed its integrity check")
        actual = schema_version(saved)
        if actual != version:
            raise ValueError(f"Snapshot schema version {actual} requires explicit migration to version {version}")
        if saved.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ValueError("Snapshot contains broken application references")
        return saved.execute("SELECT count(*) FROM cases").fetchone()[0]
    except sqlite3.Error as error:
        raise ValueError(f"Snapshot validation failed: {error}") from error


def initialize_database(connection):
    if connection.execute("SELECT 1 FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' LIMIT 1").fetchone() is None:
        for statement in SCHEMA:
            connection.execute(statement)
        connection.execute("INSERT INTO metadata(key,value) VALUES('schema_version','2')")
        return
    if schema_version(connection) != CURRENT_VERSION:
        raise ValueError("Database schema v1 requires explicit snapshot migration before startup")
    validate_snapshot(connection)
