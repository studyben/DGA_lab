# Issue53 S2 — atomic complete-sample publication
Scope: laboratory facade, typed commands/transport, source-aware materialization, source identity and publication evidence migration0036. No UI yet.

Validation: 74 passed in publication/import staging/validation suites (58.09s); expanded publication suite 20 passed (15.21s). Real isolated PostgreSQL17 port18553, no acceptance data. Two explicit red/green review regressions: published-row identity rewrite and canonical equivalent notation. Additional red/green source-basic/removal guards protect original imported evidence; local added tests remain normal editable records. Manual source correction belongs to #59.

Assertions: OPEN/FINALIZE with/without physical receipt; entire selected set rollback on final audit failure; same key concurrency; different batches same source require fresh review then skip; actual commit followed by lost delivery and offline source replay; malformed child cannot be dropped; method drift/target edits invalidate preview; CSRF/current finalization permission; private original download; all three types and multiple tests with adopted selection; partial batch completion; Chicago actual DAILY day versus HISTORICAL; source finalization appears in existing alarm/trend interfaces and withdrawal removes current facts without falsely resolving the alarm.

Independent review_s1 accepted two fixes, no unresolved S2 findings. Primary followup found source remove/basic-edit bypasses, blocked with public-interface regression. An overlapping isolated-test invocation temporarily reset another running fixture and produced stale_validation_claim; discarded that run, reran sequentially: 74 passed. No application workaround added.

No scientific threshold or method compatibility inferred. Synthetic rule only in test database. Pending: UI, broader regressions/migration and aggregate review, hosted feature checks. Current gate/next entry point: S3 implementation after accepted S2 commit.
