"""Immutable export snapshots and delivery state, persisted before network calls."""
import csv
import hashlib
import io
import json
from uuid import uuid4

from .db import RecordNotFound, transaction
from .integrations import validate_ocr


CSV_FIELDS = ("case_id", "case_ref", "full_name", "id_number", "dob", "issue_date", "image_ref", "confidence")


class ExportConflict(Exception):
    pass


def export_view(row):
    return {key: json.loads(row[key]) if key == "receipt" and row[key] else row[key]
            for key in ("export_id", "batch_id", "file_name", "sha256", "idempotency_key", "case_count",
                        "delivery_status", "receipt", "failure_reason", "attempts")}


def find_export(connection, export_id):
    row = connection.execute("SELECT * FROM exports WHERE export_id=?", (export_id,)).fetchone()
    if row is None:
        raise RecordNotFound("Export not found")
    return row


def create_export(batch_id: str, *, db_path: str):
    with transaction(db_path, write=True) as connection:
        if connection.execute("SELECT 1 FROM batches WHERE batch_id=?", (batch_id,)).fetchone() is None:
            raise RecordNotFound("Batch not found")
        selected = connection.execute(
            "SELECT * FROM cases WHERE batch_id=? AND status='stage2_approved' ORDER BY source_line", (batch_id,)
        ).fetchall()
        if not selected:
            return None
        text = io.StringIO(newline="")
        writer = csv.DictWriter(text, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for row in selected:
            try:
                fields = validate_ocr(json.loads(row["ocr_fields"]))
            except (ValueError, TypeError) as error:
                raise ExportConflict(f"Approved case {row['case_id']} has incomplete OCR fields") from error
            writer.writerow({"case_id": row["case_id"], "case_ref": row["case_ref"], "image_ref": row["image_ref"], **fields})
        content = text.getvalue().encode("utf-8")
        export_id = uuid4().hex
        filename = f"EXPORT-{export_id}.csv"
        connection.execute(
            """INSERT INTO exports(export_id,batch_id,file_name,content,sha256,idempotency_key,case_count)
               VALUES(?,?,?,?,?,?,?)""",
            (export_id, batch_id, filename, content, hashlib.sha256(content).hexdigest(), filename, len(selected)),
        )
        connection.executemany("INSERT INTO export_cases(export_id,case_id) VALUES(?,?)",
                               ((export_id, row["case_id"]) for row in selected))
        connection.executemany("UPDATE cases SET status='exported' WHERE case_id=? AND status='stage2_approved'",
                               ((row["case_id"],) for row in selected))
        return export_view(find_export(connection, export_id))


def list_exports(batch_id: str, *, db_path: str):
    with transaction(db_path) as connection:
        if connection.execute("SELECT 1 FROM batches WHERE batch_id=?", (batch_id,)).fetchone() is None:
            raise RecordNotFound("Batch not found")
        return [export_view(row) for row in connection.execute("SELECT * FROM exports WHERE batch_id=? ORDER BY rowid", (batch_id,))]


def download_export(export_id: str, *, db_path: str):
    with transaction(db_path) as connection:
        row = find_export(connection, export_id)
        return row["file_name"], row["content"]


def retry_export(export_id: str, *, db_path: str):
    with transaction(db_path, write=True) as connection:
        row = find_export(connection, export_id)
        if row["delivery_status"] != "failed":
            raise ExportConflict("Only a failed delivery can be explicitly retried")
        connection.execute("UPDATE exports SET delivery_status='pending', failure_reason=NULL WHERE export_id=?", (export_id,))
        return export_view(find_export(connection, export_id))
