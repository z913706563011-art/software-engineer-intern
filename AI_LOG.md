# AI interaction record

## Interaction 1: Requirements and architecture

- Tool: OpenAI Codex.
- Prompt excerpts: “帮我总结一下要干的事情”; “给这个项目的活分层 步骤技术 以及每层的交付参考”; “最终给出一整套软件开发流程方案”.
- Adopted: one FastAPI application, SQLite, separate original/OCR fields, persisted background work, immutable exports with stable delivery identity, independent evidence comparison.
- Affected areas: q1_api/app/, q1_api/tests/, q3_deploy/ and submission documentation.
- Changes: the initial loose layer checklist was expanded with input/API/database/mock/file/receipt comparisons and explicit recovery/retention evidence. Docker Desktop installation was rejected as unnecessary after finding an existing WSL Docker Engine.

## Interaction 2: Environment configuration

- Tool: OpenAI Codex and environment-audit subagent.
- Prompt: “首先 先帮我完成环境的配置”.
- Adopted: isolated Windows project venv, repository dependencies, pytest import-path fix, local ignored .env, verified SQLite and WSL Docker.
- Affected files: .gitignore, q1_api/pytest.ini and local ignored environment files.
- Changes: default sandbox DNS and localhost failures were rechecked outside the sandbox. Docker group membership was only changed after the user explicitly approved its near-root privilege impact. Existing user containers were preserved.

## Interaction 3: Test-first implementation and review

- Tools: OpenAI Codex controller and gpt-6.2-sol Q1 implementation subagent.
- Prompt: “ok 按照我们方案 开始进行开发 并记录开发日志”.
- Adopted work: Q1 import, validation, queries, review state machine and corresponding behavior tests are being developed from the repository specification.
- Affected files: q1_api/app/, q1_api/tests/, q1_api/README.md, DEVELOPMENT_LOG.md.
- Changes and rejected output: recorded as modules pass independent review; unfinished work is not presented as completed.
