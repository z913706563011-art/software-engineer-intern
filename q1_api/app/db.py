import asyncio
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TypeVar


DEFAULT_DB_PATH = Path(__file__).resolve().parents[2] / ".local" / "app.db"
BUSY_TIMEOUT_MS = 1000
T = TypeVar("T")

SCHEMA = (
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


class DatabaseBusy(Exception):
    """A database lock outlasted the connection's busy timeout."""


class RecordNotFound(Exception):
    """The requested batch or case does not exist."""


class DatabaseUnavailable(Exception):
    """The application has stopped accepting database operations."""


async def _drain_operation(task, on_cancel=None):
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(task)
            break
        except asyncio.CancelledError:
            if task.cancelled():
                raise
            cancelled = True
            if on_cancel is not None:
                on_cancel()
        except Exception:
            if cancelled:
                raise asyncio.CancelledError from None
            raise
    if cancelled:
        raise asyncio.CancelledError
    return result


class DatabaseOperations:
    """Own the application's off-loop DB calls through complete shutdown."""

    def __init__(self):
        self.pending: set[asyncio.Task] = set()
        self.cancelled_callers: set[asyncio.Task] = set()
        self.closing = False

    def is_cancelling(self, task):
        return task in self.cancelled_callers

    async def run(self, operation: Callable[..., T], *args, **kwargs) -> T:
        if self.closing:
            raise DatabaseUnavailable("Database operations are stopping")
        caller = asyncio.current_task()
        task = asyncio.create_task(asyncio.to_thread(operation, *args, **kwargs))
        self.pending.add(task)
        task.add_done_callback(self.pending.discard)

        def mark_cancelled():
            if caller is not None and caller not in self.cancelled_callers:
                self.cancelled_callers.add(caller)
                caller.add_done_callback(self.cancelled_callers.discard)

        return await _drain_operation(task, mark_cancelled)

    async def close(self):
        self.closing = True
        # A cancelled HTTP caller can still be draining its transaction. Its
        # underlying DB task belongs to this scope, not to the worker alone.
        if self.pending:
            await _drain_operation(asyncio.gather(*self.pending, return_exceptions=True))


async def run_db(operation: Callable[..., T], *args, **kwargs) -> T:
    """Run one standalone DB operation; app/worker calls use their shared scope."""
    return await DatabaseOperations().run(operation, *args, **kwargs)


def is_database_busy(error: Exception) -> bool:
    if isinstance(error, DatabaseBusy):
        return True
    code = getattr(error, "sqlite_errorcode", None)
    if code is not None:
        return code & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
    # Python3.10 and synthetic errors lack sqlite_errorcode. Match SQLite's
    # lock messages, not arbitrary names such as "no such table: locked_jobs".
    message = str(error).lower()
    return any(message == text or message.startswith(text + ":") for text in
               ("database is locked", "database table is locked", "database schema is locked"))


@contextmanager
def transaction(db_path: str, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    """Open and close one connection and commit or roll back one transaction."""
    try:
        with closing(sqlite3.connect(db_path)) as connection, connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection
    except sqlite3.OperationalError as exc:
        if is_database_busy(exc):
            raise DatabaseBusy from exc
        raise


def init_db(db_path: str) -> None:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with transaction(db_path, write=True) as connection:
        for statement in SCHEMA:
            connection.execute(statement)
