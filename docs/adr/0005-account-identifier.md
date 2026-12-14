# ADR-0005: Account identifier

Status: proposed in #20, subject to review before first migration.

Use a unique, case-insensitive email address as the login identifier and a Django-managed
immutable primary key as the account reference. Normalize email addresses at the application
boundary; PostgreSQL enforces case-insensitive uniqueness. This is a deliberate application
policy, including normalization of the local part. Member records, public profiles, club offices,
membership types and permission grants remain independent. Email verification, address-change
workflow, invitation, MFA, revocation and delegated privileges are EPIC-02 work. Do not expose
admin/login routes or bootstrap a privileged production user in #20.

Database migrations must be generated and checked against the installed Django version before
the first application release. PostgreSQL integration tests in #21 must verify constraints,
case-insensitive lookup and preservation across migrations. No SQLite fallback.
