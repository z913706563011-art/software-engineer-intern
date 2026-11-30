# Module 3: Deployment and operations

This module provides the four-service Compose stack, nginx routing, live SQLite backups, offline restore and an end-to-end smoke test. See [RUNBOOK.md](RUNBOOK.md) for operating commands and [REFLECTION.md](../REFLECTION.md) for recorded acceptance results.

| File | Required content |
|---|---|
| `Dockerfile` | API image, dependencies, application files, and startup command |
| `docker-compose.yml` | Services, persistent storage, health checks, and startup dependencies |
| `nginx.conf` | API and OCR routing, request-body limit, and proxy timeouts |
| `.env.example` | Environment variable names and non-secret example values |
| `scripts/backup.sh` | Database backup and retention of the seven most recent files |
| `scripts/backup_db.py`, `scripts/restore_db.py` | Shared snapshot validation, online copying and guarded restore |
| `scripts/restore.sh` | Refuse restore while API/nginx is running |
| `scripts/configure_staff.py`, `scripts/staff_config.py` | Generate and safely read local credentials without printing tokens |
| `scripts/migrate.sh`, `scripts/migrate_db.py` | Convert a validated v1 snapshot to a new v2 copy without overwriting data |
| `scripts/test_proxy_headers.sh` | Real nginx regression: retain API authentication and remove staff credentials from OCR |
| `scripts/smoke_test.sh` | One batch through import, OCR, both reviews, export, and delivery |
| `RUNBOOK.md` | Tested startup, log access, OCR diagnosis, and restore instructions |

The Compose build context for the API is the repository root. Dockerfile `COPY` paths must use that context. Keep filenames and service names as specified in the [repository layout](../README.md#2-fixed-structure-and-naming).

## Configure and start

Run these commands from `q3_deploy/`:

```bash
cp .env.example .env
python3 scripts/configure_staff.py
docker compose up --build -d --wait
export BASE="http://$(docker compose port nginx 80)"
```

The example uses a persistent SQLite volume and internal service addresses. Keep `.env` out of Git. Set `BASE` to the published nginx address when changing `PORT`; the discovery command is in the runbook.

After startup, run the smoke test in another terminal from `q3_deploy/`:

```bash
bash scripts/smoke_test.sh
```

## Configure nginx

Preserve `/ocr/parse` when forwarding OCR requests. A `proxy_pass` URI can change the forwarded path. Verify the received path against the [OCR endpoint](../mock_ocr/README.md#request-contract).

Set `client_max_body_size` for the expected upload sizes and test the limit. Set `proxy_read_timeout` to match the intended client-visible behavior during an upstream delay. Document the rationale for the chosen values.

Verify that `/api/*` reaches the API and `/ocr/*` reaches the mock OCR service through nginx.
