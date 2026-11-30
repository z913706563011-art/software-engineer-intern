import asyncio
import csv
import hashlib
import io
import json
import sqlite3
from collections import Counter
from contextlib import asynccontextmanager, closing

import httpx
import pytest

from app.main import create_app
from app.jobs import Worker
from staff_helpers import headers


HEADER = "case_ref,applicant_name,id_number,dob,issue_date,image_ref"
FIELDS = {"id_number": "TEST-ID-789", "full_name": "Parsed, Name", "dob": "1991-02-03",
          "issue_date": "2021-03-04", "confidence": 0.93}


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    monkeypatch.setenv("SEED_SAMPLE", "0")
    for name in ("OCR", "ONBOARDING"):
        monkeypatch.setenv(name + "_BACKOFF", "0")
        monkeypatch.setenv(name + "_MAX_ATTEMPTS", "3")


@asynccontextmanager
async def service(tmp_path, monkeypatch, vendor):
    async def send(transport, request):
        assert "authorization" not in request.headers, "Staff credentials must never reach vendors"
        return await vendor(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    api = create_app(str(tmp_path / "app.db"))
    async with api.router.lifespan_context(api):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api),
                                     base_url="http://api", headers=headers()) as client:
            yield client


async def batch(client, *images):
    rows = [f"R{i},Original Name,TEST-ID-001,1990-01-01,2020-01-01,{image}"
            for i, image in enumerate(images, 1)]
    response = await client.post("/api/batches", files={
        "file": ("sample.csv", "\n".join([HEADER, *rows]).encode(), "text/csv")})
    assert response.status_code == 201
    return "/api/batches/" + response.json()["batch_id"]


async def wait_until(read, condition):
    async def poll():
        while True:
            value = await read()
            if condition(value):
                return value
            await asyncio.sleep(0.01)
    return await asyncio.wait_for(poll(), 4)


async def items(client, url):
    response = await client.get(url)
    response.raise_for_status()
    return response.json()["items"]


async def completed(client, path):
    return await wait_until(lambda: items(client, path + "/cases"),
                            lambda cases: all(c["status"] != "pending" for c in cases))


async def test_process_retries_only_transient_errors_and_persists_vendor_results(tmp_path, monkeypatch):
    calls = Counter()

    async def vendor(request):
        body = json.loads(request.content)
        assert request.url.path == "/ocr/parse" and set(body) == {"case_id", "image_ref"}
        image = body["image_ref"]
        calls[image] += 1
        if image == "later" and calls[image] == 1:
            return httpx.Response(500, json={"error": "transient"})
        if image == "slow":
            raise httpx.ReadTimeout("read timed out")
        if image == "badscan":
            return httpx.Response(422, json={"error": "scan quality"})
        if image == "malformed":
            return httpx.Response(200, json={**FIELDS, "issue_date": "2023-02-30"})
        if image == "invalid":
            return httpx.Response(400, json={"error": "bad request"})
        return httpx.Response(200, json=FIELDS)

    async with service(tmp_path, monkeypatch, vendor) as client:
        path = await batch(client, "later", "slow", "badscan", "malformed", "invalid")
        assert (await client.post(path + "/process")).status_code == 202
        result = await completed(client, path)
        assert [c["status"] for c in result] == ["ocr_done"] + ["ocr_failed"] * 4
        assert result[0]["ocr_fields"] == FIELDS and result[0]["applicant_name"] == "Original Name"
        assert "3" in result[1]["ocr_failure_reason"] and "timeout" in result[1]["ocr_failure_reason"].lower()
        assert result[2]["ocr_failure_reason"] == "scan quality"
        assert all(c["ocr_failure_reason"] and c["ocr_fields"] is None for c in result[1:])
        assert calls == {"later": 2, "slow": 3, "badscan": 1, "malformed": 1, "invalid": 1}


async def test_interrupted_ocr_resumes_only_queued_work_and_preserves_review(tmp_path, monkeypatch):
    entered = asyncio.Event()
    calls = []

    async def vendor(request):
        image = json.loads(request.content)["image_ref"]
        calls.append(image)
        if image == "running" and calls.count(image) == 1:
            entered.set()
            await asyncio.Event().wait()
        return httpx.Response(200, json=FIELDS)

    async with service(tmp_path, monkeypatch, vendor) as client:
        path = await batch(client, "reviewed", "running", "queued")
        untouched = await batch(client, "unrequested")
        response = await client.post(path + "/process")
        assert response.status_code == 202 and response.json()["total_cases"] == 3
        await asyncio.wait_for(entered.wait(), 3)
        assert (await client.post(path + "/process")).status_code == 202
        cases = await items(client, path + "/cases")
        assert [c["status"] for c in cases] == ["ocr_done", "pending", "pending"]
        review = await client.post("/api/cases/" + cases[0]["case_id"] + "/review",
                                   json={"stage": 1, "decision": "approve"})
        assert review.status_code == 200
    async with service(tmp_path, monkeypatch, vendor) as client:
        result = await completed(client, path)
        assert [c["status"] for c in result] == ["stage1_approved", "ocr_done", "ocr_done"]
        assert [c["ocr_fields"] for c in result] == [FIELDS] * 3
        assert (await items(client, untouched + "/cases"))[0]["status"] == "pending"
    assert calls == ["reviewed", "running", "running", "queued"]


def receipt(request):
    return {"delivery_id": "DLV-0001", "idempotency_key": request.headers["Idempotency-Key"],
            "file_name": request.headers["X-File-Name"], "sha256": hashlib.sha256(request.content).hexdigest(),
            "ingested_at": 1700000000, "attempts": 1}


async def approve(client, case_id, stages=(1, 2)):
    for stage in stages:
        result = await client.post(f"/api/cases/{case_id}/review", json={"stage": stage, "decision": "approve"},
                                   headers=headers("supervisor" if stage == 2 else "officer"))
        assert result.status_code == 200


async def test_frozen_exports_survive_unknown_delivery_and_new_approvals(tmp_path, monkeypatch):
    first_ingested = asyncio.Event()
    submissions = []
    accepted = {}

    async def vendor(request):
        if request.url.path == "/ocr/parse":
            return httpx.Response(200, json=FIELDS)
        assert request.url.path == "/ingest"
        record = receipt(request)
        key = record["idempotency_key"]
        submissions.append((key, record["file_name"], request.content))
        if key in accepted:
            return httpx.Response(200, json={**accepted[key], "deduplicated": True, "attempts": 2})
        accepted[key] = record
        if len(accepted) == 1:
            first_ingested.set()
            await asyncio.Event().wait()
        return httpx.Response(200, json=record)

    async with service(tmp_path, monkeypatch, vendor) as client:
        path = await batch(client, "image1", "image2", "image3")
        assert (await client.post(path + "/process")).status_code == 202
        first, second, third = await completed(client, path)
        await approve(client, first["case_id"])
        await approve(client, second["case_id"], (1,))
        replies = await asyncio.gather(client.post(path + "/export"), client.post(path + "/export"))
        for reply in replies:
            reply.raise_for_status()
        created, empty = sorted((r.json() for r in replies), key=lambda r: -r["case_count"])
        assert created["created"] and created["case_count"] == 1
        assert empty["created"] is False and empty["export_id"] is None and empty["case_count"] == 0
        await asyncio.wait_for(first_ingested.wait(), 3)
        await approve(client, second["case_id"], (2,))
        newer = (await client.post(path + "/export")).json()
        assert newer["case_count"] == 1 and newer["export_id"] != created["export_id"]
        assert (await client.post("/api/exports/" + created["export_id"] + "/retry")).status_code == 409
    async with service(tmp_path, monkeypatch, vendor) as client:
        entries = await wait_until(lambda: items(client, path + "/exports"),
                                   lambda rows: len(rows) == 2 and all(r["delivery_status"] == "delivered" for r in rows))
        assert len(accepted) == 2 and len(submissions) == 3
        assert submissions[0] == next(sub for sub in submissions[1:] if sub[0] == submissions[0][0])
        by_id = {e["export_id"]: e for e in entries}
        assert by_id[created["export_id"]]["receipt"]["deduplicated"] is True
        for export, case in [(created, first), (newer, second)]:
            record = by_id[export["export_id"]]
            response = await client.get("/api/exports/" + export["export_id"] + "/download")
            assert response.status_code == 200
            assert hashlib.sha256(response.content).hexdigest() == record["sha256"] == record["receipt"]["sha256"]
            assert list(csv.DictReader(io.StringIO(response.text))) == [{
                "case_id": case["case_id"], "case_ref": case["case_ref"], "image_ref": case["image_ref"],
                **FIELDS, "confidence": "0.93"}]
        assert len(await items(client, path + "/exports")) == 2
        assert [r["status"] for r in await items(client, path + "/cases")] == ["exported", "exported", "ocr_done"]


@pytest.mark.parametrize("mismatch", ["sha256", "idempotency_key", "delivery_id"])
async def test_failed_receipt_requires_explicit_retry_with_original_bytes(tmp_path, monkeypatch, mismatch):
    requests = []

    async def vendor(request):
        if request.url.path == "/ocr/parse":
            return httpx.Response(200, json=FIELDS)
        requests.append((request.headers["Idempotency-Key"], request.content))
        if len(requests) == 1:
            return httpx.Response(500, json={"error": "temporarily unavailable"})
        if len(requests) == 2:
            raise httpx.ReadTimeout("lost response")
        record = receipt(request)
        if len(requests) == 3:
            record[mismatch] = "" if mismatch == "delivery_id" else "wrong"
        return httpx.Response(200, json=record)

    async with service(tmp_path, monkeypatch, vendor) as client:
        path = await batch(client, "image")
        assert (await client.post(path + "/process")).status_code == 202
        case, = await completed(client, path)
        await approve(client, case["case_id"])
        created = (await client.post(path + "/export")).json()
        failed, = await wait_until(lambda: items(client, path + "/exports"),
                                   lambda rows: rows[0]["delivery_status"] == "failed")
        assert failed["receipt"] is None and failed["failure_reason"]
    async with service(tmp_path, monkeypatch, vendor) as client:
        assert (await items(client, path + "/exports"))[0]["delivery_status"] == "failed"
        retry = "/api/exports/" + created["export_id"] + "/retry"
        assert (await client.post(retry)).status_code == 202
        await wait_until(lambda: items(client, path + "/exports"),
                         lambda rows: rows[0]["delivery_status"] == "delivered")
        assert (await client.post(retry)).status_code == 409
    assert len(requests) == 4 and len(set(requests)) == 1


async def test_export_handles_busy_database_or_incomplete_review_atomically(tmp_path, monkeypatch):
    async with service(tmp_path, monkeypatch, None) as client:
        path = await batch(client, "image", "other")
        with closing(sqlite3.connect(tmp_path / "app.db")) as db:
            db.execute("BEGIN IMMEDIATE")
            assert (await client.post(path + "/export")).status_code == 503
            db.execute("UPDATE cases SET status='stage2_approved', ocr_fields=?", (json.dumps(FIELDS),))
            db.execute("UPDATE cases SET ocr_fields=NULL WHERE case_ref='R2'")
            db.commit()
        assert (await client.post(path + "/export")).status_code == 409
        assert await items(client, path + "/exports") == []
        assert [c["status"] for c in await items(client, path + "/cases")] == ["stage2_approved"] * 2


async def test_seed_is_opt_in_and_idempotent(tmp_path, monkeypatch):
    sample = tmp_path / "sample.csv"
    sample.write_text(HEADER + "\nR,Name,TEST-ID-1,1990-01-01,2020-01-01,img", encoding="utf-8")
    monkeypatch.setenv("SAMPLE_DATA_PATH", str(sample))
    for enabled, expected in [("0", 0), ("1", 1), ("1", 1)]:
        monkeypatch.setenv("SEED_SAMPLE", enabled)
        async with service(tmp_path, monkeypatch, None):
            with closing(sqlite3.connect(tmp_path / "app.db")) as db:
                assert db.execute("SELECT count(*) FROM batches").fetchone()[0] == expected
                assert db.execute("SELECT count(*) FROM cases").fetchone()[0] == expected


@pytest.mark.parametrize(("name", "value"), [
    ("OCR_CONNECT_TIMEOUT", "0"), ("ONBOARDING_READ_TIMEOUT", "nan"),
    ("OCR_MAX_ATTEMPTS", "1.5"), ("ONBOARDING_BACKOFF", "-1"),
])
async def test_invalid_integration_configuration_fails_startup(tmp_path, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        async with service(tmp_path, monkeypatch, None):
            pass


@pytest.mark.parametrize("name", ["OCR_URL", "ONBOARDING_URL"])
@pytest.mark.parametrize("value", ["file:///unreachable-vendor", "http://127.0.0.999/parse"])
async def test_invalid_vendor_url_is_rejected_before_work_is_accepted(tmp_path, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        async with service(tmp_path, monkeypatch, None):
            pass


async def test_each_attempt_has_a_total_deadline_even_when_transport_never_returns(tmp_path, monkeypatch):
    monkeypatch.setenv("OCR_CONNECT_TIMEOUT", "0.01")
    monkeypatch.setenv("OCR_READ_TIMEOUT", "0.02")
    calls = Counter()

    async def vendor(request):
        image = json.loads(request.content)["image_ref"]
        calls[image] += 1
        if image == "reject":
            return httpx.Response(500, json={"error": "still unavailable"})
        await asyncio.Event().wait()

    async with service(tmp_path, monkeypatch, vendor) as client:
        path = await batch(client, "reject", "never_returns")
        assert (await client.post(path + "/process")).status_code == 202
        result = await completed(client, path)
        assert all(case["status"] == "ocr_failed" for case in result)
        assert all("3 attempts" in case["ocr_failure_reason"] for case in result)
        assert "timeout" in result[1]["ocr_failure_reason"].lower()
        assert calls == {"reject": 3, "never_returns": 3}


@pytest.mark.parametrize("target", ["ocr", "receipt"])
async def test_malformed_oversized_numbers_fail_the_job_without_crashing_worker(tmp_path, monkeypatch, target):
    async def vendor(request):
        if request.url.path == "/ocr/parse":
            fields = dict(FIELDS)
            if target == "ocr":
                fields["confidence"] = 10 ** 400
            return httpx.Response(200, json=fields)
        response = receipt(request)
        response["ingested_at"] = 10 ** 400
        return httpx.Response(200, json=response)

    async with service(tmp_path, monkeypatch, vendor) as client:
        path = await batch(client, "image")
        assert (await client.post(path + "/process")).status_code == 202
        case, = await completed(client, path)
        if target == "ocr":
            assert case["status"] == "ocr_failed"
            assert "Invalid" in case["ocr_failure_reason"]
        else:
            await approve(client, case["case_id"])
            assert (await client.post(path + "/export")).status_code == 202
            failed, = await wait_until(lambda: items(client, path + "/exports"),
                                      lambda rows: rows[0]["delivery_status"] == "failed")
            assert failed["receipt"] is None and "Invalid" in failed["failure_reason"]


async def test_malformed_response_encoding_does_not_abandon_subsequent_jobs(tmp_path, monkeypatch):
    calls = Counter()

    async def vendor(request):
        image = json.loads(request.content)["image_ref"]
        calls[image] += 1
        if image == "broken_encoding":
            raise httpx.DecodingError("malformed gzip response")
        return httpx.Response(200, json=FIELDS)

    async with service(tmp_path, monkeypatch, vendor) as client:
        path = await batch(client, "broken_encoding", "healthy")
        assert (await client.post(path + "/process")).status_code == 202
        failed, healthy = await completed(client, path)
        assert failed["status"] == "ocr_failed" and "encoding" in failed["ocr_failure_reason"]
        assert healthy["status"] == "ocr_done" and healthy["ocr_fields"] == FIELDS
        assert calls == {"broken_encoding": 1, "healthy": 1}


@pytest.mark.parametrize("phase", ["audit", "finalize"])
async def test_busy_result_writes_do_not_repeat_permanent_vendor_failure(tmp_path, monkeypatch, phase):
    calls = Counter()
    locked = asyncio.Event()
    holder = []
    loop = asyncio.get_running_loop()

    def lock_database_once():
        if not holder:
            # This external lock holder is deliberately released by the test's
            # loop thread after the application DB operation runs in its thread.
            connection = sqlite3.connect(tmp_path / "app.db", check_same_thread=False)
            connection.execute("BEGIN IMMEDIATE")
            holder.append(connection)
            loop.call_soon_threadsafe(locked.set)

    original_audit = Worker.audit

    def audit_then_lock(self, kind, row, *args):
        result = original_audit(self, kind, row, *args)
        if phase == "finalize" and kind == "ocr" and row["image_ref"] == "badscan":
            lock_database_once()
        return result

    monkeypatch.setattr(Worker, "audit", audit_then_lock)

    async def vendor(request):
        image = json.loads(request.content)["image_ref"]
        calls[image] += 1
        if image == "badscan":
            if phase == "audit":
                lock_database_once()
            return httpx.Response(422, json={"error": "permanent scan failure"})
        return httpx.Response(200, json=FIELDS)

    try:
        async with service(tmp_path, monkeypatch, vendor) as client:
            path = await batch(client, "badscan", "healthy")
            assert (await client.post(path + "/process")).status_code == 202
            await asyncio.wait_for(locked.wait(), 3)
            await asyncio.sleep(0.02)
            holder[0].rollback()
            holder[0].close()
            failed, healthy = await completed(client, path)
            assert failed["ocr_failure_reason"] == "permanent scan failure"
            assert healthy["status"] == "ocr_done"
            assert calls == {"badscan": 1, "healthy": 1}
    finally:
        for connection in holder:
            try:
                connection.close()
            except sqlite3.Error:
                pass


async def test_queued_delivery_gets_a_turn_before_remaining_ocr_backlog(tmp_path, monkeypatch):
    entered_second = asyncio.Event()
    release_second = asyncio.Event()
    order = []

    async def vendor(request):
        if request.url.path == "/ocr/parse":
            image = json.loads(request.content)["image_ref"]
            order.append("ocr:" + image)
            if image == "second":
                entered_second.set()
                await release_second.wait()
            return httpx.Response(200, json=FIELDS)
        order.append("delivery")
        return httpx.Response(200, json=receipt(request))

    async with service(tmp_path, monkeypatch, vendor) as client:
        path = await batch(client, "first", "second", "third")
        assert (await client.post(path + "/process")).status_code == 202
        await asyncio.wait_for(entered_second.wait(), 3)
        first = (await items(client, path + "/cases"))[0]
        await approve(client, first["case_id"])
        assert (await client.post(path + "/export")).status_code == 202
        release_second.set()
        await wait_until(lambda: items(client, path + "/exports"),
                         lambda rows: rows[0]["delivery_status"] == "delivered")
        await completed(client, path)
        assert order.index("delivery") < order.index("ocr:third")
