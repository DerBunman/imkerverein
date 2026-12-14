# Conceptual data model
Provisional, refine via ADR before implementing migrations.

| Entity | Relationships / invariants |
|---|---|
| User, Role, Invitation | custom User from first migration; roles many-to-many; invitation token hashed, expiring, single-use |
| Member | optional unique User link; stable unique member number; contact data; archive status |
| Membership, Application | member 1:n membership history; application pending/approved/rejected; unique approved member link |
| ColonyCount | unique member + reporting year, nonnegative count |
| MembershipFee, Receivable | member, period, amount EUR, due date; source uniquely identifies liability |
| Campaign, Product, CampaignProduct | campaign visibility, ordering/payment windows, price mode, units, quantity limits |
| Order, OrderItem | member/campaign; immutable item name/unit/price/quantity snapshot after confirmation; total calculated server-side |
| Payment, Allocation, Refund | provider and provider IDs unique; amounts/currency; allocate to receivables; refunds reference capture |
| WebhookEvent | provider event ID unique; verification/result, timestamps, retry metadata; minimize retained payload |
| Event, EventRegistration | visibility public/member/board; capacity; unique registration per event/member |
| Page, Article, Media, Document, DocumentVersion | publication and ACL; protected files via authorized endpoint |
| Notification, EmailDelivery | outbox deduplication key; status, retry, template version |
| AuditEvent | actor, action, target, time, reason, minimal redacted changes; append-only access |
| Equipment, Reservation | future module; overlap rules and state transitions |

All timestamps UTC, display Europe/Berlin. Money exact Decimal or integer cents, EUR initially. DB constraints, transactional transitions with row locking where relevant. Member deletion/anonymization cannot destroy required financial records; retention policy governs. Avoid cascading deletion of booked orders/payments.
