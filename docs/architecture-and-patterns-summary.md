# PayLink — Architecture Patterns and Design Patterns

**Reviewed version:** `218be318fa578669705f289c4aa2c8406296aaf9` (`main`).

## Revision notes: comparison with the original draft

The original draft correctly identified the main architecture and all six core design/messaging patterns. The following changes make it accurate for the implemented system rather than only the intended design.

| Original claim or omission | Correction |
|---|---|
| Strict data ownership prevents all cross-module table writes. | Strict data ownership is the **chosen policy**, but Payments writes Biller Catalog callback records, and Reconciliation directly updates payment records. Shared audit-table writing also needs a clear ownership agreement. |
| Each module is completely independent of infrastructure. | Ports and adapters isolate much of the payment domain, but Accounts & Wallet and SQL Fraud services use SQLAlchemy inside domain packages, and some routers mix domain and persistence logic. Hexagonal Architecture is partially achieved. |
| All financial operations have strict ACID consistency. | Individual database transactions and row locking protect critical operations. Payment reservation, external biller calls, wallet effects and final state persistence are not one global atomic transaction. |
| Payment processing publishes both payment.finished and reconciliation.requested. | Payment notification adapter publishes payment.finished; the reconciliation API publishes reconciliation.requested through its own publisher. |
| Asynchronous events guarantee reliable delivery and independent scaling. | The design isolates downstream work, but persistence of broker messages alone does not guarantee delivery. A transactional outbox and nonblocking production retry scheduling are not implemented. Separate workers can be evolved independently within the shared deployment/database constraints. |
| State Pattern strictly enforces every possible persistence transition. | The State classes enforce allowed transitions when used. The legacy save_status method and direct reconciliation updates still bypass the full validated persistence path. |
| Administrators can introduce new fee strategies dynamically. | Administrators can select and configure **existing** types/rates at runtime. A genuinely new algorithm requires a new strategy and changes to supported type validation/storage. |
| Protocol changes are always isolated to a single adapter. | ElectroCo v2 changes are localized to Integration/mock/configuration and the common payment logic need not change. Provider-specific callback authentication/parsing is still in the Payments router. |
| Factory means GoF Factory Method or Abstract Factory. | The registry-based biller factory and conditional fee factory are more precisely **Simple/Registry Factory** implementations. |
| Observer and event-driven architecture are separate implementations of the same behavior. | Event-driven architecture is the system-level style; Observer/Publish–Subscribe is the communication pattern that implements this behavior. |
| Other implementation patterns are not mentioned. | Add Repository/Data Mapper, Service Layer, Gateway, Dependency Injection, and Template Method-like behavior in the fraud chain. Identify idempotency and retry as reliability patterns rather than GoF patterns. |
| No explicit SOLID assessment or verification evidence. | Add an honest SOLID summary, reference ADRs and passing tests, and distinguish verified behavior from remaining risks. |

---

## 1. Architecture Patterns Used and Why

PayLink uses a **Modular Monolith with Ports & Adapters (Hexagonal Architecture), a layered structure, and Event-Driven Workers**.

### Modular Monolith with Module Data Ownership

**What we did:** The core synchronous backend — Accounts & Wallet, Fraud Checks, Biller Catalog, Biller Integration, Payment Processing, and Fees & Commissions — runs within a single FastAPI application. Modules are organized into separate packages and share one PostgreSQL database. ADR-003 defines ownership of persistent data and expects modules to perform changes through the owning module's public boundary.

**Why:** Financial operations such as fraud validation, wallet locking, holding funds, reserving idempotency keys, and writing ledger/audit records need reliable transactions and low latency. Keeping the core money path in-process avoids unnecessary network calls and the additional complexity of distributed transactions or a distributed Saga architecture. PostgreSQL transactions, constraints and wallet row locks protect important operations. Logical module boundaries make changes easier to isolate and reduce the risk of uncontrolled data access.

**Current limitation:** Strict data ownership is the target, not fully enforced. The Payment callback store writes Catalog-owned records, and Reconciliation directly updates Payment rows. Some processes span multiple transactions, so the entire payment lifecycle is not a single atomic database transaction. These boundaries should be aligned with ADR-003.

**Evidence:** `app/main.py`, `compose.yaml`, module packages, `app/accounts_wallet/domain/service.py`, and [ADR-001](adr/001-architecture-style.md) / [ADR-003](adr/003-data-ownership-and-boundaries.md).

### Hexagonal Architecture (Ports & Adapters)

**What we did:** The Payment Processing domain defines Python Protocol interfaces for wallet operations, biller calls, fees, fraud validation, notifications and persistence. Concrete adapters are supplied through constructor injection and FastAPI dependencies. Biller Integration similarly defines a unified BillerAdapter contract for incompatible external services.

**Why:** Ports let core payment logic depend on contracts rather than particular databases or HTTP implementations. In-memory test doubles can replace real wallets, repositories or billers in domain tests. This also makes external changes easier to absorb: ElectroCo v2's renamed fields, integer piaster amounts and HMAC request signing are implemented at the integration boundary instead of inside the core payment calculation.

**Current limitation:** The architecture is only partially hexagonal. Some domain packages contain SQLAlchemy-based services; some HTTP routes perform business validation and persistence directly; and a few legacy ports do not declare all the operations their consumers use. Further separation is needed for complete framework independence.

**Evidence:** `app/payments/domain/ports.py`, `app/biller_integration/domain/ports.py`, `app/common/deps.py`, `app/payments/deps.py`, and [ADR-002](adr/002-inter-module-communication.md).

### Layered Architecture

**What we did:** The project organizes code into HTTP routers, domain and application services, persistence models and storage implementations, plus integration adapters. Examples include the PaymentService and SqlIdempotencyStore, fee calculation and SqlFeeConfigStore, and notification domain and notification store.

**Why:** Separating presentation, business orchestration and infrastructure makes individual responsibilities easier to locate, test and maintain. HTTP response formatting need not be repeated inside pure domain algorithms.

**Current limitation:** These layers are not consistently separated across every module, particularly in the Catalog and Payments routers and SQL-backed wallet/fraud services. Layered organization and hexagonal dependency direction are related but not identical.

### Event-Driven Architecture (Pub/Sub Background Workers)

**What we did:** The payment notifier publishes `payment.finished` events. The Reconciliation API can publish `reconciliation.requested`, and the reconciliation handler can emit `reconciliation.completed`. RabbitMQ routes events through an exchange to durable queues. Notification and Reconciliation workers run in separate Docker Compose containers; reconciliation also supports a synchronous execution path.

**Why:** Long-running notification retries — 10 seconds, 60 seconds and 300 seconds in the production profile — and settlement-file processing should not occupy payment API request threads unnecessarily. Separate workers improve failure isolation and allow downstream logic to evolve without changing the main payment algorithm. A notification broker failure is logged without rolling back an already-completed payment.

**Current limitation:** This does not guarantee that every event is delivered after a broker outage. A durable transactional outbox is not implemented, and the blocking retry implementation can interfere with RabbitMQ heartbeats during extended outages. The workers are separate processes, not independently owned database microservices.

**Evidence:** `app/messaging/domain/events.py`, `app/messaging/rabbitmq.py`, `app/payments/adapters/notifier.py`, `app/notifications/worker.py`, `app/reconciliation/domain/events.py`, `app/reconciliation/worker.py`, and `compose.yaml`.

---

## 2. Design Patterns Used and Why

### State Pattern (Payment Lifecycle) — Behavioral

**What we did:** Each of the eight payment states — INITIATED, REJECTED, FUNDS_HELD, SENT_TO_BILLER, COMPLETED, FAILED, UNKNOWN and REFUNDED — is represented by a class inheriting from PaymentState. The base class rejects events by default; concrete classes implement their permitted transitions.

**Why:** This centralizes lifecycle transition rules and makes invalid state changes explicit. For example, UNKNOWN cannot be directly refunded and terminal states reject lifecycle events. The approach is clearer and easier to test than scattering state-dependent conditional branches throughout payment logic.

**Current limitation:** The State Pattern is enforced through the transition function and validated persistence path, but legacy direct status updates must be removed or routed through the same boundary for uniform enforcement.

**Evidence:** `app/payments/domain/states.py`, `lifecycle.py`, `app/payments/store.py`; passing `tests/payments/test_payment_states.py` and `test_payment_lifecycle.py`.

### Strategy Pattern (Fee Calculation) — Behavioral

**What we did:** Fixed, percentage-with-minimum and tiered fee calculations are encapsulated in interchangeable strategy classes. FeeCalculator selects the configured strategy and evaluates promotion overrides separately. Monetary calculations use Decimal; percentage calculations apply half-up rounding and a minimum fee.

**Why:** This removes per-biller formula branching from the fee calculation flow, keeps monetary rounding consistent and supports updating existing fee rules and rates at runtime. Adding a genuinely new fee algorithm requires a new strategy and extending the factory and supported type validation.

**Evidence:** `app/fees/domain/strategies.py`, `fee_calculator.py`, `rounding.py`, and tests under `tests/fees/`.

### Factory Pattern (Biller Adapters & Fee Strategies) — Creational

**What we did:** BillerAdapterFactory uses a registry of builders to construct protocol-specific adapters from configuration. It validates required settings such as ElectroCo v2's signing secret. The fee factory constructs a suitable strategy from configured fee rules. These are registry/simple factories rather than separate GoF Abstract Factories.

**Why:** Callers use contracts without needing to construct specific adapters or fee strategies themselves. A new biller builder can be registered in Integration and configured without adding provider-specific logic to PaymentService. Invalid or unavailable adapter configuration can be isolated from unrelated billers.

**Evidence:** `app/biller_integration/domain/factory.py`, `app/fees/domain/factory.py`, `config/billers.json`; passing `tests/biller_integration/test_adapters.py::test_hard_case_8_adding_new_biller_touches_only_adapter_and_config` and `tests/fees/test_fee_config.py`.

**Verification limitation:** Hard Case 8 demonstrates the extension with an injected test adapter. A complete production extension and real git diff would be needed to establish full NFR-4 change isolation.

### Adapter Pattern (External Billers, Notifier and Message Broker) — Structural

**What we did:** ElectroCo (REST/JSON v1 and signed piaster v2), AquaCo (SOAP-style XML) and TopUpNet (REST/JSON, HTTP 202 Accepted and later callbacks) are represented by separate adapters conforming to BillerAdapter. RoutingBillerGateway routes operations to the appropriate adapter. EventPublishingPaymentNotifier translates payment outcomes into domain events, and RabbitMQEventBus implements the publisher contract for broker transport.

**Why:** Translating heterogeneous formats and outcomes into internal contracts keeps most transport details, error parsing, monetary conversions and request timeouts out of Payment Processing. It allows the core payment algorithm to use the same concepts for different providers.

**Current limitation:** Provider-specific callback authentication and parsing still live in the Payments router. Moving them to Integration's boundary is required for full protocol encapsulation.

**Evidence:** `app/biller_integration/adapters/`, `domain/gateway.py`, `app/payments/adapters/notifier.py`, `app/messaging/rabbitmq.py`; passing adapter, mock and messaging tests.

### Chain of Responsibility (Fraud Checks) — Behavioral

**What we did:** Fraud rules execute in the defined order: Blocked Account → Amount Range → Daily Limit → Velocity Check. FraudContext is a frozen dataclass, and the base FraudRule checks one rule before forwarding to the next. A rejection stops the chain.

**Why:** Early rejection avoids executing later checks unnecessarily. For example, a blocked account or invalid amount should be rejected before the velocity rule is evaluated. Each rule can be maintained and tested independently.

**Evidence:** `app/fraud/domain/chain.py`, `rules.py`, `service.py`; passing `tests/fraud/test_rules_unit.py::test_chain_order_short_circuits_block_before_amount`.

### Observer / Publish–Subscribe (Domain Events) — Behavioral / Messaging

**What we did:** EventPublisher is the abstraction for publishing domain events. InMemoryEventBus supports subscribers for testing; RabbitMQEventBus provides the production broker implementation. Independent event handlers subscribe to the types of messages they handle, such as payment completion and reconciliation requests.

**Why:** The publisher does not need to call notification or reconciliation implementations directly. Consumers can process and evolve their logic separately, subject to the event contract and shared system boundaries. Observer/Publish–Subscribe is the communication pattern supporting Event-Driven Architecture.

**Evidence:** `app/messaging/domain/events.py`, `rabbitmq.py`, `app/notifications/domain/consumer.py`, `app/reconciliation/domain/events.py`; passing `tests/messaging/test_event_bus.py` and `tests/notifications/test_event_driven_notifications.py`.

---

## 3. Additional Supporting Design Patterns and Techniques

These are genuinely present in the project but are not all GoF patterns. They should be distinguished from the six core patterns above.

| Pattern or technique | What we did | Why used / evidence |
|---|---|---|
| Repository / Data Mapper | SQL stores implement persistence operations and map SQLAlchemy records to domain data. | Keeps persistence details behind a storage boundary where that separation is implemented. Examples: SqlIdempotencyStore, SqlRefundStore, SqlNotificationStore, SqlReconciliationReportStore. |
| Service Layer | Application services coordinate use cases and domain rules. | Prevents duplication of business workflows in endpoints. Examples: PayBillService, RefundService, RecoveryService and ReconciliationService. |
| Gateway / Facade-like interface | RoutingBillerGateway exposes routing operations for multiple billers; FeeCalculator offers a simple calculation entry point. | Simplifies interaction with multiple underlying implementations. The gateway classification is more precise for biller routing than claiming a separate formal GoF Facade. |
| Dependency Injection | Constructor injection and FastAPI Depends supply implementations. | Allows production wiring to be replaced by test doubles. Evidence: `app/common/deps.py`, `app/payments/deps.py`. |
| Template Method-like behavior | FraudRule.check defines the check-then-forward skeleton; concrete rules override _verify. | Reuses the control flow while specializing validation. This is a supporting idiom within Chain of Responsibility. |
| Idempotent processing and Retry | Payment reservation/replay, callback deduplication, scheduled recovery and configurable notification retry policies. | Reduce duplicate effects and handle external failures. These are reliability patterns, not additional GoF patterns. |
| Cached shared resource (Singleton-like) | get_engine uses lru_cache(maxsize=1); the default event bus is also cached per process. | Reuses expensive resources without constructing them for every request. It is not a strict GoF Singleton or a deployment-wide single instance. |

Do not describe the system as implementing microservices, Abstract Factory, Saga, CQRS, Event Sourcing, or a transactional outbox unless an implementation of that pattern is identified and verified.

---

## 4. SOLID Principles in PayLink

| Principle | How applied | Assessment / remaining limitation |
|---|---|---|
| SRP — Single Responsibility | Separate fee strategies, payment states, fraud rules and protocol adapters. | Partial: some routers combine HTTP, business, storage and audit concerns. |
| OCP — Open/Closed | Registry factory, fee strategy dispatch and fraud chain extension. | Mostly applied: new production strategies may require changes to supported type mapping, validation or schema; adding biller callback protocols is not fully isolated. |
| LSP — Liskov Substitution | Adapters and fake implementations share contracts; strategies share calculate(amount). | Partial: legacy BillerPort lacks biller identity and a multi-adapter gateway needs that context. |
| ISP — Interface Segregation | Narrow FeeQuoter, FraudChecker, PaymentNotifier, RefundWallet and EventPublisher contracts. | Mostly applied: IdempotencyStore combines several distinct operations; some capabilities are undeclared. |
| DIP — Dependency Inversion | PaymentService receives storage, wallet, biller, fraud and clock abstractions. | Partial: SQL implementations occur within domain packages and payment services use dynamic hasattr fallbacks for undeclared methods. |

---

## 5. Verification and Known Architectural Gaps

At the reviewed commit, [GitHub Actions run 50188190871](https://github.com/janahakeem/PayLink/actions/runs/50188190871) passed **406 tests**, reported **95.69% coverage of domain code**, built the Docker application image successfully, and completed the main deployment.

These results demonstrate working implementations of the selected patterns. They do not establish complete architecture compliance or prove all performance, resilience and concurrency requirements.

Main priorities for refinement:

1. Move callback receipt persistence behind a Catalog-owned port and provider callback authentication/normalization behind the Integration boundary.
2. Require all payment state resolution, including reconciliation, to use a Payment-owned validated transition and history operation.
3. Replace incomplete legacy payment ports and dynamic fallbacks with explicit contracts; test concurrent callback/recovery outcomes.
4. Separate Catalog business rules from HTTP controllers and clarify the shared audit-write policy.
5. Introduce reliable event publication and nonblocking retry scheduling; complete unified user and role authentication.

See [the full SOLID and architecture audit](architecture-solid-audit.md) for all 12 findings, severity, concrete code evidence and recommendations.

**Conclusion:** PayLink implements the selected Modular Monolith, Ports & Adapters and event-driven designs, alongside the six core patterns and supporting techniques. A number of module ownership, interface and infrastructure-separation gaps remain; therefore the project demonstrates these concepts without claiming perfect SOLID or architectural compliance.
