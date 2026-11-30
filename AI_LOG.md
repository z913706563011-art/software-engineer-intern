# AI interaction record

User requests are translated into English below. Private copies of the original Chinese records are retained outside the submitted repository.

## Interaction 1: Requirements and architecture

- Tool: OpenAI Codex.
- User requests (English translations): summarize the work; organize it into layers with steps, technologies and delivery references; provide a complete software-development process.
- Adopted: one FastAPI application, SQLite, separate original/OCR fields, persisted background work, immutable exports with stable delivery identity, independent evidence comparison.
- Affected areas: q1_api/app/, q1_api/tests/, q3_deploy/ and submission documentation.
- Changes: the initial loose layer checklist was expanded with input/API/database/mock/file/receipt comparisons and explicit recovery/retention evidence. Docker Desktop installation was rejected as unnecessary after finding an existing WSL Docker Engine.

## Interaction 2: Environment configuration

- Tool: OpenAI Codex and environment-audit subagent.
- User request (English translation): configure the development environment first.
- Adopted: isolated Windows project venv, repository dependencies, pytest import-path fix, local ignored .env, verified SQLite and WSL Docker.
- Affected files: .gitignore, q1_api/pytest.ini and local ignored environment files.
- Changes: default sandbox DNS and localhost failures were rechecked outside the sandbox. Docker group membership was only changed after the user explicitly approved its near-root privilege impact. Existing user containers were preserved.

## Interaction 3: Test-first implementation and review

- Tools: OpenAI Codex controller and gpt-6.2-sol Q1 implementation subagent.
- User request (English translation): start development according to the plan and keep a development log.
- Adopted work: Q1 import, validation, queries, review state machine and corresponding behavior tests are being developed from the repository specification.
- Affected files: q1_api/app/, q1_api/tests/, q1_api/README.md, DEVELOPMENT_LOG.md.
- Changes and rejected output: recorded as modules pass independent review; unfinished work is not presented as completed.

## Interaction 4: Resume and complete Q2 after usage interruption

- Tool: OpenAI Codex, implementing the approved plan directly; one fresh Q2 reviewer is used after verification.
- User request (English translation): resume after the usage-limit interruption and complete Q2 first.
- Starting point: the interrupted Q2 subagent had written test_integrations.py, while production modules were still absent. Those tests were preserved and first reproduced12 failures.
- Adopted: persisted OCR queue and delivery outbox, immutable CSV snapshots and keys, bounded retry/deadline configuration, validated receipts, atomic sample seeding, and real process-crash evidence.
- Affected files: q1_api/app/{integrations,jobs,exports,db,main,batches}.py; Q2 tests and live acceptance helper; q2_integration/README.md; evidence and development log.
- Changes: added regressions for invalid endpoints, never-returning requests and oversized numeric vendor fields. Real data revealed that failed OCR cases legitimately have null fields; the cross-source checker now preserves that value while rejecting unfinished recovery snapshots. The real delivery trial additionally asserts that the receipt is absent at the moment of the crash.
- Q3 code and pre-existing work were retained, without claiming Q3 completion.
- Fresh Q2 review: five important findings were verified and fixed with failure-first regressions, then23 Q2 tests and145 total tests passed. Known-result persistence, malformed encoded responses, URL parser consistency, queue fairness, and independently captured export identity were the affected boundaries. Two non-blocking operational/test notes are recorded for Q3.

## Interaction 5: Q3 deployment and operations completion

- Tool: OpenAI Codex direct implementation and verification.
- User request (English translation): complete Q3.
- Adopted: existing Compose/health/nginx/backup/smoke preparation; validated offline restore helper; actual custom-port discovery; CSV lock-duration fix and POSIX hard-kill evidence.
- Affected files: q3_deploy/, .github/workflows/ci.yml, q1_api/app/batches.py, operational tests, documentation and development log.
- Changes: reject empty, corrupt or incompatible snapshots before writing the target; run all destructive restore experiments only in a unique test project. Real default-fault and clean-checkout validation are recorded after execution, while remote CI remains a separate external run.

- Fresh final review: gpt-6.2-astra reviewed the Q3 diff read-only. Two verified data-safety findings were fixed in one test-first pass; the remaining finding was the planned REFLECTION update. Canonical shared validation, SQLite rename formatting compatibility and pre-retention backup validation were adopted. Final166-test Windows/Linux suites, clean native integration, Compose acceptance and nine combined crosschecks passed. Remote CI remains unobserved.

## Interaction 6: Review Q1–Q3 and prepare final CI handoff

- User request (English translation): review the first three parts, then complete the next part.
- Tool: OpenAI Codex direct requirements/code/evidence review, shell verification and GitHub metadata tools.
- Adopted: fresh166-test run, native five-check recovery run, a clean-clone full Compose/backup/restore recheck, and nine combined cross-source gates. No production behavior changed.
- Files: final-audit-20261129.json, development/reflection/tooling records and local handoff artifacts.
- Hosted CI and publication remain unobserved until owner authorization and a successful run on the submitted SHA; candidate understanding and email submission are not inferred from AI activity.

## Interaction 7: Fix the three reviewed reliability boundaries

- User request (English translation): fix the three identified issues first.
- OpenAI Codex implemented fault-first regressions, SQLite transient classification, scoped threaded DB calls, cancellation/shutdown draining and worker health/admission supervision. No schema, dependency or export-identity changes.
- One fresh gpt-6.2-astra review reproduced two cancellation/shutdown gaps. A single fix pass first reproduced four failures, then added application-owned operation tracking and cancellation visibility compatible with Python3.10 syntax. Existing recovery semantics remained tested; no second independent review was claimed.
- Final verification:18 new reliability tests,184 total on Windows and Linux, real native crash recovery on both platforms, Compose smoke/backup/restore and nine combined independent-source gates. Operator repair/restart is explicit for permanent faults; hosted CI/publication remains pending.


## Interaction 8: Implement the first four business/delivery improvements

- User request (English translation): implement the first four proposed improvements. OpenAI Codex implemented staff authentication, stable-ID dual review, transactional audit history, explicit v1 snapshot migration/final cutover capture, documentation progress and enhanced CI. Local credentials are random, ignored and never printed.
- One completed read-only gpt-6.2-astra report identified cutover data loss, invalid CI context, masked pipeline failure, proxy credential forwarding, SQLite replacement and sensitive audit text. Cleanup was regraded Important. A single failure-first fix pass plus full242 tests on three environments and real process/Compose checks verified the fixes. An interrupted fallback reviewer was stopped without a report; no second independent review is claimed.
- The author corrected a Windows test's live-file deletion race, documented prototype/privacy limits, assembled final evidence and preserved the feature branch. No public fork/push, hosted CI success, candidate understanding or email submission is inferred from this work.


## Interaction 9: English submission and local replay instructions

- User request (English translation): make submitted materials English, preserve the Chinese originals for private reference, explain how to rerun locally, and prepare the final upload checklist and guide.
- OpenAI Codex translated documentation and added operating/submission instructions. Application behavior, fixtures, export bytes/digests and Git history were retained.
- The candidate's local-only publication choice remains in effect. Instructions for future publication do not represent an executed push, hosted CI success or email submission.
