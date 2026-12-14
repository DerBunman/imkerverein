# ADR-0003: Membership independent of login
Status: proposed
Decision: custom Django User from first migration, separate Member and Membership; optional one-to-one link; roles are explicit, admin MFA required.
Consequence: offline members and membership history supported; access rules must distinguish active account and active membership. No public self-assigned roles.

## Amendment (proposed)
Club offices and membership type/status are independent of authentication and permissions. Customizable roles and individual permission grants use a fixed server-side catalog with explicit delegation, scoped access and audit. Ordinary/passive membership periods retain history. Role labels do not imply rights; privileged access still requires MFA. Public profile opt-in is separate from office assignment.
