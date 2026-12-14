# ADR-0001: Modular monolith
Status: proposed
Context: small association, limited budget, agent-assisted development, privacy and payment consistency.
Decision: Django 5.2 LTS + PostgreSQL, server-rendered UI, Compose deployment, explicit domain modules; verify compatible current patch versions before coding.
Consequences: fewer services, transactions across orders/payments, simpler operation; maintain module boundaries and avoid coupling. Alternatives: SPA + separate API, microservices; rejected for MVP operational overhead. Revisit only with measured need.
