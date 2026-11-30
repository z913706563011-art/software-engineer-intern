# Implementation reflection

Q1, Q2 and Q3 are implemented and verified locally. Hosted CI, public submission and candidate sign-off remain pending. Measurements below distinguish default-probability observations from controlled recovery experiments.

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

The final clean-checkout suite passed166 tests on Windows (62.16s) and Linux (17.99s):40 Q1,23 Q2,83 evidence-checker and20 backup/restore tests. The Windows run used the prepared external venv; Linux used the newly built API image with the clean source mounted read-only. Neither used an existing development database. Source-snapshot and blob-manifest identity are recorded in [clean-checkout.json](q3_deploy/evidence/clean-checkout.json). The final module commit adds records/evidence while retaining those verified source blobs.

### OCR recovery

The real-process driver is q1_api/tests/live_acceptance.py. It starts actual Uvicorn and the unchanged mocks on owned temporary ports. For deterministic comparison, OCR failure probability is0 and delay probability1 with a .1-second delay, below the .5-second experimental read timeout. This profile supplies enough in-flight time to kill the API; it is not a measurement of the default fault distribution.

The sample imports50 rows, accepts43 and rejects7. A clean run yields38 ocr_done and5 unreadable ocr_failed. The API is force-stopped during another batch, then restarted on the same SQLite file. All43 case_ref/status/OCR-field results match the clean run. The stored pending snapshot, complete vendor request records and comparison are in [q2-live evidence](q3_deploy/evidence/q2-live/). Completed-attempt audit rows are separate from vendor attempts that lost their response before local completion.

### Account-opening submission

After six invalid review requests returned409 without changing state, two cases were rejected at different review stages. The remaining36 cases were approved, exported and delivered. The downloaded CSV contains exactly the selected36 IDs and matches both the stored export digest and the receipt digest.

The onboarding fault profile is FAIL_RATE=0, LOST_RATE=1, LOST_SECONDS=10; the experimental application read timeout is3s. After the provider records ingestion, the API is force-killed. delivery-at-interruption.json proves delivery_status=delivering and receipt=NULL before and after the stop. Restart retrieves a deduplicated receipt using the original key/bytes; debug-deliveries.json contains one ingestion with attempts=2. A subsequent export with no new approvals creates no record.

[q2-verification.json](q3_deploy/evidence/q2-live/q2-verification.json) records eight passing cross-source gates V01–V08. V10 backup is explicitly deferred to Q3; its absence was not reported as a pass.

The fresh independent Q2 review found five important boundaries. Regression tests first reproduced six failures. Fixes retain known vendor results while retrying local SQLite writes, reject invalid endpoints with the HTTP client's parser, terminate malformed encoded responses without killing the worker, alternate OCR/delivery queues, and bind receipt validation evidence to the pre-interruption SQLite identity rather than to the receipt itself. Final full-suite and real-process verification both passed after these changes.

Both Q2 follow-ups are resolved: ordinary CSV parsing precedes its writer transaction (atomic sample seeding is retained), and POSIX live interruption now uses SIGKILL. [Linux hard-crash evidence](q3_deploy/evidence/linux-hard-crash/live-acceptance.json) records five passing live checks and eight cross-source checks. The final clean-checkout Windows native run also passed five live checks and eight cross-source checks using taskkill /T /F. All owned child processes exited.

### Backup retention

Nine real online application backups were executed. The last run saw eight owned snapshots before retention and the independent directory listing contained the newest seven afterward. The live WAL fixture also verified concurrent distinct filenames, unrelated-file preservation and preservation of previous backups when the source is unavailable. An expected negative-branch error appears in backup-wal.log; the fixture itself exited0.

Before the final retention pass (UTC names):

```text
app-20261127T171232526108Z-e54d4e9f9ade420fa1b733404c92a2e1.sqlite3
app-20261127T171233674703Z-64e4b71fbf0b46f382e201d8200e1763.sqlite3
app-20261127T171234855919Z-351fc81ddc32452ca54e11ffaa5fd4bc.sqlite3
app-20261127T171236200692Z-767ad9bc9fad410987eb91464149cbc2.sqlite3
app-20261127T171237326583Z-21af292fcb654a8b950688812c6e2bca.sqlite3
app-20261127T171238514333Z-aa1594f725a74924855a80d854d8ecfb.sqlite3
app-20261127T171239610887Z-14805290025d4bb5b118dc22d7a9ff5c.sqlite3
app-20261127T171240761086Z-05440e74644946d7a4c06e0a648b455f.sqlite3
```

After retention:

```text
app-20261127T171233674703Z-64e4b71fbf0b46f382e201d8200e1763.sqlite3
app-20261127T171234855919Z-351fc81ddc32452ca54e11ffaa5fd4bc.sqlite3
app-20261127T171236200692Z-767ad9bc9fad410987eb91464149cbc2.sqlite3
app-20261127T171237326583Z-21af292fcb654a8b950688812c6e2bca.sqlite3
app-20261127T171238514333Z-aa1594f725a74924855a80d854d8ecfb.sqlite3
app-20261127T171239610887Z-14805290025d4bb5b118dc22d7a9ff5c.sqlite3
app-20261127T171240761086Z-05440e74644946d7a4c06e0a648b455f.sqlite3
```

The snapshot held86 cases and2 batches. A new post-snapshot batch raised the live count to87. Restore refused while API/nginx were running; an empty snapshot was rejected offline and left all87 cases unchanged. Restoring the chosen valid snapshot returned86 cases, matched the complete source records, preserved the known sample batch and removed the post-snapshot batch (HTTP404).

Fresh review reproduced two data-safety defects: checking only column existence accepted extra required columns; copying an empty source could rotate away good backups. A single fix pass added canonical application DDL/integrity/reference validation shared by backup and restore. The completed temporary backup is validated before publication/retention; restore validates before opening its target. A live recheck exposed harmless SQLite identifier quoting after rename; a regression now accepts that formatting while rejecting changed constraints/defaults/keys/triggers. All20 operational unit tests pass. Incompatible-version snapshots require explicit migration.

The combined [verification.json](q3_deploy/evidence/q3-live/verification.json) has nine passing automatic gates V01–V08 and V10. Its first eight use the final clean Windows native run; V10 uses the separate final Compose application backup/restore run. The actual CSV bytes, SQLite captures, provider records, file lists and restore records remain separately inspectable. V09 is covered by [operations.json](q3_deploy/evidence/q3-live/operations.json) and raw Compose/nginx/readiness evidence; it is not presented as an extra automatic checker gate.

## 4. AI-generated code requiring further review

Candidate sign-off is pending. The AI-assisted application and tests have automated verification and independent review records, but the candidate must review and explain app/jobs.py recovery/cancellation, app/exports.py transaction boundaries and stable identity, and app/integrations.py retry/deadline behavior before submitting. TOOLS.md and AI_LOG.md identify the contributions and changes. This record does not assume the candidate has already understood generated code.

## 5. Deployment acceptance and remaining submission steps

From a fresh local source snapshot, the four exact services api/mock_ocr/mock_onboarding/nginx built and started with health-gated dependencies, an empty independent SQLite volume and sample seeding enabled. The sample seeded43 cases once. Default mock fault settings were retained. Smoke imported50 rows (43 accepted/7 rejected), completed35 OCR successes/8 failures, passed both reviews for one case and obtained its real CSV delivery receipt with one provider ingestion. These final-case outcomes are separate from the single-attempt measurements in section2.

nginx -t passed; API and OCR proxy paths returned200; a request above10MiB returned413. A controlled DB unavailability made readiness503 while liveness stayed200. Restart retained86 cases and2 batches without duplicating the seed. The tested runbook covers logs, OCR diagnosis, retry and restore. The unique acceptance project was removed with no owned containers/volumes left; all three pre-existing identity-api containers were preserved. See [result.json](q3_deploy/evidence/q3-live/result.json).

The push/PR workflow runs pytest and Compose build. Both command classes passed locally, but no hosted GitHub Actions run on the eventual published SHA has been observed. Thus V11 local reproducibility is established; its remote CI/submission component remains pending. No public fork, push or email submission is claimed. Before submission, the candidate must complete the sign-off in section4, publish the repository, observe successful CI on its final SHA, and submit the correct repository URL/commit. With another day, review recovery and restore operation with the candidate and rehearse the fault-injection demonstration.

### 2026-11-29 final local recheck

Direct review against all three module requirements found no new blocking implementation issue. Fresh root pytest passed166 tests in37.59s; pip check was clean. Native integration again passed five live checks and eight independent-source checks. A new clean clone of the Q3 commit passed actual Compose build/start/smoke, restart persistence, readiness failure, retention and restore, followed by successful cleanup. Nine combined source gates passed again. This was direct verification, not a new independent reviewer sign-off. See [final-audit-20261129.json](q3_deploy/evidence/final-audit-20261129.json).

The CI workflow and local handoff are prepared. Publication to the intended owner fork requires explicit owner authorization; no fork, push, hosted run or email is claimed by this local record. Runtime/config/test source remains unchanged; the handoff commit only adds verification records and documentation.

### 2026-11-30 reliability fixes

Three review probes exposed fault boundaries outside the previous166-test suite. Permanent SQLite errors now propagate after one attempt; only BUSY/LOCKED retry known results locally. Application-owned threaded DB operations keep connections in their owning threads, defer cancellation until submitted work finishes, retain queue wakeups and drain all outstanding request/worker DB calls before shutdown. Worker exceptions/unexpected exits are observed promptly; stopped/cancellation-draining executors make readiness and process/export/retry unavailable503 while liveness remains200. A permanent fault requires operator repair and API restart; durable exports retain their saved bytes/key.

A fresh independent review reproduced two additional cancellation/shutdown gaps; four failure-first regressions covered the single fix pass. Final verification passed184 tests on both Windows and Linux, with18 new reliability regressions, five real-process checks/eight crosschecks per platform, actual Compose startup/smoke/backup/restore and nine combined source gates. The lock-contention20ms timer probe improved from1159.9ms to31.7ms in one controlled observation; this is not a production latency benchmark. The schema/dependencies stayed unchanged. See [acceptance.json](q3_deploy/evidence/reliability-fixes/acceptance.json) for source identity, logs and operator boundaries. Hosted CI and owner sign-off remain separate.


### 2026-11-30 authenticated review and delivery follow-up

The current source `7528dab5e71dedeaf7fe4714b80dafd0bb36f7ee` adds fail-closed staff mapping, officer/supervisor permissions and different-person review keyed by stable ID. State and append-only events commit together, including protection from SQLite conflict replacement. Known case document IDs/current credentials are rejected in notes/correlation IDs; untrusted denial-log IDs are generated by the server. This is a targeted privacy boundary, not general DLP or privileged-admin tamper resistance.

Schema v2 requires an explicit v1 upgrade. Stop/drain both writers, capture the final validated v1 state, retain an independent rollback copy plus old application/image/configuration, then migrate and restore. A prior online snapshot is insufficient for cutover. Existing history gaps remain explicit and cannot invent a first reviewer.

One independent review found one Critical and five Important issues; the cleanup observation was regraded Important to meet the promised always-cleanup behavior. A single failure-first fix pass addressed them and an additional untrusted-correlation log boundary. All242 tests passed on Windows3.13 and Linux3.10/3.13; each platform also passed five real-process checks/eight independent crosschecks and75 persisted review events. Final clean Compose verified default-fault smoke, retention, restore, final-commit cutover and cleanup. Actual nginx proves OCR loses Authorization while API retains it. The workflow passed actionlint1.7.12; negative shell probes prove a smoke exit37 propagates and log failure does not skip teardown.

See [acceptance.json](q3_deploy/evidence/audit-handoff/acceptance.json). The workflow now includes both Python versions, real SIGKILL and Compose smoke; hosted CI on the eventual published final SHA remains unobserved pending explicit public-publication authorization. Candidate sign-off and email are still pending. Earlier166/184-test sections are historical records.
