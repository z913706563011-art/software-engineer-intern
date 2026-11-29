# Operations runbook

Run these commands from `q3_deploy/` with Docker Compose, Bash, and Python 3.

## Start and check

1. Run `cp .env.example .env` for a new checkout. Set `PORT` for nginx's loopback port, keep `DATABASE_PATH` under `/data`, and set `BACKUP_DIR` to the host backup directory. The internal OCR and onboarding URLs in the example use Compose service names. Set `SEED_SAMPLE=0` to disable sample seeding.
2. Run `docker compose up --build`. In another terminal, run `docker compose ps`, `docker compose exec -T nginx nginx -t`, then `export BASE="http://$(docker compose port nginx 80)"` and `curl -fsS "$BASE/api/ready"`. The readiness response should be HTTP 200 when SQLite is reachable. `/api/health` checks liveness.
3. Run `bash scripts/smoke_test.sh` and check for a delivery receipt. Refresh `BASE` with the command above if a dynamic port changes on recreation. `SMOKE_TIMEOUT` sets the polling window in seconds for each step.

Only nginx binds a host port. It allows 10 MiB per request body to accommodate CSV uploads and returns HTTP 413 above that limit. It waits 30 seconds between reads from an upstream. OCR and export processing are asynchronous API operations, so a slow external response does not hold the triggering API request open.

Readiness also requires a running background executor. If `/api/health` is200 but `/api/ready` is503, inspect `docker compose logs --tail=100 api`. A `Background worker failed` or unexpected-stop message means new process/export/retry requests are refused. Fix the reported cause (for example, restore missing tables or make database storage writable), then run `docker compose restart api nginx` and `docker compose up -d --wait`. Do not restart the onboarding mock: its in-memory deduplication records must survive delivery retries. Check batch/export state after recovery; a503 during an in-flight write does not imply rollback. Temporary DB locks retry locally with the known result; permanent errors require this operator repair and restart.

## Logs and OCR recovery

- Run `docker compose logs --tail=100 api mock_ocr mock_onboarding nginx`. Add `-f` to follow. Use the batch ID from import and the case ID from the case list to trace a failed case.
- Check OCR availability with `docker compose exec -T mock_ocr python -c "from urllib.request import urlopen; print(urlopen('http://127.0.0.1:9100/online', timeout=3).read().decode())"`. It should print `{"online": true}`. If unavailable, inspect the mock logs and run `docker compose restart mock_ocr nginx`.
- Inspect `GET /api/batches/{batch_id}/cases?status=ocr_failed` for stored reasons. Reissue `POST /api/batches/{batch_id}/process` for interrupted pending work. After correcting an unreadable scan or resolving the cause of exhausted retries, import only the affected rows into a new batch and process them.

## Back up and restore

Run `bash scripts/backup.sh` while the API is running. It validates the completed online copy before publishing a timestamped SQLite snapshot to `BACKUP_DIR` and keeping the seven newest snapshots. A failed validation leaves existing backups intact. `docker compose down` preserves SQLite's named volume.

Choose a snapshot basename from `BACKUP_DIR`. Stop nginx and the API to suspend changes while restoring. The helper rejects a running API, an empty/corrupt/incompatible snapshot, or broken references before opening the live database for writes.

Backup and restore both require the exact schema defined by the current application, including constraints, defaults and indexes. Snapshots from another application version require an explicit migration first.

```bash
docker compose stop nginx api
bash scripts/restore.sh 'SNAPSHOT.sqlite3'
docker compose up -d --wait
export BASE="http://$(docker compose port nginx 80)"
curl -fsS "$BASE/api/ready"
```

The restore prints the snapshot and restored case count. Query a known batch from the snapshot with `GET /api/batches/{batch_id}`. If validation fails, the original DB is unchanged; inspect the chosen snapshot before restarting the original system.

For delivery failures, inspect `GET /api/batches/{id}/exports` and the stored reason, then `POST /api/exports/{export_id}/retry` after resolving the cause. This reuses the saved file/key; do not manufacture a new export to retry an unknown delivery.
