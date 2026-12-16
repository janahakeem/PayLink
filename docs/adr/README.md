# Architecture Decision Records (ADRs)

| ID | Title | Decision | Status | Owners |
| --- | --- | --- | --- | --- |
| [ADR-001](./001-architecture-style.md) | Architecture Style & Quality Analysis | Modular Monolith with Port/Adapter boundaries, evolving Notifications & Reconciliation to RabbitMQ event-driven workers | Accepted | Member 2 & Member 3 |
| [ADR-002](./002-inter-module-communication.md) | Inter-Module Communication | Synchronous Python Protocol ports for money/catalog/biller path; asynchronous `DomainEvent` messages over RabbitMQ for Notifications & Reconciliation | Accepted | Member 2 & Member 3 |
| [ADR-003](./003-data-ownership-and-boundaries.md) | Data Ownership & Module Boundaries | Single PostgreSQL cluster with strict module-owned tables and service/port contracts (no cross-module writes) | Accepted | Member 2 & Member 3 |
