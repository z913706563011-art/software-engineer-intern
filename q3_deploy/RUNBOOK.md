# Operations runbook

Run these commands from `q3_deploy/` with Docker Compose, Bash, and Python 3.

## Start and check

1. Run `cp .env.example .env` for a new checkout, then `python3 scripts/configure_staff.py`. The latter generates two local random credentials, writes only hashes to the native identity file, preserves existing valid settings, and prints no tokens. Set `PORT` for nginx's loopback port, keep `DATABASE_PATH` under `/data`, and set `BACKUP_DIR` to the host backup directory. The internal OCR and onboarding URLs in the example use Compose service names. Set `SEED_SAMPLE=0` to disable sample seeding.
2. Run `docker compose up --build`. In another terminal, run `docker compose ps`, `docker compose exec -T nginx nginx -t`, then `export BASE="http://$(docker compose port nginx 80)"` and `curl -fsS "$BASE/api/ready"`. The readiness response should be HTTP 200 when SQLite is reachable. `/api/health` checks liveness.
3. Run `bash scripts/smoke_test.sh` and check for a delivery receipt. Refresh `BASE` with the command above if a dynamic port changes on recreation. `SMOKE_TIMEOUT` sets the polling window in seconds for each step.

Only nginx binds a host port. It allows 10 MiB per request body to accommodate CSV uploads and returns HTTP 413 above that limit. It waits 30 seconds between reads from an upstream. OCR and export processing are asynchronous API operations, so a slow external response does not hold the triggering API request open.

## Staff access and review history

Health/readiness probes stay public. Every business request needs `Authorization: Bearer <token>`; use the locally generated `STAFF_OFFICER_TOKEN` or `STAFF_SUPERVISOR_TOKEN` in the client. Compose passes only `STAFF_IDENTITIES_JSON` hashes to the API, not those raw tokens. Do not log or upload `.env` or `.local/`.

Stage 1 requires officer; stage 2 requires supervisor and a different stable user ID. Both roles can read/import/process/export/retry. These identities are a prototype staff mapping controlled by the operator, not identity proof or SSO. Keep one ID per person. For rotation, generate a new random token, replace that user's SHA-256 digest and client token while preserving the same `user_id`, then recreate only api/nginx; keep both mock services running so provider deduplication records survive. Do not delete configuration to reset credentials during recovery.

Read `GET /api/cases/{id}/reviews` to see successful actor/time/reason/transitions. Reject decisions require a reason. 401 means identity is absent/invalid; 403 means wrong role or self-review; 409 means a conflicting status or legacy unknown first reviewer. Request IDs link successful decisions without trusting a client-supplied user ID. SQL triggers prevent ordinary event updates/deletes; a privileged DB administrator can still alter the database, so this is not an external immutable audit service.

Never paste CSV rows, document numbers or credentials into notes/request IDs. Reviews reject the current case's known source/OCR document numbers and the caller's current token in these fields with 422 before changing state. This is a targeted safeguard, not general detection of every possible secret. Use short decision reasons without personal data. nginx removes Authorization before proxying `/ocr/*`; `/api/*` retains it for staff authentication.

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

## Upgrade a v1 database

New code deliberately refuses to open a legacy v1 database for service startup.
Schedule a maintenance window. Preserve the previous checkout and image so
that rollback can run the old schema. Set `BACKUP_DIR` to the deployment's
backup directory and `ROLLBACK_DIR` to a separate protected host directory
outside managed retention (use absolute paths). A previous online snapshot
is not the cutover snapshot: writes after it would be lost on restore.

Stop ingress and the worker **before** capturing the final database. Compose
stop drains or terminates these processes before returning; there must be no
other process writing this single-worker deployment's SQLite file. Do not
restart either writer until migration/validation finishes.

```bash
set -euo pipefail
: "${BACKUP_DIR:?Set the absolute deployment backup directory}"
: "${ROLLBACK_DIR:?Set a separate protected rollback directory}"
export BACKUP_DIR ROLLBACK_DIR
mkdir -p "$ROLLBACK_DIR"
chmod 700 "$ROLLBACK_DIR"
cp --no-clobber -- .env "$ROLLBACK_DIR/old.env"
# Generate new staff configuration before the upgraded service is started.
python3 scripts/configure_staff.py
docker compose stop nginx api
stamp=$(date -u +%Y%m%dT%H%M%SZ)
old_image=$(docker compose images -q api | head -n 1)
docker image tag "$old_image" "intern-api-rollback:v1-$stamp"
docker compose build api
bash scripts/migrate.sh --capture "FINAL-v1-$stamp.sqlite3"
cp --no-clobber -- "$BACKUP_DIR/FINAL-v1-$stamp.sqlite3" "$ROLLBACK_DIR/FINAL-v1-$stamp.sqlite3"
chmod 600 "$ROLLBACK_DIR/FINAL-v1-$stamp.sqlite3"
cmp -- "$BACKUP_DIR/FINAL-v1-$stamp.sqlite3" "$ROLLBACK_DIR/FINAL-v1-$stamp.sqlite3"
bash scripts/migrate.sh "FINAL-v1-$stamp.sqlite3" "MIGRATED-v2-$stamp.sqlite3"
bash scripts/restore.sh "MIGRATED-v2-$stamp.sqlite3"
docker compose up -d --wait
export BASE="http://$(docker compose port nginx 80)"
curl -fsS "$BASE/api/ready"
```

`--capture` uses SQLite backup to publish a validated final v1 snapshot only
while API/nginx are stopped. The independent rollback snapshot retains all
commits up to cutover; the original live volume alone is not a rollback copy
because restore overwrites its contents. Keep the old checkout/image, saved
environment and v1 snapshot together; rollback requires the old application,
not the v2 restore validator.

Migration opens that final source read-only, validates its exact v1 schema and
references, creates/validates a separate v2 copy, and atomically publishes
only to a previously absent target. It never migrates the live DB in place.
Existing targets and incompatible sources fail without replacing the target.
The filesystem must support same-directory hard links for this safe publish;
failure leaves the source and existing target untouched.

Old cases/exports/bytes/keys remain intact. Already reviewed/exported cases
get a history-gap marker, not invented actors or timestamps. A legacy
stage-1 approval without a known reviewer cannot continue to stage 2: import
the affected source row into a new batch and repeat review with two known
people. Terminal historical records and existing export delivery identities
remain available. Validate the known batch, audit flags and export receipts
after restore. If migration fails, keep the original snapshot and volume;
diagnose the reported incompatibility before attempting deployment again.
