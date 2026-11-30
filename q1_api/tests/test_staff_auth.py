import json

import httpx
import pytest

from app.main import create_app
from app.db import transaction
from staff_helpers import headers, identities_json

CSV = b"case_ref,applicant_name,id_number,dob,issue_date,image_ref\nR,Test,TEST-ID-1,1990-01-01,2020-01-01,image.jpg\n"


@pytest.fixture
async def secured(tmp_path, monkeypatch):
    monkeypatch.setenv("SEED_SAMPLE", "0")
    monkeypatch.setenv("STAFF_IDENTITIES_JSON", identities_json())
    app = create_app(str(tmp_path / "app.db"))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield app, client


@pytest.mark.parametrize(("method", "path"), [
    ("POST", "/api/batches"), ("GET", "/api/batches/unknown"),
    ("GET", "/api/batches/unknown/cases"), ("POST", "/api/cases/unknown/review"),
    ("POST", "/api/batches/unknown/process"), ("POST", "/api/batches/unknown/export"),
    ("GET", "/api/batches/unknown/exports"), ("GET", "/api/exports/unknown/download"),
    ("POST", "/api/exports/unknown/retry"),
])
async def test_all_business_routes_require_verified_identity(secured, method, path):
    app, client = secured
    response = await client.request(method, path)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize("authorization", ["Bearer invalid-token-never-authorized", "Basic abc", "Bearer"])
async def test_forged_identity_does_not_grant_access(secured, authorization):
    app, client = secured
    response = await client.get("/api/batches/unknown", headers={"Authorization": authorization, "X-User-Id": "supervisor"})
    assert response.status_code == 401


async def test_failed_authentication_does_not_log_token(secured, caplog):
    app, client = secured
    secret = "untrusted-token-must-not-appear-in-logs"
    with caplog.at_level("WARNING"):
        result = await client.get("/api/batches/unknown", headers={"Authorization": "Bearer " + secret, "X-Request-ID": secret})
    assert result.status_code == 401
    assert secret not in caplog.text
    assert result.headers["X-Request-ID"] != secret


async def test_health_probes_are_public_and_valid_staff_can_use_business_api(secured):
    app, client = secured
    assert (await client.get("/api/health")).status_code == 200
    assert (await client.get("/api/ready")).status_code == 200
    result = await client.post("/api/batches", files={"file": ("sample.csv", CSV)}, headers=headers())
    assert result.status_code == 201
    assert result.json()["accepted"] == 1


async def test_missing_auth_configuration_fails_closed(tmp_path, monkeypatch):
    monkeypatch.delenv("STAFF_IDENTITIES_JSON", raising=False)
    monkeypatch.setenv("STAFF_IDENTITIES_FILE", str(tmp_path / "absent.json"))
    monkeypatch.setenv("SEED_SAMPLE", "0")
    app = create_app(str(tmp_path / "app.db"))
    with pytest.raises(ValueError, match="STAFF"):
        async with app.router.lifespan_context(app):
            pass


@pytest.mark.parametrize("config", ["", "not-json", "[]", "{}",
    '[{"user_id":"x","roles":["admin"],"token_sha256":"' + 'a'*64 + '"}]',
    '[{"user_id":"x","roles":["officer"],"token_sha256":"plaintext"}]'])
async def test_invalid_auth_configuration_fails_startup(tmp_path, monkeypatch, config):
    monkeypatch.setenv("STAFF_IDENTITIES_JSON", config)
    monkeypatch.setenv("SEED_SAMPLE", "0")
    app = create_app(str(tmp_path / "app.db"))
    with pytest.raises(ValueError, match="STAFF"):
        async with app.router.lifespan_context(app):
            pass


@pytest.mark.parametrize(("stage", "role", "status"), [(1, "supervisor", "ocr_done"), (2, "officer", "stage1_approved")])
async def test_review_stage_requires_its_authorized_role(secured, stage, role, status):
    app, client = secured
    imported = await client.post("/api/batches", files={"file": ("sample.csv", CSV)}, headers=headers())
    batch_id = imported.json()["batch_id"]
    page = await client.get(f"/api/batches/{batch_id}/cases", headers=headers())
    case_id = page.json()["items"][0]["case_id"]
    with transaction(app.state.db_path, write=True) as connection:
        connection.execute("UPDATE cases SET status=?", (status,))
    response = await client.post(f"/api/cases/{case_id}/review", json={"stage": stage, "decision": "approve"}, headers=headers(role))
    assert response.status_code == 403
    with transaction(app.state.db_path) as connection:
        assert connection.execute("SELECT status FROM cases").fetchone()[0] == status
