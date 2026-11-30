# SDD ledger — plan: the private authenticated-review and delivery implementation plan

Editorial note: the private plan title above was translated for the English submission. Its Chinese original is retained outside the repository; chronological entries below are unchanged.

Base2b01663b558845244d19b3f4616912ee82aceaa1; clean feature clone feat/identity-verification. User approved implementing the previous proposal's first four items. Prior explicit-publication authorization remains pending; no remote write allowed before concrete permission.
Preflight: authPrincipal feeds auditactor; schemaV2 feeds migration and strict backup/restore; auth feeds all HTTP fixtures/smoke/native; docs+CI must use generated local keys. Same source application, no new top-level service.
Ruling: use failclosed config-based bearer identities, two stage roles and same-person check; no user-registration platform — fits requested minimal scope; cost: operational credential rotation is manual.
Ruling: new schema on empty DB; v1 migration only to a new validated copy, legacy history marked missing — protects existing data; cost: operator migration step before deploying v2 on old data.
Ruling: continue existing feature clone; code/tests, docs and CI treated as one cohesive change with meaningful local commits after validation. No upload/email without explicit concrete permission.
Task1 auth:inprogress.
Tasks2–6:pending.
Task1 auth: complete local verification — auth22pass; synthetic fixtures explicitly authenticate. Await cohesive commit after final checks.
Task2 migration: complete local verification — migration/backup/restore30pass; failedfirst10 migration cases preserved. v1 rejects silent startup.
Task3 audit: complete local verification — audit12+auth22pass; fullcompatibility58pass. Tokenrotation/log/vendor checks59pass (supplemental characterization, not claimed RED).
Task4 config/integration: setup4pass including stdlib-only -S; Windows native RED startup failure then GREEN5checks/8crosschecks,75events preserved across forced restart. Full prior suite232pass. Compose and Linux acceptance running.
Task5 docs/CI: inprogress. Enhanced matrix3.10/3.13, nativeSIGKILL and Compose real smoke; root README preserves exercise text and exposes implementation entry.

Task5: complete local verification — final source frozen and clean tested; Windows/Linux3.10/Linux3.13 each242pass, native5/8 per environment, final Compose and offline cutover passed. Hosted CI remains pending explicit publication authorization.
Final review: one completed fresh gpt-6.2-astra report; aborted fallback stopped, no second report or re-review.
Final: fixed cutover source selection — final-offline-capture regression RED→GREEN and actual CLI late-commit/rollback-copy acceptance.
Final: fixed workflow context — actionlint invalid-context RED→exit0 GREEN.
Final: fixed smoke failure propagation and regraded cleanup Important — actual workflow shell probes exit0/cleanupFalse RED→exit37/cleanupTrue GREEN.
Final: fixed proxy credential forwarding — real nginx upstream presenceTrue RED→False GREEN, API stillTrue.
Final: fixed audit replacement and sensitive text — seven new audit/capture failures RED→GREEN, suite242/242 on all3 environments.
Final: fixed unauthenticated correlation logging — existing denial-log regression RED→GREEN, full242 suite green.
Final: Ruling: hosted publication remains pending concrete authorization — automatic approval rejected the exact public destination; cost is unfinished remote CI until permission.
Final: Ruling: author assembles and verifies final evidence/logs after the one review — no second reviewer; cost is no independent sign-off on those final prose records.
Final: Ruling: operator mapping and SQL guards are prototype boundaries, enterprise identity and privileged admin tampering remain outside scope — documented; cost is not production SSO/external immutable audit.
Final: Ruling: preserve original loopback OCR route and strip credentials — maintains exercise contract; cost is local callers can still use the mock route.
Task6: complete local review/fix/evidence contract; no deferred minors. Preserve feature branch; public writes/email remain outside authorization.
