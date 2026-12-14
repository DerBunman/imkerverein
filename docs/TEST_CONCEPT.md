# Test strategy
- Unit: price calculations, quantity/deadline validation, state transitions, permissions, notification deduplication.
- Integration (PostgreSQL): constraints, transaction rollback, concurrent order/capture, CSV dry-run, migration, protected files, outbox retry, provider mocks.
- Security: anonymous/member/other-member/editor/treasurer/board/admin matrix; object IDs, export/feeds/downloads, CSRF, upload, invalid/duplicate/out-of-order webhook, wrong payment amount/currency/merchant.
- Playwright: mobile and desktop public pages, invitation/login/reset, profile, order and checkout Sandbox, admin campaign, event visibility, pickup and export. Accessibility automated plus manual keyboard checks.
- CI: Ruff, tests, Bandit, pip-audit, Gitleaks, image build, Trivy, CycloneDX, E2E. Avoid flaky external calls in required CI; explicit Sandbox suite separately.
- Release gates: board UAT with synthetic members and orders, finance reconciliation signed off, restore successfully demonstrated, no unaccepted critical issues, production config reviewed.

Additional acceptance: ordinary/passive/honorary transitions (including award history, and concurrent honorary status if required by statutes) with non-overlapping validity and historical exports; annual colony reports, zero vs missing, corrections; member-controlled profile visibility per field and cache revocation; editable roles/direct grants and negative delegation/self-elevation tests; equipment reservation concurrency, issue/return/overdue/maintenance, borrower privacy and loan history. Include equipment module in MVP UAT.

Annual fees: test fixed/per-colony/combined tariffs, annual versioning, group eligibility, missing vs zero colony count, optional insurance exclusivity, duplicate run, late entry, corrections and historical snapshot stability; validate gross/net remittance and included district rebate without double charging; deny unauthorized tariff editing, approval, export and adjustment. Test shared payment allocation without double collection.

Test editable membership types, custom type creation, inactive types with retained history, effective dates, unknown flags, unauthorized policy changes, honorary local fee 0 with independent association charges, and no retroactive assessment mutation. Type flags must not bypass RBAC or publish personal data.
