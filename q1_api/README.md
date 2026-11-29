# Module 1: Core API

The [Module 1 requirements](../README.md#3-module-1-core-api) define endpoints, review behavior, and test coverage. The [repository layout](../README.md#2-fixed-structure-and-naming) defines fixed paths and names.

## Start the API

From the repository root:

```bash
python -m pip install -r requirements.txt
cd q1_api
uvicorn app.main:app --reload
```

The app creates its SQLite schema at startup. It uses `.local/app.db` at the repository root by default. Set `DATABASE_PATH` to override that path.

## Import a batch

Run this from the repository root while the API is running.

```bash
curl -F "file=@data/account_applications.csv" http://localhost:8000/api/batches
```

Use the multipart field `file` with a UTF-8 CSV. A UTF-8 byte order mark is accepted. The header must contain `case_ref`, `applicant_name`, `id_number`, `dob`, `issue_date`, and `image_ref` exactly once each. Every field needs a value. Both dates must be real calendar dates in `YYYY-MM-DD` format. The first occurrence of a case reference reserves it within that batch. Empty lines are skipped.

A successful upload returns HTTP 201 with `batch_id`, `input_rows`, `accepted`, `rejected`, and `errors`. A rejected row can have several errors and contributes once to `rejected`. Each error includes `line` (the row's starting file line, with the header on line 1), `case_ref`, `field`, and `reason`. An unreadable, empty, or malformed CSV returns HTTP 422.

## Read and review cases

| Endpoint | Response |
| --- | --- |
| `GET /api/batches/{batch_id}` | Import result plus `total_cases` and `status_counts` for all case statuses |
| `GET /api/batches/{batch_id}/cases` | `items`, `total`, `page`, and `page_size`. Filter with an optional `status`. Results follow CSV order. Pages start at 1 and `page_size` defaults to 20 with a maximum of 100. |
| `POST /api/cases/{case_id}/review` | Updated case for a JSON body such as `{"stage": 1, "decision": "approve"}` |
| `GET /api/health` | HTTP 200 with `{"status":"ok"}` |
| `GET /api/ready` | HTTP 200 with `{"status":"ready"}` when SQLite queries succeed and the background executor is running, otherwise HTTP 503 |

Each case includes `case_id`, `batch_id`, `status`, the six original CSV fields, and nullable `ocr_fields` and `ocr_failure_reason`. Stage 1 requires `ocr_done`. Stage 2 requires `stage1_approved`. Both stages accept `approve` or `reject`, and a rejection ends review. Unknown resources return HTTP 404. A decision that conflicts with the current status returns HTTP 409 with its reason.

If the background executor fails, liveness and read operations remain available, while readiness and new process/export/retry requests return HTTP 503. Inspect the logged cause, repair the database or configuration, and restart the API as described in the runbook. A write already committed during an executor failure remains durable; inspect batch/export state after recovery rather than assuming that HTTP 503 rolled it back.

## Run tests

From the repository root:

```bash
python -m pytest q1_api/
```

The tests use temporary SQLite files. Review tests set the starting OCR status directly in their fixture.
