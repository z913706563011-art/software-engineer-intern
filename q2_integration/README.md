# Module 2: OCR integration and export delivery

Module 2 extends the existing `app.main:app` application. The API uses one
Uvicorn worker, SQLite-persisted OCR jobs, and an export delivery outbox. No
separate queue server is needed for this exercise.

## Run without Docker

Start each service in a separate terminal from the repository root:

```bash
python3 mock_ocr/server.py
```

```bash
python3 mock_onboarding/server.py
```

```bash
cd q1_api
uvicorn app.main:app --reload
```

On Windows, use the project `.venv\Scripts\python.exe` for each Python command;
from the repository root the API can be started with
`python -m uvicorn app.main:app --app-dir q1_api`. Services run in separate
terminals. Their default URLs are already configured for local operation.

## Configuration

Set environment variables in the API terminal before starting it. The API
does not automatically read a `.env` file; Compose resolves `q3_deploy/.env`.

| Variable | Default |
|---|---|
| `DATABASE_PATH` | Repository `.local/app.db` |
| `OCR_URL` | `http://localhost:9100/ocr/parse` |
| `ONBOARDING_URL` | `http://localhost:9200/ingest` |
| `OCR_CONNECT_TIMEOUT`, `ONBOARDING_CONNECT_TIMEOUT` | 2 seconds |
| `OCR_READ_TIMEOUT`, `ONBOARDING_READ_TIMEOUT` | 3 seconds |
| `OCR_MAX_ATTEMPTS`, `ONBOARDING_MAX_ATTEMPTS` | 3 |
| `OCR_BACKOFF`, `ONBOARDING_BACKOFF` | 0.5 seconds, doubled for the next retry |
| `SEED_SAMPLE` | `0`; set `1` to import the sample once per database |
| `SAMPLE_DATA_PATH` | Repository `data/account_applications.csv` |

URLs and retry values are validated at startup. Each request additionally
has a total deadline of connect plus read timeout. Exhausted retries record
a reason; the configured maximum is the number of attempts, not retries
after an initial attempt. Deliberate 600-second mock hangs therefore cannot
hold a task indefinitely. See measured observations in
`q3_deploy/evidence/mock-observations/README.md` for the timeout rationale.

## Endpoints and workflow

1. Upload CSV with multipart field `file` to `POST /api/batches`.
2. Call `POST /api/batches/{batch_id}/process`. HTTP 202 returns the current
   batch counts plus `queued` and `already_scheduled`; it does not wait for
   OCR. Poll `GET /api/batches/{batch_id}` or the paginated case list.
3. Review `ocr_done` cases through both stages with the Q1 review endpoint.
4. Call `POST /api/batches/{batch_id}/export`. HTTP 202 returns `created`,
   `export_id`, `case_count`, filename, digest and current delivery status.
   An empty selection returns `created:false`, `export_id:null`,
   `case_count:0`; it does not create another empty file.
5. Poll `GET /api/batches/{batch_id}/exports`, whose `items` array contains
   `delivery_status`, `failure_reason`, cumulative `attempts` and `receipt`.
   Download fixed bytes from `GET /api/exports/{export_id}/download`.
6. For a failed delivery, use `POST /api/exports/{export_id}/retry`. It
   starts another bounded run with the same saved bytes and key; running,
   pending and already-delivered records return 409.

CSV columns are `case_id,case_ref,full_name,id_number,dob,issue_date,image_ref,confidence`.
The identity fields and confidence come from the approved OCR result;
`case_ref` and `image_ref` identify the original source. Original applicant
metadata remains separately available in the case API. CSV quoting handles
commas in names. Incomplete approved OCR records reject the entire export
with 409, without marking any cases exported.

## Recovery and idempotency

OCR jobs are atomically claimed from SQLite. OCR and delivery queues take
alternating turns when both have work, so a sustained OCR backlog cannot
starve a ready delivery. Startup requeues interrupted
running jobs, while completed reviews, exports, and permanent OCR failures
remain unchanged. A repeated process request does not duplicate live jobs.
If a received outcome cannot immediately be written to SQLite, the executor
retains it and retries the local write; a database lock does not cause another
vendor request or reset the HTTP retry limit. The local wait is cancelable
and completes once database access is restored.
Only SQLite BUSY/LOCKED errors enter this local retry. Missing tables,
read-only storage and other permanent failures stop the executor, are logged,
and make readiness and further process/export/retry requests return503.
Repair the cause and restart the API to recover durable work; do not restart
the onboarding mock while testing unknown delivery recovery.

Whole synchronous DB operations run in threads with connections created and
closed inside those threads. Cancellation drains an already-submitted DB
operation before returning, and a committed queue write still notifies the
executor if the HTTP caller disconnects. An executor failure during a queue
write returns503 while retaining committed work for recovery.
Database operations share an application-owned scope. Shutdown refuses new
operations and waits for outstanding writes, including those belonging to
cancelled HTTP callers. A worker draining cancellation is already unavailable
to readiness and queue admission before its task finishes.
Unrequested batches are not automatically processed. Correct an unreadable
image or resolve exhausted retries, then import the affected rows as a new
batch; a permanent failure is not silently reset.

The export transaction stores its exact CSV bytes, membership, digest and
unique filename before contacting the onboarding service. That filename is
also its idempotency key. Different exports get different filenames even
if their bytes happen to match. Cases become `exported` independently of
delivery status. An interrupted delivery is retried on startup using the
old identity; a response is accepted only after its identity, digest and
receipt fields validate. New approvals create a new export without changing
an earlier pending snapshot.

Each completed vendor attempt is stored in `integration_attempts` and logged
with the batch/case or export ID, attempt, outcome and elapsed time.
Cancellation before receiving a result may leave no completed-attempt row;
the vendor debug log and persisted running state show that unknown attempt.
Do not restart/reset the onboarding mock while testing retries: its vendor
idempotency records are in memory.

## Verification

Run `python -m pytest q1_api/` from the repository root. Q2 tests cover
transient failures, deadlines, unreadable scans, actual persisted restart
recovery, concurrent export selection, corrupted receipts, explicit retry,
and opt-in idempotent seeding. They do not require Docker or live mocks.

`python q1_api/tests/live_acceptance.py --evidence-dir q3_deploy/evidence/q2-live`
runs separate real API and mock processes on temporary ports, interrupts
the API during OCR and after onboarding ingestion, compares persisted
business states, and records the downloaded CSV and receipts. It stops
only its owned processes. Its short deterministic fault-injection profile
is recorded separately from default-probability measurements. It also writes
`q2-verification.json` with eight independent-source checks; backup V10 is
explicitly deferred to Q3. Expected delivery identity comes from the SQLite
snapshot captured before interruption, independently of the vendor receipt. Actual
results are summarized in [REFLECTION.md](../REFLECTION.md).
