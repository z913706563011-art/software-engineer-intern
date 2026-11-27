import csv
import io
import json
import re
import sqlite3
from datetime import date
from uuid import uuid4

from .db import RecordNotFound, transaction
from .models import (
    CASE_STATUSES,
    BatchView,
    CasePage,
    CaseStatus,
    CaseView,
    ImportResult,
    OriginalData,
    RowError,
)


CSV_FIELDS = ("case_ref", "applicant_name", "id_number", "dob", "issue_date", "image_ref")
DATE_FIELDS = {"dob", "issue_date"}
DATE_FORMAT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class InvalidCsv(ValueError):
    """The attachment could not be interpreted as the batch CSV format."""


def _valid_date(value: str) -> bool:
    if DATE_FORMAT.fullmatch(value) is None:
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _row_errors(
    values: dict[str, str], line: int, seen_refs: set[str], column_count: int
) -> list[RowError]:
    case_ref = values.get("case_ref", "").strip()
    problems = {}
    if case_ref:
        if case_ref in seen_refs:
            problems["case_ref"] = "Duplicate case_ref in this batch"
        seen_refs.add(case_ref)
    if column_count != len(CSV_FIELDS):
        problems["row"] = f"Expected {len(CSV_FIELDS)} columns, found {column_count}"
    else:
        for field in CSV_FIELDS:
            value = values[field]
            if not value.strip():
                problems[field] = "A value is required"
            elif field in DATE_FIELDS and not _valid_date(value):
                problems[field] = "Use a valid date in YYYY-MM-DD format"
    return [
        RowError(line=line, case_ref=case_ref, field=field, reason=reason)
        for field, reason in problems.items()
    ]


def _parse_csv(csv_bytes: bytes) -> tuple[int, list[tuple[int, OriginalData]], list[RowError]]:
    try:
        content = csv_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InvalidCsv("CSV must use UTF-8 encoding") from exc
    if not content.strip():
        raise InvalidCsv("CSV file is empty")

    reader = csv.reader(io.StringIO(content, newline=""), strict=True)
    input_rows = 0
    cases = []
    errors = []
    seen_refs: set[str] = set()
    try:
        header = next(reader)
        if len(header) != len(CSV_FIELDS) or set(header) != set(CSV_FIELDS):
            expected = ", ".join(CSV_FIELDS)
            raise InvalidCsv(f"CSV header must contain these columns exactly once: {expected}")

        while True:
            line = reader.line_num + 1
            row = next(reader, None)
            if row is None:
                break
            if not row:
                continue
            input_rows += 1
            values = dict(zip(header, row))
            problems = _row_errors(values, line, seen_refs, len(row))
            if problems:
                errors.extend(problems)
            else:
                normalized = {
                    field: value if field == "image_ref" else value.strip()
                    for field, value in values.items()
                }
                cases.append((line, OriginalData(**normalized)))
    except csv.Error as exc:
        raise InvalidCsv(f"Malformed CSV near line {reader.line_num}") from exc

    if input_rows == 0:
        raise InvalidCsv("CSV contains no data rows")
    return input_rows, cases, errors


def _save_import(parsed, connection: sqlite3.Connection) -> ImportResult:
    input_rows, cases, errors = parsed
    result = ImportResult(
        batch_id=uuid4().hex,
        input_rows=input_rows,
        accepted=len(cases),
        rejected=input_rows - len(cases),
        errors=errors,
    )
    connection.execute(
        """
        INSERT INTO batches (batch_id, input_rows, accepted, rejected, errors)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            result.batch_id,
            input_rows,
            result.accepted,
            result.rejected,
            json.dumps([error.model_dump() for error in errors]),
        ),
    )
    connection.executemany(
        """
        INSERT INTO cases (
            case_id, batch_id, source_line, case_ref, applicant_name,
            id_number, dob, issue_date, image_ref
        ) VALUES (
            :case_id, :batch_id, :source_line, :case_ref, :applicant_name,
            :id_number, :dob, :issue_date, :image_ref
        )
        """,
        (
            {
                "case_id": uuid4().hex,
                "batch_id": result.batch_id,
                "source_line": line,
                **data.model_dump(mode="json"),
            }
            for line, data in cases
        ),
    )
    return result


def save_import(csv_bytes: bytes, connection: sqlite3.Connection) -> ImportResult:
    """Share the seed caller's transaction with its durable initialization marker."""
    return _save_import(_parse_csv(csv_bytes), connection)


def import_batch(csv_bytes: bytes, *, db_path: str) -> ImportResult:
    parsed = _parse_csv(csv_bytes)
    with transaction(db_path, write=True) as connection:
        return _save_import(parsed, connection)


def _find_batch(connection: sqlite3.Connection, batch_id: str) -> sqlite3.Row:
    batch = connection.execute(
        "SELECT * FROM batches WHERE batch_id = ?", (batch_id,)
    ).fetchone()
    if batch is None:
        raise RecordNotFound("Batch not found")
    return batch


def get_batch(batch_id: str, *, db_path: str) -> BatchView:
    with transaction(db_path) as connection:
        batch = dict(_find_batch(connection, batch_id))
        counts = connection.execute(
            "SELECT status, COUNT(*) FROM cases WHERE batch_id = ? GROUP BY status",
            (batch_id,),
        )
        status_counts = dict.fromkeys(CASE_STATUSES, 0)
        status_counts.update(counts)
    batch["errors"] = json.loads(batch["errors"])
    return BatchView(**batch, status_counts=status_counts, total_cases=sum(status_counts.values()))


def case_view(row: sqlite3.Row) -> CaseView:
    case = dict(row)
    if case["ocr_fields"] is not None:
        case["ocr_fields"] = json.loads(case["ocr_fields"])
    return CaseView(**case)


def list_cases(
    batch_id: str, *, status: CaseStatus | None, page: int, page_size: int, db_path: str
) -> CasePage:
    where = "batch_id = ?"
    args = (batch_id,)
    if status:
        where += " AND status = ?"
        args += (status,)
    offset = (page - 1) * page_size
    with transaction(db_path) as connection:
        _find_batch(connection, batch_id)
        total = connection.execute(
            f"SELECT COUNT(*) FROM cases WHERE {where}", args
        ).fetchone()[0]
        items = []
        if offset < total:
            rows = connection.execute(
                f"SELECT * FROM cases WHERE {where} ORDER BY source_line LIMIT ? OFFSET ?",
                (*args, page_size, offset),
            )
            items = [case_view(row) for row in rows]
    return CasePage(page=page, page_size=page_size, total=total, items=items)
