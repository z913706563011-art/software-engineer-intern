# Submission checklist and publication guide

This guide prepares a future submission. The current owner decision is to
keep the project local; public publication, hosted CI and email have not
been performed. Use the original exercise's [submission requirements](README.md#7-submission)
as the authority for the deadline, recipient and required deliverables.

## Content to include

Publish this Git repository with its existing history. The repository root
contains `requirements.txt`, `README.md`, `REFLECTION.md`, `TOOLS.md`,
`AI_LOG.md`, `DEVELOPMENT_LOG.md`, these operating guides, Git configuration
files, `data/`, both unmodified mocks, `q1_api/`, `q2_integration/`,
`q3_deploy/` and `.github/workflows/ci.yml`.

Keep the actual acceptance JSON/CSV/logs in `q3_deploy/evidence/`; the latest
entry is [acceptance.json](q3_deploy/evidence/audit-handoff/acceptance.json).
Its source commit/manifest identifies tested runtime files. Earlier
166/184-test reports are historical records, not the latest result.

Do not add the enclosing workspace's `outputs/` or Chinese-reference
directory, `.venv/`, `.local/`, `.env`, runtime DBs, SQLite WAL/SHM files,
backups, private keys or temporary workspaces. They are not required for
reproduction: readers generate their own staff tokens from `.env.example`.
The reference ZIP is a private backup, not a substitute for Git history.

Current submitted prose is English. Translated user requests are explicitly
labelled in AI_LOG. Earlier historical commits remain intact; do not rewrite
or force-push history merely to translate old versions.

## Final checklist

The following are sign-off tasks for the person submitting. Existing local
evidence supports engineering completion; it does not check these boxes on
the candidate's behalf.

- [ ] Review the final diff and confirm the required layout, filenames and
  Q1/Q2/Q3 module commits remain in history.
- [ ] Personally run `python -m pytest q1_api/ -q` using the configured
  interpreter. The current expected count is242.
- [ ] Run the no-Docker real API/two-mock demonstration in [LOCAL_RUN.md](LOCAL_RUN.md)
  and inspect its success, recovery and deduplicated receipt evidence.
- [ ] Start from a clean checkout, generate local staff credentials and
  run Compose/smoke from `q3_deploy/`. Check both review actors and delivery.
- [ ] Read the backup/retention/restore/upgrade steps in the runbook and
  inspect their recorded acceptance. Rehearse operations if needed using
  an independent test volume.
- [ ] Understand the generated implementation and complete the candidate
  sign-off described in REFLECTION, including cancellation, retry, audit,
  stable export identity and migration boundaries.
- [ ] Check AI_LOG/TOOLS/REFLECTION, English documentation, dependency
  declarations and the absence of local credentials/runtime files.
- [ ] Create a **public fork**, enable its Actions and push the final local
  commit without force-pushing.
- [ ] Confirm the fork's default branch displays the implemented README
  and code, and that its URL is accessible without your signed-in session.
- [ ] Wait for CI on the **exact final SHA**: Python3.10 tests, Python3.13
  tests and integration (real processes plus Compose smoke/proxy check).
- [ ] If any file changes after the passing run, push the new commit and
  wait for that SHA's CI. Do not submit an earlier green SHA by mistake.
- [ ] Put the accessible repository URL, exact successful SHA and CI run
  link into the English email, add your name and send to the specified
  recruiter address before the actual deadline.

## Inspect the local candidate commit

Run in PowerShell at the repository root:

```powershell
git status --short
git log --oneline -12
git diff --check
git ls-files -- .env q3_deploy/.env .local .venv q3_deploy/backups
git rev-parse HEAD
```

`status` should be empty after intended changes are committed. The tracked
local-config/runtime-path query should print nothing. It is a path check,
not an exhaustive secret scanner. Preserve the evidence CSV bytes and do
not replace dependency pins to make an unreviewed local install pass.

## Create the public fork and enable Actions

1. Sign into the intended GitHub account. On the
   [upstream repository](https://github.com/Anthony-Gekko/software-engineer-intern),
   choose **Fork**, select your account and keep the name
   `software-engineer-intern`. Confirm the fork is public. These are the
   standard [GitHub fork steps](https://docs.github.com/en/pull-requests/how-tos/work-with-forks/fork-a-repo).
2. In **your fork**, open **Actions** and enable workflows if prompted.
   Enable Actions before the push below. Fork workflows may need explicit
   enabling; see [GitHub's fork workflow behavior](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflows-in-forked-repositories).
3. The intended owner previously identified for this checkout is
   `z913706563011-art`. Confirm this is your chosen account before using
   the commands. If different, replace the owner in the URL. Do not push
   implementation changes to the original author's repository.

## Push the existing history to your fork

The current `origin` points to the exercise author's repository. Add a
separate remote so the original reference remains available. These commands
are instructions for when you choose to publish; they have not been run.

```powershell
git remote -v
git remote add submission https://github.com/z913706563011-art/software-engineer-intern.git
git remote get-url submission
git fetch submission main
if ($LASTEXITCODE -ne 0) { throw 'Cannot fetch the intended fork main branch' }
git merge-base --is-ancestor submission/main HEAD
if ($LASTEXITCODE -ne 0) { throw 'Fork main has diverged; inspect history before pushing. Do not force-push.' }
git push submission HEAD:main
if ($LASTEXITCODE -ne 0) { throw 'Push failed; do not submit yet' }
git rev-parse HEAD
```

Use `remote add` only once. If `submission` already exists, inspect
`git remote get-url submission` and confirm its destination rather than
adding it again. GitHub documents remote management in
[Managing remote repositories](https://docs.github.com/en/get-started/git-basics/managing-remote-repositories).

This updates your fork's main branch with the local implementation and
preserves module history. If the new fork's default branch is not main,
adjust the branch explicitly before proceeding. If the ancestry check
fails, stop and inspect the differing commits; do not use `--force`,
`--mirror`, a new empty history, or a bulk web file upload to bypass it.

## Verify hosted CI and record the final SHA

Open the fork's Actions tab and select the push-triggered **CI** run.
Confirm its commit matches the full output of `git rev-parse HEAD`.
All matrix test jobs and the integration job must complete successfully;
queued/running/skipped is not a passing result. Inspect failed job logs and
fix the cause locally before pushing a new commit. The integration artifact
contains evidence/logs; local staff credentials are not uploaded.

From a separate new checkout of the fork, repeat the clean-clone setup in
LOCAL_RUN. Generate fresh credentials there; do not copy .env or a database
from the development checkout. The root URL should show the implementation
on the default branch after pushing.

Record the final repository URL, full SHA and successful Actions URL in
your private submission note/email. Do not add the final SHA to a new
committed document after that run solely to label the commit: doing so
creates a different final commit that also needs CI.

## Email

Follow the recipient/deadline from the original invitation; the repository
does not supply a recipient address or prove when your deadline started.
An English email draft is kept privately with the handoff documents.
Replace its placeholders only after your own replay/sign-off and the
successful final-SHA CI run. Sending the email is a separate final action.
