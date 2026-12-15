# ADR-0003: Membership independent of login
Status: proposed
Decision: custom Django User from first migration, separate Member and Membership; optional one-to-one link; roles are explicit, admin MFA required.
Consequence: offline members and membership history supported; access rules must distinguish active account and active membership. No public self-assigned roles.

## Amendment (proposed)
Club offices and membership type/status are independent of authentication and permissions. Customizable roles and individual permission grants use a fixed server-side catalog with explicit delegation, scoped access and audit. Ordinary/passive/honorary membership periods retain history. Confirm whether honorary membership is an alternative type or a concurrent honor under the statutes; local club fee waiver confirmed for honorary members only; do not infer association waivers or voting rights. Role labels do not imply rights; privileged access still requires MFA. Public profile opt-in is separate from office assignment.

Membership types are database-managed and versioned, seeded with three types. Use stable keys for seeding only, policy flags for behavior. Manage and approve rights separate from membership type; never use type labels as authorization checks. Unknown flags require explicit resolution before affected workflows.

## Schema-Entscheidung #36 (Implementierungsentwurf)
Member UUID und separate dauerhafte Nummer; Kontaktadresse nicht authentifizierend, Kontoreferenz optional und eindeutig; #39 besitzt den kontrollierten Bindungsdienst. Exakte Historienintervalle [von,bis) unabhängig für Typ, Status und Ehrenauszeichnung; PostgreSQL ExclusionConstraint mit btree_gist statt ausschließlich rennanfälliger Anwendungskontrollen. Unbekannte historische Grenzen nicht in Intervalle umdeuten. Versionierte B01-Entscheidung und Typflags, Seeds ungeprüft; #89 besitzt Freigabe-/Historien-Schreibdienste. Keine automatische Rechte-, Gebühren- oder Kontowirkung. Betrieb muss Extension-Berechtigung nachweisen. Kein Admin-CRUD für diese Modelle bis explizite Fach- und Rechteintegration.
