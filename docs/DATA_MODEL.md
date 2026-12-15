# Conceptual data model
Provisional, refine via ADR before implementing migrations. B01 in BUSINESS_RULES.md remains open until the integrated board demonstration. #36/#89 may implement synthetic, reversible migrations and tests now: independent effective-dated membership type and honorary award history, explicit unconfirmed policy mode, support both exclusive-type and additive-award interpretations. No hardcoded choice, no automatic double exemption or production data migration before board decision and final policy/migration review. #36 owns membership schema and versioned type invariants, #89 owns admin policy UI and integration. #61 owns shared provider-neutral finance schema before #94/#54. See MODULE_CONTRACTS.md.

| Entity | Relationships / invariants |
|---|---|
| User, Role, Invitation | custom User from first migration; roles many-to-many; fixed Permission catalog, editable Role/RolePermission, RoleAssignment, DirectPermissionGrant with scope/validity and audit; invitation token hashed, expiring, single-use |
| Member | optional unique User link; stable unique member number; contact data; archive status |
| Membership, Application | member 1:n membership history; configurable MembershipType rows seeded ORDINARY/PASSIVE/HONORARY, versioned policy plus separate effective-dated HonoraryMembership/Award capability with award date and optional resolution reference; final exclusive-type vs additive-award policy unresolved B01; both synthetic paths supported, effective date ranges non-overlapping, independent of status; application pending/approved/rejected; unique approved member link |
| ColonyCount | unique annual report per member + reporting year; append-only ColonyCountRevision (count >= 0, reporting date, author, reason); current revision pointer; missing report != zero |
| MembershipFee, Receivable | member, period, amount EUR, due date; source uniquely identifies liability |
| Campaign, Product, CampaignProduct | campaign visibility, ordering/payment windows, price mode, units, quantity limits |
| Order, OrderItem | member/campaign; immutable item name/unit/price/quantity snapshot after confirmation; total calculated server-side |
| Payment, Allocation, Refund | provider and provider IDs unique; amounts/currency; allocate to receivables; refunds reference capture |
| WebhookEvent | provider event ID unique; verification/result, timestamps, retry metadata; minimize retained payload |
| Event, EventRegistration | visibility public/member/board; capacity; unique registration per event/member |
| Page, Article, Media, Document, DocumentVersion | publication and ACL; protected files via authorized endpoint |
| Notification, EmailDelivery | outbox deduplication key; status, retry, template version |
| AuditEvent | actor, action, target, time, reason, minimal redacted changes; append-only access |
| PublicProfilePreference, PublicFieldGrant | member opt-in defaults false, explicit allowlisted fields, revision/withdrawal timestamps; no private address or financial data in public projection |
| ClubOffice, OfficeAssignment | configurable office titles, member, valid-from/to; office assignment does not inherently grant access |
| EquipmentType, EquipmentAsset | category/model and individual inventory number, condition, accessories, availability/maintenance/retirement |
| Reservation, Loan, LoanEvent | asset, member, requested/confirmed interval, due date, actual issue/return, condition, actor; overlap and active-loan exclusion, append-only event history |

All timestamps UTC, display Europe/Berlin. Money exact Decimal or integer cents, EUR initially. DB constraints, transactional transitions with row locking where relevant. Member deletion/anonymization cannot destroy required financial records; retention policy governs. Avoid cascading deletion of booked orders/payments.

## Annual membership fees
FeeRecipient; FeeItem (stable key, label, active, purpose); FeeSchedule (year, version, status, reporting date, deadlines, sources, approval); FeeRate (item, schedule, annual cents and/or cents per colony, applicability/option group); AssociationFeeGroup and effective-dated MemberFeeGroup; MemberFeeOption (year, choice, evidence); FeeAssessment (member/year, revision, status, due date, unique base assessment); FeeAssessmentLine (immutable tariff, recipient, group, colony revision/count, unit rate, quantity and amount snapshot); FeeAdjustment (reason, author, linked prior line, signed delta); FeeRemittance (recipient/year, liability vs paid, evidence). Use Receivable/Payment/Allocation for collection. Historical tariff and assessment versions remain immutable after approval; missing count distinct from zero; no duplicate base assessment or adjustment.

| Entity | Membership type configuration |
|---|---|
| MembershipType | stable unique key, editable display name, description, active/retired; no deletion if referenced |
| MembershipTypeVersion | type FK, effective date interval, approval, local_fee_exempt, colony_reporting_required, voting_eligible, collective_orders_eligible, equipment_loans_eligible (nullable pending policy), optional default association group; non-overlapping approved intervals |
| Membership | references configurable type; effective-dated membership periods; type version selected at relevant date |

Seed honorary local_fee_exempt=true; ordinary/passive=false (passive 12 EUR still draft pending confirmation). Other flags unresolved unless confirmed. FeeAssessmentLine records policy version and exemption reason; 0 cents explicit, never missing. Default association group is a proposal, not proof of eligibility. No permissions or public visibility derived from type name.

## Implemented authorization foundation (#25, ADR-0009)
Role (stable PK, editable case-insensitively unique name, description, active), RolePermission (fixed code), RoleAssignment and DirectPermissionGrant (User FK, optional exact resource/ID pair, validity interval, revocation timestamp). No implicit role from office, membership type or technical superuser. Catalog lives in accounts.permissions; explicit read-only accounts.policy checks trusted membership, MFA, object and ownership facts; no HTTP entrypoints or assignment services in #25. Audited/delegated writes and role templates follow #85, session/MFA #27, membership adapter #39, full negative endpoint tests #29.

MFA #27: User.mfa_epoch, one MFADevice per user (encrypted seed, last accepted timecode), MFARecoveryCode (unique digest, used_at). No default devices or recovery codes. Session epoch changes invalidate other sessions, and factor replacement invalidates old codes. No plaintext credential retained in permanent storage.

Invitation #28: normalized email, unique token_digest, created_at/expires_at, revoked_at, accepted_at, protected optional accepted_user. Partial case-insensitive uniqueness of open invitations; acceptance timestamp/user pair and validity constraints. Accepted invitation records are email-possession evidence only for their exact address; no Member or Role creation. See ADR-0012.

Role administration #85: Role.office_hint and stable optional template_key; RoleControl singleton lock/one-time initialization; RoleAdministration explicit recovery/manage/assign and delegable code envelope, revocation; RoleAuditEvent actor/target/role/action/details/time. Six empty editable templates (five office templates plus MEMBER, no office hint), no initial grants. Local-only guarded writes; see ADR-0013.

Website #31: Document (fixed instance key, independent draft/published pointers), Revision (document, validated JSON payload, author/time, optional restored_from), Publication (revision, actor/time). Immutable by service; no default grants. Theme and page documents are independent; #33 adds typed rich-content and approved media adapters. See ADR-0015.

#33: Document additionally supports scheduled revision/time and archived_at; Publication action/effective_at preserve history; dynamic news document keys generated server-side with audience in revision payload. MediaAsset stable UUID owned by one document/audience, generated private-volume path, re-encoded MIME/dimensions/size, optionaler alt/caption, author/time. Rich content bounded ProseMirror JSON with typed page/news/account references and owned image IDs. No legacy revision rewrite. See ADR-0016.

#33 Review: Document.publication_version protects publication/archive transitions independently of draft revision. Existing documents start at zero on non-destructive migration; subsequent transitions increment under lock. Publication.cancel_schedule records canceled future revisions. Media copies for an explicitly confirmed audience change have independent UUIDs; historical content references and files are retained. #166: Theme revisions preserve immutable audit metadata; live identity (name/tagline/logo/favicon/hero) and staged design are physically separated: new theme Revision.payload contains only preset/overrides; ClubIdentitySnapshot (one-to-one revision PK, name, tagline, media map) carries identity. Existing combined historical payloads are immutable and receive matching snapshots via migration 0007. The shared revision pointers intentionally remain the transaction/audit boundary. Identity save/upload creates atomic live and pending revisions as needed; publication_version and draft ID protect both states. Historical theme previews/restores use live identity. Inactive identity media may be explicitly deleted after authorization; active references protected, legacy draft repaired in a new revision, file deleted after commit. Historical theme image IDs need not resolve; current draft/published and all news/page media references remain subject to consistency checks.

#39 owns the explicit configurable default-role assignment rule (stable role ID, not name or membership type), account/member binding, lifecycle provenance and revocation. Keep independent role/direct grants and history distinct; no synthetic grants or implicit access in production. #34 owns migrations 0010/0011 for the download permission and MEMBER template.
