# Run and verify the project locally

Use Python 3.10 or later. The existing acceptance evidence covers Windows
Python 3.13 and Linux Python 3.10/3.13. Commands below start from the
repository root, the directory containing `requirements.txt`.

The application is a backend API. Swagger at `/docs` is the interactive
interface; there is no separate business frontend.

## 1. Windows tests and automated real-process demonstration

Open PowerShell in the repository root. Reuse the configured `.venv` if it
exists. For a new checkout, create/install it first:

```powershell
if (-not (Test-Path -LiteralPath '.venv/Scripts/python.exe')) {
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Creating the virtual environment failed' }
    ./.venv/Scripts/python.exe -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
}
./.venv/Scripts/python.exe -m pip check
./.venv/Scripts/python.exe -m pytest q1_api/ -q
```

The current suite contains **242 tests**. Then run the real API and both
unmodified mocks without Docker:

```powershell
$runDirectory = Join-Path '.local' ('candidate-replay-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
./.venv/Scripts/python.exe q1_api/tests/live_acceptance.py --evidence-dir $runDirectory
if ($LASTEXITCODE -ne 0) { throw 'Real-process acceptance failed; inspect its evidence' }
Get-Content -LiteralPath (Join-Path $runDirectory 'live-acceptance.json') -Raw
```

Expected: `passed:true`, five checks, eight `cross_source_checks`, and
`owned_processes_exited:true`. `review-audit.json` contains 75 successful
review events; the exported CSV contains 36 cases. The driver uses fresh
temporary databases, ports and credentials, kills/restarts its owned API,
checks delivery deduplication and stops all owned processes. It does not
keep a Swagger server open after finishing. Results stay under ignored
`.local/` for inspection.

On Linux/macOS, use a local `python3 -m venv .venv` environment and
`.venv/bin/python` for the same pytest/live-acceptance commands. Do not reuse
the Windows virtual environment inside WSL.

## 2. Keep a native API running for manual Swagger review

Prepare staff credentials once in PowerShell at the repository root:

```powershell
if (-not (Test-Path -LiteralPath 'q3_deploy/.env')) {
    Copy-Item -LiteralPath 'q3_deploy/.env.example' -Destination 'q3_deploy/.env'
}
./.venv/Scripts/python.exe q3_deploy/scripts/configure_staff.py
```

This preserves existing valid keys and writes the native digest mapping
to `.local/staff-identities.json`. The client tokens are the values of
`STAFF_OFFICER_TOKEN` and `STAFF_SUPERVISOR_TOKEN` in local `q3_deploy/.env`.
Read them locally when using Swagger. Do not commit or include them in
screenshots, notes or export artifacts. Do not source the entire Compose
`.env` into the native API shell: container paths/service names differ.

Use three PowerShell terminals, each opened at the repository root:

**Terminal A — OCR mock**

```powershell
./.venv/Scripts/python.exe mock_ocr/server.py
```

**Terminal B — onboarding mock**

```powershell
./.venv/Scripts/python.exe mock_onboarding/server.py
```

**Terminal C — API with a fresh manual-review database**

```powershell
$env:SEED_SAMPLE = '0'
$env:DATABASE_PATH = Join-Path (Get-Location).Path ('.local/manual-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.db')
./.venv/Scripts/python.exe -m uvicorn app.main:app --app-dir q1_api --host 127.0.0.1 --port 8000 --workers 1
```

Open [Swagger](http://127.0.0.1:8000/docs),
[liveness](http://127.0.0.1:8000/api/health) and
[readiness](http://127.0.0.1:8000/api/ready).

1. In Swagger, use **Authorize** with the officer token value (without a
   variable name, quotes or a second `Bearer` prefix). Upload
   `data/account_applications.csv` through `POST /api/batches` using field
   `file`. Expect 201, 50 input rows, 43 accepted and seven rejected. Save
   the returned batch ID.
2. Call `POST /api/batches/{batch_id}/process`, then poll the batch/cases.
   Processing is asynchronous; wait until no cases remain `pending`.
   Default mock faults can produce `ocr_failed` cases.
3. Select one `ocr_done` case. As officer, submit
   `{"stage":1,"decision":"approve"}` to its review endpoint.
4. Replace the Swagger authorization with the **supervisor** token and
   submit `{"stage":2,"decision":"approve"}`. The expected status is
   `stage2_approved`. Stage2 under an officer token returns403.
5. Read `GET /api/cases/{case_id}/reviews`. Expect two different actors,
   both transitions, timestamps and `history_complete:true`. Rejection
   requires a short nonblank `reason`; do not paste document numbers or
   credentials into notes/request IDs.
6. Call `POST /api/batches/{batch_id}/export`. Save the export ID and poll
   the batch's exports until `delivery_status` is `delivered`. Inspect its
   receipt and download the CSV. A completed export's fixed bytes/key are
   reused on recovery/retry. A second export with no newly approved cases
   returns `created:false`.

If delivery exhausts its bounded attempts, inspect `failure_reason` and use
`POST /api/exports/{export_id}/retry` after addressing the cause. Keep the
onboarding mock running: its in-memory deduplication state is part of the
mock contract. Stop each terminal with Ctrl+C when finished. Manual DBs
remain local and ignored.

## 3. Docker Compose through WSL Ubuntu

Open Ubuntu/WSL and change to this checkout's `q3_deploy/`. All commands in
this section use **Bash**, not PowerShell. Python3, Docker Engine and Compose
must be available in that WSL environment. Keep this terminal open so its
project/port/backup variables remain consistent.

```bash
test -f .env || cp .env.example .env
python3 scripts/configure_staff.py
export COMPOSE_PROJECT_NAME=intern-local-review
export PORT=0
export BACKUP_DIR="$PWD/backups/local-review"
mkdir -p "$BACKUP_DIR"
docker compose config --quiet
docker compose up --build -d --wait --wait-timeout 180
export BASE="http://$(docker compose port nginx 80)"
printf '%s\n' "$BASE"
curl -fsS "$BASE/api/ready"
bash scripts/smoke_test.sh
```

The named project keeps this run separate from other applications. Port0
selects an available loopback port. On first startup its independent volume
gets schema v2; existing v1 data requires the explicit runbook migration.

Expected: all four services (`api`, `mock_ocr`, `mock_onboarding`, `nginx`)
become healthy. Smoke uploads, processes, approves under two identities,
checks history, exports, compares CSV/hash/receipt and verifies one provider
ingestion. The final output starts with `Delivered`. Fault outcomes may
differ from the native driver's controlled scenario.

Use `$BASE/docs` for Swagger at the published port. If the Windows browser
cannot reach that address, first verify `curl` inside WSL; the WSL run does
not depend on Windows-to-WSL browser forwarding.

```bash
docker compose ps
docker compose logs --tail=100 api mock_ocr mock_onboarding nginx
bash scripts/backup.sh
docker compose down
```

`down` stops this project while keeping its named database volume. It does
not reset the next run to an empty database. Refresh BASE after recreating
nginx because its dynamic port can change. For a separate fresh run, use a
new project name/backup directory. Follow the [runbook](q3_deploy/RUNBOOK.md)
for retention, offline restore and legacy migration.

## Common problems

| Symptom | Next action |
|---|---|
| Business request401 | Configure staff and authorize with the local token; probes remain public |
| Review403 | Use the required role; the second reviewer must be a different stable user ID |
| Review409 | Check OCR/prior-stage status and legacy-history flag |
| Review422 | Supply a valid rejection reason and remove known document IDs/credentials from free text |
| Native startup reports missing staff mapping | Run configure_staff from this checkout; check its file/env override |
| Schema v1 startup refusal | Use a new manual DB for replay, or follow the explicit offline migration for data you want to retain |
| Port8000/9100/9200 already occupied | Inspect the owning process or use the automatic driver with temporary ports; do not stop unrelated applications |
| Health200 but ready503 | Inspect executor/storage logs and follow the runbook's repair/restart procedure |
| Process/export returns202 | Poll persisted state;202 means accepted, not completed |
