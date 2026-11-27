# Implementation reflection

Q1 and Q2 are implemented and verified locally. Q3 operational acceptance and remote submission remain separate work. Measurements below distinguish default-probability observations from controlled recovery experiments.

## 1. Design decisions

| Decision | Rationale |
|---|---|
| Database | Standard-library SQLite. This batch-sized exercise benefits from a self-contained local setup, transactional export membership, and an online backup API. Writes are serialized with BEGIN IMMEDIATE and a bounded busy timeout. |
| Background OCR processing | app/jobs.py runs one application-lifespan executor. Queued/running OCR jobs and export delivery states are durable SQLite rows; an Event only wakes the executor. Startup requeues interrupted work without resetting reviewed cases or permanent failures. This design requires one Uvicorn worker. |
| Review state machine | app/reviews.py owns the review transition table and conditional transactional updates. Original input and parsed OCR fields remain separate. |
| Delivery idempotency key | Each immutable export has a unique UUID-derived filename, which is also its key. Bytes, key, membership and SHA-256 commit before any external request. Retries and restarts use those saved values, while a new export gets a new identity. Case exported and export delivery status are separate. |

## 2. Mock observations and retry configuration

| Item | Measurement or decision |
|---|---|
| Observed OCR failure rates | Unmodified mock, seed42, default FAIL_RATE=.20/HANG_RATE=.10/HANG_SECONDS=600. Fifty sequential readable attempts with no retries produced30 ok,12 HTTP500,8 hang:60%,24%,16% respectively. Five additional badscan attempts all returned422 and are excluded from the readable denominator. A .5-second diagnostic timeout matched all8 debug hang records. Full records: q3_deploy/evidence/mock-observations/. |
| OCR timeout | Default connect2s/read3s. Completed non-hang diagnostic responses had p50=1.819ms and p95=22.306ms, n=42. Read3s leaves ample local margin without waiting600s. Every attempt also has a total connect+read deadline, so an unresponsive transport cannot hold the executor forever. Diagnostic timeouts are censored observations, not completed600-second service latency. |
| Retry limit | Three maximum attempts per processing run, with .5s then1s backoff. HTTP500, transport errors and timeouts retry; unreadable422 and invalid200 payloads terminate explicitly. A recovered unknown attempt can be repeated because parsing has no external side effects. Cumulative completed attempts remain in SQLite across runs. |
| Exhausted retries | OCR stores ocr_failed and its reason, visible via the case list filter. Staff inspect vendor availability and correct/reimport affected rows in a new batch; process only resumes pending/interrupted work. Delivery exhaustion stores failed with the original snapshot/key; staff explicitly POST /api/exports/{id}/retry after diagnosis. |

## 3. Verification evidence

Tests run from the repository root with the prepared project venv. The final Q2 suite passed145 tests;23 specifically exercise Q2,83 exercise the independent evidence checker, and39 cover Q1. See DEVELOPMENT_LOG.md for the test-first sequence and final verification updates.

### OCR recovery

The real-process driver is q1_api/tests/live_acceptance.py. It starts actual Uvicorn and the unchanged mocks on owned temporary ports. For deterministic comparison, OCR failure probability is0 and delay probability1 with a .1-second delay, below the .5-second experimental read timeout. This profile supplies enough in-flight time to kill the API; it is not a measurement of the default fault distribution.

The sample imports50 rows, accepts43 and rejects7. A clean run yields38 ocr_done and5 unreadable ocr_failed. The API is force-stopped during another batch, then restarted on the same SQLite file. All43 case_ref/status/OCR-field results match the clean run. The stored pending snapshot, complete vendor request records and comparison are in [q2-live evidence](q3_deploy/evidence/q2-live/). Completed-attempt audit rows are separate from vendor attempts that lost their response before local completion.

### Account-opening submission

After six invalid review requests returned409 without changing state, two cases were rejected at different review stages. The remaining36 cases were approved, exported and delivered. The downloaded CSV contains exactly the selected36 IDs and matches both the stored export digest and the receipt digest.

The onboarding fault profile is FAIL_RATE=0, LOST_RATE=1, LOST_SECONDS=10; the experimental application read timeout is3s. After the provider records ingestion, the API is force-killed. delivery-at-interruption.json proves delivery_status=delivering and receipt=NULL before and after the stop. Restart retrieves a deduplicated receipt using the original key/bytes; debug-deliveries.json contains one ingestion with attempts=2. A subsequent export with no new approvals creates no record.

[q2-verification.json](q3_deploy/evidence/q2-live/q2-verification.json) records eight passing cross-source gates V01–V08. V10 backup is explicitly deferred to Q3; its absence was not reported as a pass.

The fresh independent Q2 review found five important boundaries. Regression tests first reproduced six failures. Fixes retain known vendor results while retrying local SQLite writes, reject invalid endpoints with the HTTP client's parser, terminate malformed encoded responses without killing the worker, alternate OCR/delivery queues, and bind receipt validation evidence to the pre-interruption SQLite identity rather than to the receipt itself. Final full-suite and real-process verification both passed after these changes.

Two non-blocking review notes remain for Q3: shorten the ordinary CSV parse writer-lock duration, and use a POSIX hard kill in the Linux crash helper. The recorded Windows interruption uses taskkill /T /F and does exercise a hard crash; no Linux hard-crash result is claimed here.

### Backup retention

Not completed for the final combined application in this Q2 milestone. Isolated operational fixtures exist from Q3 preparation, but final application retention/restore evidence and the operator restore review finding remain Q3 work.

## 4. AI-generated code requiring further review

Candidate sign-off is pending. The AI-assisted application and tests have automated verification and independent review records, but the candidate must review and explain app/jobs.py recovery/cancellation, app/exports.py transaction boundaries and stable identity, and app/integrations.py retry/deadline behavior before submitting. TOOLS.md and AI_LOG.md identify the contributions and changes. This record does not assume the candidate has already understood generated code.

## 5. Incomplete work and next steps

Q3 files were prepared before an account-usage interruption and are not yet the completed combined-stack deliverable. Remaining work: final seeded Compose startup, live smoke against Q2, application backup retention/restore, resolving the operator restore review finding, final CI execution on the submitted SHA, public fork and email submission. None blocks the verified local Q2 workflow. With an additional day, finish these acceptance gates and review operational failure handling with the candidate.
