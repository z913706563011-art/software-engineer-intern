# Development log

Dates and times use Asia/Shanghai. This log records implementation, verification and design decisions as they happened. A check that had not run is not described as passing. Earlier test counts are historical; the latest complete acceptance contains 242 tests.

## 2026-11-27 Environment ready and development started

- Created `feat/identity-verification` in an isolated checkout and retained the existing environment configuration.
- Configured the project Python 3.13.7 virtual environment, SQLite and WSL Docker. Environment diagnostics passed and existing containers were preserved.
- Baseline: `python -m pytest q1_api/ -q`, 1 passed. This test only checked that the original application was importable.
- Chose FastAPI, standard-library SQLite and httpx. Original input fields and OCR fields are stored separately; work and delivery state are durable.
- Planned order: Q1 data/review, Q2 OCR/delivery, Q3 deployment/backup, then cross-source verification, independent review and handoff documentation.
- Each module used failure-first tests, implementation and verification, followed by review and a separate module commit.
- A personal public fork, push, hosted Actions run and email submission remained external delivery steps that had not been performed.

## 2026-11-27 Mock contract measurements

- Used independent ports/processes without changing mock source or existing services. OCR retained default FAIL_RATE=0.20, HANG_RATE=0.10, HANG_SECONDS=600 and seed=42.
- Sent 50 readable-image requests sequentially without retry: 30 successes (60%), 12 HTTP 500 responses (24%) and 8 hangs (16%). Five additional badscan requests all returned 422.
- A 0.5-second diagnostic timeout caught all eight hangs, each matched to mock debug records. The 42 readable requests that responded had p50=1.819ms and p95=22.306ms. This timeout measured behavior; it was not the configured application timeout.
- Proposed connect=2s, read=3s, at most three attempts and 0.5/1s backoff. Non-delayed responses were far below three seconds; application retry/recovery still required real verification.
- Forced onboarding failure: FAIL_RATE=0, LOST_RATE=1, LOST_SECONDS=0.8. After the first 0.2-second timeout, one ingestion already existed. Retrying the same key/file returned deduplicated=true, kept one ingestion and matched SHA-256. This was fault injection, not default-failure-rate measurement.
- All measurement processes exited and original mock source hashes remained unchanged. Full records were retained for delivery evidence.

## 2026-11-27 17:00 Q1 implementation and review

- Implemented CSV upload, per-row validation, batch details/status counts, pagination/filtering, two-stage review, liveness and database readiness.
- The first 18 batch tests failed with missing-endpoint 404 responses, then passed after implementation. Review/readiness tests also ran before implementation; strict calendar dates and exact image-reference preservation received regressions.
- The sample imported 50 rows, accepted 43 and rejected seven. Concurrent review produced one success and one HTTP 409.
- Independent review found the pinned FastAPI/multipart releases required Python 3.11. Retained the measured 3.13 versions and added compatible dependency constraints for 3.10. Dependency resolution succeeded; this was not yet a 3.10 runtime test.
- Preserved original image references without trimming. A regression first reproduced the problem, then confirmed database/API values matched.
- Controller verification: 94 passed in 3.22s, comprising 39 Q1 tests and 55 independent evidence-checker tests. `pip check` found no conflicts.
- The evidence checker could read actual CSV, compare membership/byte digests, and reject missing evidence, malformed input and path escape. Real application evidence still depended on Q2.
- Final review corrections were checked before committing Q1 and starting Q2.

### Q1 module commit

- Independent follow-up confirmed image-reference and dependency-compatibility corrections with no new blocking finding.
- Commit: `2496e35b6b94527c07fabc7631630c5078746cf6`, `feat(q1): implement batch validation and two-stage review`.
- The next work extended the same application with persisted OCR, recovery, immutable exports and onboarding delivery.
- Evidence-checker review found missing empty-reason validation, duplicate counting across mixed identifiers and JSON boolean/number equality gaps. Regressions were added; fixture checks were not presented as real application acceptance.

## 2026-11-27 Q2 resumed after interruption

- Continued the existing branch at the user's request, retaining the Q1 commit and prepared Q3 files without repeating environment setup.
- Only Q2 tests existed at the interruption point. The initial run reproduced 12 failures from missing endpoints, seeding and configuration validation.
- Added integrations.py, jobs.py and exports.py; extended SQLite, lifespan and routes. OCR/delivery jobs are durable and network calls do not hold the SQLite write lock.
- Export creation atomically saves fixed CSV bytes, membership, digest and key before marking cases exported. Delivery state is separate. Timeout/crash/retry reuse the saved file/key.
- The first 12 integration tests passed. Three URL/deadline regressions failed before being fixed, reaching 15 passed; two oversized numeric-response regressions reproduced OverflowError before reaching 17 passed.
- Real-process verification exposed legitimate null OCR fields in failed cases and a checker that could accept two unfinished pending snapshots as recovery. Two failures were reproduced before the evidence checker reached 83 passing tests.
- Full regression: 139 passed in 41.88s, exit0.
- Five real API-plus-two-mock checks passed: clean OCR, forced interruption/recovery, both review stages/rejections, interrupted delivery/recovery, and export deduplication.
- Clean and recovered runs matched all 43 case states/OCR fields. Final results: 36 exported, one rejection at each review stage and five unreadable-image failures. Six invalid review paths returned 409.
- Before and after forced interruption, delivery remained delivering with a NULL receipt. Restart obtained a deduplicated receipt; provider debug retained one ingestion, attempts=2.
- All eight Q2 cross-source checks passed using actual CSV, database membership, digest, receipt and vendor debug. Backup gate V10 remained explicitly deferred to Q3.
- All temporary processes exited. Independent Q2 review preceded the separate module commit.

### Q2 independent review and final acceptance

- Review found no Critical issue and five Important boundaries. Targeted regressions first produced 6 failed/2 passed, followed by one fix pass.
- Known vendor outcomes stay in memory across temporary SQLite locks; only local audit/result persistence retries, without replaying permanent 422 responses or resetting network-attempt budgets.
- Used HTTPX URL parsing, rejected malformed encodings while continuing later cases, and alternated OCR/delivery queues to avoid starvation.
- Expected key/digest/export identity came from pre/post-interruption SQLite captures, rather than the receipt being tested.
- After fixes: 23 Q2 tests passed in 18.56s; the full suite passed145 tests in34.49s, exit0; `pip check` was clean.
- Final real-process run again passed five checks and eight comparisons:36 exported rows, one ingestion, attempts=2, and all owned processes stopped.
- Deferred two nonblocking notes to Q3: move ordinary CSV parsing outside the write transaction and use hard termination in Linux acceptance. The Windows run used taskkill /T /F; Linux hard-crash behavior had not yet been claimed.
- Q2 alone was completed/committed in this iteration. Prepared Q3 files were retained; combined deployment/restore acceptance was still pending.
- Byte comparison before commit found Git line-ending normalization would change evidence CSV digests. Reproduced index/file mismatch, then set evidence CSV to -text and restaged to preserve delivery bytes across checkouts.

## 2026-11-28 Q3 deployment and operations acceptance

- Continued from Q2 commit `380fee64cf130721271c3ea9e0581e713f289413` and retained prepared deployment files. The three existing identity-api containers were untouched.
- Baseline145 tests passed. Nine new restore/CSV-lock regressions failed before being fixed and passing.
- Added restore_db.py/restore.sh. Validate integrity, all application tables/columns and foreign keys before opening the target. Refuse restore while API/nginx run; empty, corrupt, unrelated or incompatible snapshots cannot replace valid data.
- Discover BASE from nginx's actual published port. Keep executable restore behavior in the helper instead of duplicating code in the runbook.
- Moved ordinary CSV validation outside the write transaction while keeping seed import/marker atomic. POSIX real-process acceptance now uses SIGKILL and records the crash method.
- Ran an isolated Compose project, port and volume. Build/smoke/backup/restore were marked complete only after execution.

### Q3 independent review and final acceptance

- Fresh review found two data-safety gaps: extra required columns passed restore validation, and an empty/unrelated source backup could trigger retention. There were no Critical/Minor findings; REFLECTION backup lists also needed updating.
- Five schema mutations first reproduced false acceptance. Backup-helper tests also ran before the fix. Shared validation now checks integrity, canonical schema and references before target writes or backup publication/retention.
- Readiness fault injection exposed harmless identifier quoting after a SQLite rename. A regression accepts that formatting while rejecting changed constraints/defaults/keys/extra triggers. All20 backup/restore tests passed.
- A clean checkout generated local configuration without a development database/venv. Windows reused an external configured interpreter; Linux used a newly built image. Full tests:Windows166 passed in62.16s, Linux166 passed in17.99s, both exit0.
- Clean native integration passed five checks/eight comparisons. Linux SIGKILL acceptance also passed five/eight; both prior Q2 nonblocking notes were addressed.
- Four-service build/up --wait and default-fault smoke passed. Seeded43 cases once; smoke imported50 rows, accepted43/rejected7, finished35 OCR successes/eight failures, then reviewed/exported/delivered one case.
- Verified nginx routing, HTTP413 above10MiB, ready503/health200 during DB failure, and restart preservation of86 cases/two batches.
- Nine online backups retained seven newest files. Separate WAL writes, concurrent backup, unrelated-file preservation and missing-source failure checks passed.
- Running restore was refused. Empty restore preserved87 live cases. Valid restore returned86 matching cases and removed the post-snapshot batch (404). Destructive exercises used only an isolated temporary volume.
- Nine combined gates V01–V08/V10 passed. V09 used actual Compose/nginx/readiness evidence. V11 local reproduction passed; remote CI still required a later published run.
- Owned containers/volumes were removed and the original three containers remained. REFLECTION, TOOLS, AI_LOG and this log were updated before the Q3 module commit.

## 2026-11-29 Q1–Q3 recheck and final handoff preparation

- Reviewed the first three modules before cross-source/CI/submission preparation, without adding a new external API or frontend.
- Compared requirements, code, runbook and existing review evidence directly. No new blocking finding appeared; this was not another independent review.
- Fresh full run:166 passed in37.59s, `pip check` clean. Native API/two mocks passed five checks/eight comparisons; owned processes exited.
- Another clean Q3 checkout generated configuration and passed Compose build/up, default-fault smoke, restart, readiness failure, nine backups/seven-file retention and offline restore.
- Nine combined gates passed. All86 snapshot cases matched after restore; invalid restore left the original DB unchanged; the post-snapshot batch was removed.
- Temporary project cleanup exited0 with no owned containers/volumes left, preserving the original three services.
- The138 tracked files then contained no .env/runtime database/venv/temporary credentials. Common private-key/token-pattern scan found no matches; that was not a claim of exhaustive secret detection.
- Push/PR workflow and intended GitHub identity/fork were identified. Hosted CI was not inferred from local results; publication still required concrete authorization.
- Prepared the recheck report, delivery state, candidate explanation checklist and local email draft. No email was sent.

## 2026-11-30 Three reliability fixes

- Implemented the three reproduced issues on the existing feature branch. This iteration added no review/authentication/schema feature and performed no remote publication.
- Failure-first sequence: permanent-error classification3 failed, then26 passed including Q2; threaded/cancellation6 failed, then32 passed; executor supervision4 failed, then fixed. An admission-time worker-exit race separately failed once before passing.
- Only SQLite BUSY/LOCKED retries, identified by error code or exact compatibility messages. Missing-table/readonly errors and table names containing locked are permanent failures.
- Complete DB operations create/use/close connections in their owning threads. Application-owned tracking drains submitted work before propagating cancellation; queue writes notify in finally so caller disconnect cannot strand durable work.
- Observe worker exceptions/unexpected exits. Readiness and process/export/retry return503 while stopped, cancelling or shutting down; liveness stays200.
- Permanent storage errors stop the executor. The operator repairs/restarts the API; transient locks retry only local writes holding known responses. Export bytes/membership/key remain fixed.
- Fresh review found two additional cancellation/shutdown gaps. Four tests failed before application-scoped operation tracking/draining fixed them. Recovery comments were updated; no second independent review was claimed.
- All18 new reliability regressions passed, covering admission, worker waits, permanent errors, cancellation, shutdown writes and repair/restart.
- Frozen clean-source tests:Windows184 passed in49.66s; Linux184 passed in19.25s, both exit0.
- Each OS passed five real-process checks/eight cross-source comparisons; Compose smoke/restart/nine backups/seven retention/valid-invalid restore and nine combined gates passed again.
- Controlled probe: permanent error attempted once and propagated; stopped worker yielded ready/process503 and health200. A20ms timer ran after31.7ms versus1159.9ms before the fix, a single observation rather than a production benchmark.
- Owned processes/containers/volumes were cleaned, preserving the original three services. This iteration left schema/dependencies unchanged and updated API/recovery/runbook text before its local commit.

## 2026-11-30 Audit and delivery improvements during implementation

- Implemented the approved first four improvements using failure-first verification and one final independent review, on the existing branch without publication.
- Added configured staff credential hashes; missing/invalid mapping stops startup. Business routes require bearer authentication; health/readiness remain public. Officer handles stage1, supervisor handles stage2, and the stable user ID must differ even after token rotation or with both roles.
- Review state and review_events commit together, including UTC time, actor, reason, transition and request ID. Failures do not create success events; legacy history gaps are explicit.
- Schema v2 accepts only explicit migration of a validated v1 source to a new copy. Preserve data/export bytes/keys, refuse target overwrite and do not invent reviewers. Unknown legacy first reviewers cannot proceed directly to stage2.
- Authentication22, migration10, review12 and setup4 tests each failed before implementation and passed afterward. Added rotation/log/vendor-credential checks. The standalone smoke environment-token issue failed once, then all five setup tests passed.
- At this checkpoint, Windows and Linux3.10/3.13 native runs each passed five/eight with75 persisted audit events;235 tests passed. Compose default-fault smoke/restart/nine backups/seven retention/restore/migration were exercised.
- Clean Windows verification exposed a pre-existing test race deleting an active SQLite file (WinError32). Changed its failure injection to a SQLite table rename; the targeted test passed while full verification continued.
- Added a runnable root entry while preserving the exercise, synchronized module/runbook/progress documentation, and extended CI to both Python versions, SIGKILL and actual authenticated Compose smoke with generated local credentials and cleanup.
- Independent review, frozen-source evidence and commits were still being finalized at this checkpoint. Public fork/push, hosted CI and email were not marked passing.

## 2026-11-30 Final audit and delivery acceptance

Source commit `7528dab5e71dedeaf7fe4714b80dafd0bb36f7ee` and frozen snapshot `b5446756e951c03bcf58ac609517698d28aec83b` have identical trees. Windows242/33.34s, Linux3.10 242/18.3s and Linux3.13 242/17.46s passed. Each passed five real hard-crash checks, eight comparisons and75 audit events. Clean Compose/final offline capture/independent rollback copy/valid-invalid restore/cleanup passed.

The single review's one Critical, five Important and regraded cleanup finding were fixed. Seven new regressions and the strengthened denial-log test failed before passing; static CI, failure-propagation and real-nginx probes also ran RED→GREEN. Full242-test suites passed on all three environments with no second independent review. An initial clean-container report incorrectly counted a concurrently finished temporary Linux test container as lost; final isolated verification passed with the three original services running.

Updated entry/progress/permissions/privacy/upgrade/CI documentation and configured ignored local random credentials. Existing databases were not modified automatically. Public publication, hosted CI and email remained unperformed. See `q3_deploy/evidence/audit-handoff/acceptance.json`.

## 2026-11-30 English submission and candidate replay handoff

- The candidate chose to keep delivery local. No public fork/push, hosted CI run or email was performed.
- Preserved the Chinese originals, existing private documents and the pre-translation tracked snapshot outside this repository with SHA-256 checks.
- Translated the remaining three mixed-language documents and user-request excerpts. Earlier commits remain intact; historical results and recorded acceptance bytes were not rewritten.
- Added English local-run and submission instructions, plus private Chinese operating references and an English email draft. The candidate's own rerun, code-understanding sign-off, hosted CI and email remain separate checklist items.
- Documentation preflight verified26 original-reference file hashes plus the snapshot archive, zero Chinese matches in current submitted text/decoded JSON,46 unchanged runtime/test/configuration blobs and44 local document links. All15 PowerShell and five Bash snippets parsed successfully. Dependency consistency and stdlib-only credential setup/idempotency passed. No application tests were rerun for these documentation-only edits; the existing242-test acceptance applies to the unchanged runtime source. The candidate's own replay remains pending.
