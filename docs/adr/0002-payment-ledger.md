# ADR-0002: Payment reconciliation
Status: proposed
Decision: separate orders, receivables, payment attempts, allocations, refunds and webhook inbox; authoritative capture plus signed webhook and periodic reconciliation. Price snapshots and unique provider IDs. No real money until board approval.
Consequences: reliable audit and retries, more explicit state transitions; simpler boolean paid flag rejected because refunds, disputes and duplicates are not representable.
