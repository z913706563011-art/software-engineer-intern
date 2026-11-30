"""Exercise the core API through HTTP against an isolated SQLite database."""

import asyncio
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import httpx
import pytest

from app.main import create_app
from staff_helpers import headers


HEADER = "case_ref,applicant_name,id_number,dob,issue_date,image_ref"
ROW = "REF-1,Test Applicant,TEST-ID-001,1990-02-03,2020-02-29,scan.jpg"
SAMPLE = Path(__file__).resolve().parents[2] / "data" / "account_applications.csv"


@pytest.fixture
async def client(tmp_path):
    api = create_app(str(tmp_path / "api.db"))
    async with api.router.lifespan_context(api):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api), base_url="http://test", headers=headers()
        ) as client:
            yield client


async def upload(client, data):
    return await client.post(
        "/api/batches", files={"file": ("applications.csv", data, "text/csv")}
    )


async def test_import_sample_reports_each_rejected_row(client):
    response = await upload(client, SAMPLE.read_bytes())

    assert response.status_code == 201
    batch = response.json()
    assert (batch["input_rows"], batch["accepted"], batch["rejected"]) == (50, 43, 7)
    assert [(error["line"], error["field"]) for error in batch["errors"]] == [
        (6, "dob"),
        (13, "applicant_name"),
        (18, "case_ref"),
        (19, "dob"),
        (28, "dob"),
        (41, "applicant_name"),
        (48, "case_ref"),
    ]
    assert batch["errors"][0]["case_ref"] == "APPL-2026-0005"
    assert "YYYY-MM-DD" in batch["errors"][0]["reason"]
    assert "required" in batch["errors"][1]["reason"].lower()
    assert "duplicate" in batch["errors"][2]["reason"].lower()


async def test_import_counts_rows_with_multiple_errors_once(client):
    response = await upload(
        client,
        (
            f"{HEADER}\r\n"
            "REF-1,,TEST-ID-001,1990-2-03,2021-02-29,scan.jpg\r\n"
            f"{ROW}\r\n"
            "REF-2,Second Applicant,TEST-ID-001,1990-02-03,2020-02-29,scan.jpg\r\n"
        ).encode(),
    )

    assert response.status_code == 201
    batch = response.json()
    assert (batch["input_rows"], batch["accepted"], batch["rejected"]) == (3, 1, 2)
    assert {(error["line"], error["field"]) for error in batch["errors"]} == {
        (2, "applicant_name"),
        (2, "dob"),
        (2, "issue_date"),
        (3, "case_ref"),
    }


async def test_import_requires_an_exact_date_even_with_padding(client):
    padded = ROW.replace("1990-02-03", " 1990-02-03 ")
    response = await upload(client, f"{HEADER}\n{padded}\n".encode())

    assert response.status_code == 201
    batch = response.json()
    assert (batch["accepted"], batch["rejected"]) == (0, 1)
    assert batch["errors"][0]["field"] == "dob"


async def test_import_preserves_image_reference_exactly(client, tmp_path):
    data = (
        f"{HEADER}\nREF-1,Test Applicant,TEST-ID-001,1990-02-03,2020-02-29, image.jpg \n"
    ).encode()
    imported = await upload(client, data)
    assert imported.status_code == 201
    batch_id = imported.json()["batch_id"]

    response = await client.get(f"/api/batches/{batch_id}/cases")
    assert response.status_code == 200
    assert response.json()["items"][0]["image_ref"] == " image.jpg "

    with closing(sqlite3.connect(tmp_path / "api.db")) as connection:
        row = connection.execute(
            "SELECT image_ref FROM cases WHERE batch_id = ?", (batch_id,)
        ).fetchone()
    assert row == (" image.jpg ",)


async def test_import_accepts_bom_and_tracks_physical_line_numbers(client):
    response = await upload(
        client,
        (
            f"{HEADER}\r\n"
            'REF-1,"Name on\r\ntwo lines",TEST-ID-001,1990-02-03,2020-02-29,scan.jpg\r\n'
            "REF-2,,TEST-ID-002,1990-02-03,2020-02-29,second.jpg\r\n"
        ).encode("utf-8-sig"),
    )

    assert response.status_code == 201
    batch = response.json()
    assert (batch["input_rows"], batch["accepted"], batch["rejected"]) == (2, 1, 1)
    assert batch["errors"][0]["line"] == 4


@pytest.mark.parametrize(
    ("data", "detail"),
    [
        (b"", "empty"),
        (HEADER.encode(), "data rows"),
        (b"\xff", "utf-8"),
        (b"case_ref,applicant_name\nREF-1,Test Applicant\n", "header"),
        (f"{HEADER},case_ref\n{ROW},REF-1\n".encode(), "header"),
        (f'{HEADER}\nREF-1,"unterminated'.encode(), "malformed"),
    ],
)
async def test_invalid_files_are_rejected_with_clear_detail(client, data, detail):
    response = await upload(client, data)

    assert response.status_code == 422
    assert detail in response.json()["detail"].lower()


async def test_batch_details_report_import_results_and_status_counts(client):
    imported = await upload(client, SAMPLE.read_bytes())
    assert imported.status_code == 201
    batch = imported.json()

    response = await client.get(f"/api/batches/{batch['batch_id']}")

    assert response.status_code == 200
    details = response.json()
    assert {key: details[key] for key in batch} == batch
    assert details["total_cases"] == 43
    assert details["status_counts"] == {
        "pending": 43,
        "ocr_done": 0,
        "ocr_failed": 0,
        "stage1_approved": 0,
        "stage1_rejected": 0,
        "stage2_approved": 0,
        "stage2_rejected": 0,
        "exported": 0,
    }


async def test_batch_cases_paginate_in_source_order(client):
    imported = await upload(client, SAMPLE.read_bytes())
    assert imported.status_code == 201
    batch_id = imported.json()["batch_id"]
    path = f"/api/batches/{batch_id}/cases"

    response = await client.get(path, params={"status": "pending", "page": 2, "page_size": 2})

    assert response.status_code == 200
    page = response.json()
    assert (page["page"], page["page_size"], page["total"]) == (2, 2, 43)
    assert [case["case_ref"] for case in page["items"]] == ["APPL-2026-0003", "APPL-2026-0004"]
    first_case = page["items"][0]
    assert first_case == {
        "case_id": first_case["case_id"],
        "batch_id": batch_id,
        "case_ref": "APPL-2026-0003",
        "applicant_name": "Test Applicant 003",
        "id_number": "TEST-ID-000003",
        "dob": "1963-04-04",
        "issue_date": "2023-04-04",
        "image_ref": "id_scan_0003.jpg",
        "status": "pending",
        "ocr_fields": None,
        "ocr_failure_reason": None,
    }
    assert first_case["case_id"] != page["items"][1]["case_id"]
    filtered = await client.get(path, params={"status": "ocr_failed"})
    assert filtered.json()["total"] == 0
    assert filtered.json()["items"] == []
    beyond_end = await client.get(path, params={"page": 100})
    assert beyond_end.json()["total"] == 43
    assert beyond_end.json()["items"] == []


@pytest.mark.parametrize(
    "params",
    [{"status": "other"}, {"page": 0}, {"page_size": 0}, {"page_size": 101}, {"page": "one"}],
)
async def test_batch_cases_reject_invalid_filters_and_pagination(client, params):
    response = await client.get("/api/batches/unknown/cases", params=params)

    assert response.status_code == 422


@pytest.mark.parametrize("suffix", ["", "/cases"])
async def test_missing_batch_returns_not_found(client, suffix):
    response = await client.get(f"/api/batches/unknown{suffix}")

    assert response.status_code == 404
    assert "batch" in response.json()["detail"].lower()


OCR_FIELDS = {
    "id_number": "TEST-ID-OCR",
    "full_name": "OCR Name",
    "dob": "1991-07-08",
    "issue_date": "2022-09-10",
    "confidence": 0.95,
}


@pytest.fixture
async def imported_case(client):
    imported = await upload(client, f"{HEADER}\n{ROW}\n".encode())
    assert imported.status_code == 201
    batch_id = imported.json()["batch_id"]
    page = await client.get(f"/api/batches/{batch_id}/cases")
    return page.json()["items"][0]


def set_case_status(db_path, case_id, status, *, ocr_fields=None, failure_reason=None):
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute(
            """
            UPDATE cases SET status = ?, ocr_fields = ?, ocr_failure_reason = ?
            WHERE case_id = ?
            """,
            (status, json.dumps(ocr_fields) if ocr_fields else None, failure_reason, case_id),
        )


async def review(client, case_id, stage, decision):
    body = {"stage": stage, "decision": decision}
    if decision == "reject":
        body["reason"] = "test rejection"
    return await client.post(
        f"/api/cases/{case_id}/review", json=body,
        headers=headers("supervisor" if stage == 2 else "officer")
    )


async def test_case_advances_through_both_review_approvals(client, tmp_path, imported_case):
    case_id = imported_case["case_id"]
    batch_id = imported_case["batch_id"]
    set_case_status(tmp_path / "api.db", case_id, "ocr_done", ocr_fields=OCR_FIELDS)

    stage1 = await review(client, case_id, 1, "approve")
    assert stage1.status_code == 200
    assert stage1.json()["status"] == "stage1_approved"

    stage2 = await review(client, case_id, 2, "approve")
    assert stage2.status_code == 200
    assert stage2.json() == {
        **imported_case, "status": "stage2_approved", "ocr_fields": OCR_FIELDS
    }
    batch = await client.get(f"/api/batches/{batch_id}")
    assert batch.json()["status_counts"]["stage2_approved"] == 1
    cases = await client.get(f"/api/batches/{batch_id}/cases?status=stage2_approved")
    assert cases.json()["items"] == [stage2.json()]


@pytest.mark.parametrize(
    ("stage", "initial_status", "terminal_status"),
    [(1, "ocr_done", "stage1_rejected"), (2, "stage1_approved", "stage2_rejected")],
)
async def test_review_rejections_are_terminal(
    client, tmp_path, imported_case, stage, initial_status, terminal_status
):
    case_id = imported_case["case_id"]
    if stage == 2:
        set_case_status(tmp_path / "api.db", case_id, "ocr_done")
        assert (await review(client, case_id, 1, "approve")).status_code == 200
    else:
        set_case_status(tmp_path / "api.db", case_id, initial_status)

    response = await review(client, case_id, stage, "reject")
    assert response.status_code == 200
    assert response.json()["status"] == terminal_status

    retry = await review(client, case_id, 2, "approve")
    assert retry.status_code == 409
    assert terminal_status in retry.json()["detail"]


@pytest.mark.parametrize(
    ("initial_status", "stage", "decision", "required_status"),
    [
        ("pending", 1, "approve", "ocr_done"),
        ("ocr_failed", 1, "approve", "ocr_done"),
        ("ocr_done", 2, "approve", "stage1_approved"),
        ("stage1_approved", 1, "approve", "ocr_done"),
        ("stage1_approved", 1, "reject", "ocr_done"),
        ("stage2_approved", 2, "approve", "stage1_approved"),
        ("exported", 2, "reject", "stage1_approved"),
    ],
)
async def test_review_conflict_preserves_status(
    client, tmp_path, imported_case, initial_status, stage, decision, required_status
):
    case_id = imported_case["case_id"]
    set_case_status(tmp_path / "api.db", case_id, initial_status)

    response = await review(client, case_id, stage, decision)

    assert response.status_code == 409
    assert initial_status in response.json()["detail"]
    assert required_status in response.json()["detail"]
    batch_id = imported_case["batch_id"]
    cases = await client.get(f"/api/batches/{batch_id}/cases")
    assert cases.json()["items"][0]["status"] == initial_status


async def test_concurrent_reviews_apply_only_once(client, tmp_path, imported_case):
    case_id = imported_case["case_id"]
    set_case_status(tmp_path / "api.db", case_id, "ocr_done")

    responses = await asyncio.gather(
        review(client, case_id, 1, "approve"),
        review(client, case_id, 1, "approve"),
    )

    assert sorted(response.status_code for response in responses) == [200, 409]
    assert next(response for response in responses if response.status_code == 200).json()[
        "status"
    ] == "stage1_approved"


@pytest.mark.parametrize(
    "body",
    [
        {"stage": 3, "decision": "approve"},
        {"stage": True, "decision": "approve"},
        {"stage": "1", "decision": "approve"},
        {"stage": 1, "decision": "accept"},
        {"stage": 1},
    ],
)
async def test_review_rejects_invalid_request_body(client, body):
    response = await client.post("/api/cases/unknown/review", json=body)

    assert response.status_code == 422


async def test_review_of_unknown_case_returns_not_found(client):
    response = await review(client, "unknown", 1, "approve")

    assert response.status_code == 404
    assert "case" in response.json()["detail"].lower()


async def test_readiness_checks_schema_when_required_table_is_missing(client, tmp_path):
    ready = await client.get("/api/ready")
    assert ready.status_code == 200

    # A worker may still hold a Windows file handle during startup. Inject
    # the missing schema through SQLite instead of racing OS file deletion.
    with closing(sqlite3.connect(tmp_path / "api.db")) as connection, connection:
        connection.execute("ALTER TABLE batches RENAME TO unavailable_batches")

    unavailable = await client.get("/api/ready")
    assert unavailable.status_code == 503
    assert "database" in unavailable.json()["detail"].lower()
    assert (await client.get("/api/health")).status_code == 200


async def test_database_write_lock_returns_service_unavailable(client, tmp_path):
    data = f"{HEADER}\n{ROW}\n".encode()
    with closing(sqlite3.connect(tmp_path / "api.db")) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        blocked = await upload(client, data)

    assert blocked.status_code == 503
    assert "retry" in blocked.json()["detail"].lower()
    assert (await upload(client, data)).status_code == 201


async def test_csv_preparation_does_not_hold_the_database_writer_lock(client, tmp_path, monkeypatch):
    import app.batches as batches

    original_parse = batches._parse_csv

    def parse_while_another_writer_can_enter(data):
        with closing(sqlite3.connect(tmp_path / "api.db", timeout=0.02)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            writer.rollback()
        return original_parse(data)

    monkeypatch.setattr(batches, "_parse_csv", parse_while_another_writer_can_enter)
    result = await upload(client, f"{HEADER}\n{ROW}\n".encode())
    assert result.status_code == 201
    assert result.json()["accepted"] == 1
