"""Single-process background executor with a durable SQLite work/outbox ledger."""
import asyncio
import json
import logging
from pathlib import Path
import sqlite3

from .batches import save_import
from .db import DatabaseBusy, DatabaseOperations, RecordNotFound, is_database_busy, transaction
from .integrations import request_result, validate_ocr, validate_receipt


logger = logging.getLogger("uvicorn.error")


def seed_sample(db_path, settings):
    if not settings.seed_sample:
        return
    with transaction(db_path, write=True) as connection:
        if connection.execute("SELECT 1 FROM metadata WHERE key='sample_batch'").fetchone():
            return
        imported = save_import(Path(settings.sample_path).read_bytes(), connection)
        connection.execute("INSERT INTO metadata(key,value) VALUES('sample_batch',?)", (imported.batch_id,))


def enqueue_batch(batch_id, *, db_path):
    with transaction(db_path, write=True) as connection:
        if connection.execute("SELECT 1 FROM batches WHERE batch_id=?", (batch_id,)).fetchone() is None:
            raise RecordNotFound("Batch not found")
        inserted = connection.execute(
            """INSERT OR IGNORE INTO ocr_jobs(case_id)
               SELECT case_id FROM cases WHERE batch_id=? AND status='pending' ORDER BY source_line""", (batch_id,)
        ).rowcount
        pending = connection.execute("SELECT count(*) FROM cases WHERE batch_id=? AND status='pending'", (batch_id,)).fetchone()[0]
        return {"queued": inserted, "already_scheduled": pending - inserted}


class Worker:
    def __init__(self, db_path, settings, client, *, database=None):
        self.db_path, self.settings, self.client = db_path, settings, client
        self.database = database if database is not None else DatabaseOperations()
        self.wakeup = asyncio.Event()

    def recover(self):
        with transaction(self.db_path, write=True) as connection:
            connection.execute("UPDATE ocr_jobs SET state='queued' WHERE state='running'")
            connection.execute("""UPDATE ocr_jobs SET state='done' WHERE state IN ('queued','running')
                                  AND case_id IN (SELECT case_id FROM cases WHERE status!='pending')""")
            connection.execute("UPDATE exports SET delivery_status='pending' WHERE delivery_status='delivering'")

    def notify(self):
        self.wakeup.set()

    def claim(self, kind):
        with transaction(self.db_path, write=True) as connection:
            if kind == "ocr":
                row = connection.execute(
                    """SELECT c.* FROM ocr_jobs j JOIN cases c ON c.case_id=j.case_id
                       WHERE j.state='queued' AND c.status='pending' ORDER BY j.rowid LIMIT 1"""
                ).fetchone()
                if row:
                    connection.execute("UPDATE ocr_jobs SET state='running' WHERE case_id=? AND state='queued'", (row["case_id"],))
            else:
                row = connection.execute("SELECT * FROM exports WHERE delivery_status='pending' ORDER BY rowid LIMIT 1").fetchone()
                if row:
                    connection.execute("UPDATE exports SET delivery_status='delivering' WHERE export_id=? AND delivery_status='pending'", (row["export_id"],))
            return dict(row) if row else None

    def audit(self, kind, row, attempt, outcome, reason, elapsed):
        entity_id = row["case_id"] if kind == "ocr" else row["export_id"]
        with transaction(self.db_path, write=True) as connection:
            connection.execute("""INSERT INTO integration_attempts(kind,entity_id,attempt,outcome,detail,elapsed_ms)
                                  VALUES(?,?,?,?,?,?)""", (kind, entity_id, attempt, outcome, reason, elapsed))
            table, key = ("ocr_jobs", "case_id") if kind == "ocr" else ("exports", "export_id")
            connection.execute(f"UPDATE {table} SET attempts=attempts+1 WHERE {key}=?", (entity_id,))
        logger.info(json.dumps({"kind": kind, "batch_id": row["batch_id"],
                                "case_id" if kind == "ocr" else "export_id": entity_id,
                                "attempt": attempt, "outcome": outcome, "reason": reason,
                                "elapsed_ms": round(elapsed, 3)}))

    async def persist_result(self, operation):
        # Retain a received vendor outcome while SQLite is temporarily unavailable.
        # A stopped process/worker needs durable recovery and may replay an
        # unpersisted response; delivery still uses its original bytes/key.
        while True:
            try:
                return await self.database.run(operation)
            except (DatabaseBusy, sqlite3.OperationalError) as error:
                if not is_database_busy(error):
                    raise
                logger.warning("Vendor result retained; waiting to persist its local state")
                await asyncio.sleep(0.05)

    async def process_ocr(self, row):
        fields, reason = await request_result(
            self.client, self.settings.ocr_url, self.settings.ocr, validate_ocr,
            lambda *args: self.persist_result(lambda: self.audit("ocr", row, *args)),
            json={"case_id": row["case_id"], "image_ref": row["image_ref"]},
        )
        await self.persist_result(lambda: self.finish_ocr(row, fields, reason))

    def finish_ocr(self, row, fields, reason):
        with transaction(self.db_path, write=True) as connection:
            connection.execute("""UPDATE cases SET status=?,ocr_fields=?,ocr_failure_reason=?
                                  WHERE case_id=? AND status='pending'""",
                               ("ocr_done" if fields is not None else "ocr_failed",
                                json.dumps(fields) if fields is not None else None, reason, row["case_id"]))
            connection.execute("UPDATE ocr_jobs SET state=?,last_error=? WHERE case_id=?",
                               ("done" if fields is not None else "failed", reason, row["case_id"]))

    async def deliver(self, row):
        receipt, reason = await request_result(
            self.client, self.settings.onboarding_url, self.settings.onboarding,
            lambda value: validate_receipt(value, row),
            lambda *args: self.persist_result(lambda: self.audit("delivery", row, *args)),
            content=row["content"], headers={"Idempotency-Key": row["idempotency_key"], "X-File-Name": row["file_name"]},
        )
        await self.persist_result(lambda: self.finish_delivery(row, receipt, reason))

    def finish_delivery(self, row, receipt, reason):
        with transaction(self.db_path, write=True) as connection:
            connection.execute("UPDATE exports SET delivery_status=?,receipt=?,failure_reason=? WHERE export_id=?",
                               ("delivered" if receipt is not None else "failed",
                                json.dumps(receipt) if receipt is not None else None, reason, row["export_id"]))

    async def run(self):
        recovering = True
        next_kind = "ocr"
        while True:
            self.wakeup.clear()
            try:
                if recovering:
                    await self.database.run(self.recover)
                    recovering = False
                other_kind = "delivery" if next_kind == "ocr" else "ocr"
                for kind in (next_kind, other_kind):
                    row = await self.database.run(self.claim, kind)
                    if row:
                        if kind == "ocr":
                            await self.process_ocr(row)
                        else:
                            await self.deliver(row)
                        next_kind = "delivery" if kind == "ocr" else "ocr"
                        break
                else:
                    await self.wakeup.wait()
            except (DatabaseBusy, sqlite3.OperationalError) as error:
                if not is_database_busy(error):
                    raise
                logger.exception("Background database access failed; work remains durable for recovery")
                recovering = True
                await asyncio.sleep(0.2)
                continue
