# Tool usage record

| Tool or source | Use | Files materially influenced |
|---|---|---|
| OpenAI Codex | Requirements analysis, environment setup, implementation coordination, verification and development log | DEVELOPMENT_LOG.md; .gitignore; q1_api/pytest.ini; application and deployment files as recorded in AI_LOG.md |
| Codex coding subagent gpt-6.2-sol | Q1 test-first API implementation; independent review is recorded separately | q1_api/app/; q1_api/tests/; q1_api/README.md |
| OpenAI Codex direct Q2 implementation | Resumed interrupted test-first work, implemented persisted OCR/export/delivery and ran live crash recovery verification | q1_api/app/{integrations,jobs,exports,db,main,batches}.py; q1_api/tests/test_integrations.py; Q2 documentation and evidence |
| OpenAI Codex direct Q3 implementation | Container integration, guarded backup/restore, clean-checkout verification and logs | q3_deploy/; CI workflow; Q3 tests and evidence |
| Codex reviewer gpt-6.2-astra | Read-only final Q3 review; two reproduced data-safety findings led to regression fixes | Snapshot validator and backup publication/retention |
| GitHub connector and configured Git tooling | Verify account and repository metadata for CI handoff; publication separately authorized | Final handoff records |
| OpenAI Codex reliability fixes and gpt-6.2-astra review | Failure-first fixes for worker supervision, permanent SQLite faults and cancellation-safe threaded DB work; one independent review and regression fix pass | q1_api/app/{db,jobs,main}.py; reliability tests; runbook and acceptance records |
| Repository README and mock contracts | Authoritative API, state-machine, retry and submission requirements | Application, tests and deployment configuration |
| Python sqlite3 documentation | Transaction and online backup API reference | Database and backup implementation |
| HTTPX documentation | Explicit network timeout behavior | OCR and delivery clients |
| Docker documentation | Compose readiness dependencies and Linux Docker access | q3_deploy/docker-compose.yml; local environment configuration |

Record AI interactions that influenced design or generated code in [AI_LOG.md](AI_LOG.md).


The 2026-11-30 follow-up used OpenAI Codex for the authenticated audit/schema/config/CI implementation and one completed gpt-6.2-astra read-only review. actionlint1.7.12 was downloaded from its official release and SHA-256 checked for local workflow validation; it is not an application dependency. Real nginx and controlled shell failures verified the credential and CI exit/cleanup boundaries. See the latest AI_LOG entry and audit-handoff acceptance record.
