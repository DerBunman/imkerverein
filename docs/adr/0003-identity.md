# ADR-0003: Membership independent of login
Status: proposed
Decision: custom Django User from first migration, separate Member and Membership; optional one-to-one link; roles are explicit, admin MFA required.
Consequence: offline members and membership history supported; access rules must distinguish active account and active membership. No public self-assigned roles.
