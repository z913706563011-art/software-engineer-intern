import asyncio
import hashlib
from contextlib import closing
from datetime import datetime, timezone
import json
import sqlite3

import httpx
import pytest

from app.db import transaction
from app.main import create_app
from staff_helpers import TOKENS, headers

CSV = b"case_ref,applicant_name,id_number,dob,issue_date,image_ref\nR,Test,TEST-ID-1,1990-01-01,2020-01-01,image.jpg\n"


@pytest.fixture
async def case_api(tmp_path, monkeypatch):
    monkeypatch.setenv("SEED_SAMPLE", "0")
    app = create_app(str(tmp_path / "app.db"))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", headers=headers()) as client:
            batch = (await client.post("/api/batches", files={"file": ("sample.csv", CSV)})).json()
            item = (await client.get(f"/api/batches/{batch['batch_id']}/cases")).json()["items"][0]
            with transaction(app.state.db_path, write=True) as connection:
                connection.execute("UPDATE cases SET status='ocr_done'")
            yield app, client, item["case_id"]


async def review(client, case_id, stage, decision="approve", *, role=None, reason=None):
    body = {"stage": stage, "decision": decision}
    if reason is not None:
        body["reason"] = reason
    chosen = role or ("supervisor" if stage == 2 else "officer")
    return await client.post(f"/api/cases/{case_id}/review", json=body,
                             headers={**headers(chosen), "X-User-Id": "forged-user", "X-Request-ID": f"audit-request-{stage}"})


async def history(client, case_id):
    response = await client.get(f"/api/cases/{case_id}/reviews")
    assert response.status_code == 200
    return response.json()


async def test_successful_reviews_record_authenticated_actor_transition_reason_and_time(case_api):
    app, client, case_id = case_api
    first = await review(client, case_id, 1, reason="checked")
    second = await review(client, case_id, 2, reason="confirmed")
    assert first.status_code == second.status_code == 200
    assert first.headers["X-Request-ID"] == "audit-request-1"
    result = await history(client, case_id)
    assert result["history_complete"] is True
    assert [(item["stage"], item["actor_id"], item["from_status"], item["to_status"], item["reason"]) for item in result["items"]] == [
        (1, "officer", "ocr_done", "stage1_approved", "checked"),
        (2, "supervisor", "stage1_approved", "stage2_approved", "confirmed")]
    assert [item["request_id"] for item in result["items"]] == ["audit-request-1", "audit-request-2"]
    for item in result["items"]:
        assert datetime.fromisoformat(item["occurred_at"].replace("Z", "+00:00")).utcoffset() == timezone.utc.utcoffset(None)
    assert len({item["event_id"] for item in result["items"]}) == 2
    rendered = json.dumps(result)
    assert "TEST-ID-1" not in rendered
    assert all(token not in rendered for token in TOKENS.values())


async def test_two_roles_do_not_allow_the_same_person_to_review_twice(case_api):
    app, client, case_id = case_api
    assert (await review(client, case_id, 1, role="both")).status_code == 200
    response = await review(client, case_id, 2, role="both")
    assert response.status_code == 403
    assert "different" in response.json()["detail"].lower()
    result = await history(client, case_id)
    assert [event["actor_id"] for event in result["items"]] == ["both"]
    with transaction(app.state.db_path) as connection:
        assert connection.execute("SELECT status FROM cases").fetchone()[0] == "stage1_approved"


@pytest.mark.parametrize("reason", [None, "", "   "])
async def test_rejection_requires_a_nonempty_reason(case_api, reason):
    app, client, case_id = case_api
    response = await review(client, case_id, 1, "reject", reason=reason)
    assert response.status_code == 422
    assert (await history(client, case_id))["items"] == []


async def test_rejection_reason_is_trimmed_and_rejected_case_cannot_continue(case_api):
    app, client, case_id = case_api
    assert (await review(client, case_id, 1, "reject", reason="  mismatch  ")).status_code == 200
    assert (await review(client, case_id, 2)).status_code == 409
    result = await history(client, case_id)
    assert len(result["items"]) == 1
    assert result["items"][0]["reason"] == "mismatch"
    assert result["items"][0]["to_status"] == "stage1_rejected"


async def test_parallel_reviews_only_write_one_success_event(case_api):
    app, client, case_id = case_api
    replies = await asyncio.gather(review(client, case_id, 1), review(client, case_id, 1))
    assert sorted(reply.status_code for reply in replies) == [200, 409]
    assert len((await history(client, case_id))["items"]) == 1


async def test_audit_insert_failure_rolls_back_the_case_transition(case_api):
    from app.auth import Principal
    from app.reviews import review_case
    app, client, case_id = case_api
    with transaction(app.state.db_path, write=True) as connection:
        connection.execute("CREATE TRIGGER audit_failure BEFORE INSERT ON review_events BEGIN SELECT RAISE(ABORT,'injected audit write failure'); END")
    with pytest.raises(sqlite3.IntegrityError):
        review_case(case_id, 1, "approve", actor=Principal("officer", frozenset({"officer"})),
                    reason=None, request_id="rollback-probe", db_path=app.state.db_path)
    with transaction(app.state.db_path) as connection:
        assert connection.execute("SELECT status FROM cases").fetchone()[0] == "ocr_done"
        assert connection.execute("SELECT count(*) FROM review_events").fetchone()[0] == 0


@pytest.mark.parametrize("statement", ["UPDATE review_events SET actor_id='forged'", "DELETE FROM review_events"])
async def test_audit_events_cannot_be_modified_or_deleted(case_api, statement):
    app, client, case_id = case_api
    assert (await review(client, case_id, 1)).status_code == 200
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        with transaction(app.state.db_path, write=True) as connection:
            connection.execute(statement)
    assert (await history(client, case_id))["items"][0]["actor_id"] == "officer"


@pytest.mark.parametrize("collision", ["event_id", "case_stage"])
async def test_sqlite_conflict_replacement_cannot_displace_an_audit_event(case_api, collision):
    app, client, case_id = case_api
    assert (await review(client, case_id, 1)).status_code == 200
    original = (await history(client, case_id))["items"][0]
    replacement = dict(original, actor_id="forged")
    if collision == "event_id":
        replacement["stage"] = 2
    else:
        replacement["event_id"] = "new-event-same-case-and-stage"
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        with transaction(app.state.db_path, write=True) as connection:
            assert connection.execute("PRAGMA recursive_triggers").fetchone()[0] == 0
            connection.execute("INSERT OR REPLACE INTO review_events(" + ",".join(replacement) + ") VALUES(" + ",".join("?" for _ in replacement) + ")", tuple(replacement.values()))
    assert (await history(client, case_id))["items"] == [original]


@pytest.mark.parametrize("placement", ["reason", "request_id", "copied_ocr_reason", "current_token"])
async def test_sensitive_review_text_is_rejected_without_state_or_audit_change(case_api, placement):
    app, client, case_id = case_api
    note = "Name mismatch; copied CSV row: R,Test,TEST-ID-1,1990-01-01,2020-01-01,image.jpg"
    request_headers = {**headers(), "X-Request-ID": "privacy-probe"}
    if placement == "request_id":
        note = "Name mismatch"
        request_headers["X-Request-ID"] = "copied-TEST-ID-1"
    elif placement == "copied_ocr_reason":
        with transaction(app.state.db_path, write=True) as connection:
            connection.execute("UPDATE cases SET ocr_fields=?", (json.dumps({"id_number": "TEST-ID-OCR-123"}),))
        note = "OCR mismatch TEST-ID-OCR-123"
    elif placement == "current_token":
        note = "Copied authorization: " + TOKENS["officer"]
    response = await client.post(f"/api/cases/{case_id}/review", json={"stage": 1, "decision": "reject", "reason": note}, headers=request_headers)
    assert response.status_code == 422
    assert note not in response.text
    assert (await history(client, case_id))["items"] == []
    with transaction(app.state.db_path) as connection:
        assert connection.execute("SELECT status FROM cases").fetchone()[0] == "ocr_done"


async def test_unknown_old_reviewer_is_not_replaced_with_an_invented_identity(case_api):
    app, client, case_id = case_api
    with transaction(app.state.db_path, write=True) as connection:
        connection.execute("UPDATE cases SET status='stage1_approved'")
        connection.execute("INSERT INTO review_history_gaps VALUES (?,?)", (case_id, "2026-01-01T00:00:00Z"))
    result = await history(client, case_id)
    assert result["history_complete"] is False and result["items"] == []
    response = await review(client, case_id, 2)
    assert response.status_code == 409
    assert "unknown" in response.json()["detail"].lower()


async def test_history_endpoint_requires_authentication(case_api):
    app, client, case_id = case_api
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as anonymous:
        response = await anonymous.get(f"/api/cases/{case_id}/reviews")
    assert response.status_code == 401


async def test_token_rotation_preserves_same_person_restriction(tmp_path, monkeypatch):
    monkeypatch.setenv("SEED_SAMPLE", "0")
    db = str(tmp_path / "rotation.db")
    first_app = create_app(db)
    async with first_app.router.lifespan_context(first_app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=first_app), base_url="http://test", headers=headers("both")) as client:
            batch = (await client.post("/api/batches", files={"file": ("sample.csv", CSV)})).json()
            case_id = (await client.get(f"/api/batches/{batch['batch_id']}/cases")).json()["items"][0]["case_id"]
            with transaction(db, write=True) as connection:
                connection.execute("UPDATE cases SET status='ocr_done'")
            assert (await review(client, case_id, 1, role="both")).status_code == 200
    new_token = "unit-rotated-supervisor-key-not-for-deployment"
    monkeypatch.setenv("STAFF_IDENTITIES_JSON", json.dumps([{
        "user_id": "both", "roles": ["supervisor"],
        "token_sha256": hashlib.sha256(new_token.encode()).hexdigest()}]))
    next_app = create_app(db)
    async with next_app.router.lifespan_context(next_app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=next_app), base_url="http://test", headers={"Authorization": "Bearer " + new_token}) as client:
            response = await client.post(f"/api/cases/{case_id}/review", json={"stage": 2, "decision": "approve"})
            assert response.status_code == 403
            assert len((await history(client, case_id))["items"]) == 1
