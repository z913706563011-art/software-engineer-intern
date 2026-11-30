# Authenticated review acceptance — 2026-11-30

`acceptance.json` names the tested source commit and matching frozen tree.
Its source manifest records application, tests, configuration and workflow
blob IDs. Windows3.13, Linux3.10 and Linux3.13 each passed242 tests and a
real-process crash/recovery run. Windows/Linux3.13 retain complete live
bundles, including actual CSV bytes, provider observations and audit events.

`compose/` records the final clean checkout's build, authenticated smoke,
restart, retention, rejected/valid restore and v1 final-capture migration.
`verification/` retains negative and positive CI/proxy/audit probes. Logs
retain their original whitespace; expected failure logs are evidence of
the pre-fix defect, not a failing final run. The first clean-run harness's
overbroad container-preservation comparison was corrected by verifying the
final isolated run with the three original services intact.

The archived Compose/Linux harness copies expect their original location
`.superpowers/sdd/audit-handoff/`; copy them there before rerunning. The
CI failure probe takes a workflow path. The permanent proxy regression is
`bash q3_deploy/scripts/test_proxy_headers.sh` and runs in CI as well.
All test resources are owned and isolated. No credential file or runtime
database is archived. Public publication, hosted Actions and email remain
pending and are not inferred from these local results.
