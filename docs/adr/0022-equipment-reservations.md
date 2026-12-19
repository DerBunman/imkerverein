# ADR-0022: Equipment inventory and reservation scope, eligibility and notices
Status: accepted

## Context

Issue #78 introduces equipment inventory and reservations. Three design
decisions need an explicit record because they constrain security, scope and
notification semantics:

1. How the two operational permission codes map onto object scopes.
2. How loan eligibility is resolved from membership-type policy.
3. How member notifications fall back between durable mail and a manual steward
   task without losing the delivery obligation.

## Decision

### Object scopes

`equipment.inventory.manage` and `equipment.reservation.manage` both use
resource `equipment` and a scope ID that is either an `EquipmentType` UUID or an
`EquipmentAsset` UUID. A grant covers the object it names and, for a type, all
its assets.

- Type creation requires a global `equipment.inventory.manage` grant.
- Asset creation requires a global or type-scoped `equipment.inventory.manage`.
- Type/asset editing follows the matching type/asset scope.
- `equipment.reservation.manage` (global or type/asset scope) additionally
  requires the member object scope (`members.read`/`members.manage`) before any
  borrower identity is exposed or a decision/offline capture is performed.

### Eligibility

`equipment_loans_eligible` is resolved only from an approved, effective
`MembershipTypeVersion` of the member's current membership type. Only an
explicit `True` grants eligibility; `False`, `NULL` and unresolved policies mean
"not eligible". No seeds, automatic grants or changes to existing type flags.
Eligibility is enforced for member self-service **and** offline capture
(equivalent treatment, no bypass).

### Notices

Every decision (confirm/reject, extension approve/reject) creates exactly one
`EquipmentNotice`. If a safe online channel (verified synthetic address) and
queue capacity exist, the notice records the durable outbox mail job
(`mail_event`) and retains its terminal state (`mail_state`); otherwise the same
row is the manual steward task. A member self-cancellation of a confirmed
reservation creates a steward task (`recipient_kind="steward"`). `QueueFull`
never rolls back the domain change.

## Consequences

- Deny-by-default and object scope remain centrally enforced; no new bypass.
  Reservation selection filters through the asset relation so delegated type
  and asset scopes resolve without invalid direct fields. Asset-only inventory
  grants retain their current type on the edit form and cannot create types or
  assets outside scope.
- Confirmed reservations of the same asset never overlap, even concurrently,
  via the GiST exclusion constraint plus the `RoleControl` write lock. Writes
  re-check fresh scope/MFA, object binding, explicit outcome, eligibility,
  status, time rules and the expected revision under that lock. Overdue open
  items may be rejected to clear tasks, but confirmation/extension approval is
  only possible for a future, free, eligible reservation. Pending review rules
  (B06) remain explicitly documented and are not release acceptance.
- The member catalog never exposes another borrower's identity, free status or
  storage location. Availability is bounded SQL projection; only type,
  inventory number, description, accessories, status, max loan duration and
  the next few blocked intervals (plus "more") are shown. Member navigation and
  direct access require an active bound account independent of
  `profile.read_own`.
- Every decision notice is bound to its audit, revision, extension and event
  UUID. Manual tasks only appear when genuinely actionable and reject stale,
  expired-not-yet-closed, wrong-object or already-sent-after-purge evidence.
  The shared outbox delivery fence, `delivery_allowed` and `_cancel_unavailable`
  dispatch gain five new equipment mail kinds; `retain_terminal_history` keeps
  terminal outcomes when the outbox purges metadata. Equipment mail sends the
  final authorization and transport under the same `RoleControl` guard as
  cancellation, closed by the restore fence.
- Equipment audit snapshots store historical type/inventory/member facts and
  authorized access follows current object and member scope. Inventory changes
  are visible in the protected portal with manual offline evidence tasks; no
  mass mail is sent. A typed CMS `equipment:catalog` target resolves only for
  authorized internal/board content and never grants access.
- Rollback guards fail closed on assigned reservation grants or populated
  equipment data. The shared `btree_gist` extension is never dropped by the
  equipment migration reverse.
