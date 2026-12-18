# PayLink — SOLID, Architecture and Design Patterns Audit

**Repository:** janahakeem/PayLink  
**Reviewed branch:** main  
**Reviewed commit:** `218be318fa578669705f289c4aa2c8406296aaf9` (18 December 2026)  
**Scope:** All backend module packages, their public contracts and composition points, ADR-001–003, existing design-pattern catalogue, representative tests and CI results. This is a code/design review, not a formal proof of every business invariant.

## 1. Executive assessment

PayLink implements a **modular monolith with a partly hexagonal/layered internal structure and event-driven background workers**. It uses all five GoF patterns documented in the project, plus publish/subscribe and several supporting architectural patterns. The strongest examples are the payment State implementation, fee strategies, fraud chain, biller adapters and injectable ports.

The architecture is **partially compliant**, not fully hexagonal or fully SOLID. The domain is well isolated in several modules, but some routes and persistence adapters bypass module ownership, and a few declared abstractions do not match the operations actually used. These are refactoring opportunities, not evidence that every affected feature is currently failing.

### Build and verification evidence

| Check | Observed result on reviewed commit |
|---|---|
| GitHub CI lint and tests | Passed — 406 tests; 3 warnings |
| Domain line coverage | 95.69% (required minimum 70%) |
| Application Docker build | Passed |
| Main deployment | Passed |
| Evidence | [GitHub run 50188190871](https://github.com/janahakeem/PayLink/actions/runs/50188190871) |

The results are from the existing GitHub run for the exact reviewed SHA, not a new local full test run. Passing tests support the claimed behavior; they do not establish complete SOLID compliance, race-freedom, or NFR load-test compliance.

## 2. Architecture implemented

### 2.1 Architecture styles

| Style / technique | Status | Evidence and rationale |
|---|---|---|
| Modular Monolith | Implemented, boundary gaps | `app/main.py` mounts the API routers; Accounts & Wallet, Fraud, Catalog, Integration, Payments, Fees, Notifications and Reconciliation have separate packages. One FastAPI API and a shared PostgreSQL schema. |
| Layered Architecture | Partial | Routers, domain/application services, models and SQL stores are separated in Payments, Fees, Notifications and Reconciliation. Catalog routes and SQL-backed wallet/fraud code blend layers. |
| Hexagonal / Ports & Adapters | Partial | Payment ports in `app/payments/domain/ports.py`; biller adapter protocol; repository/storage interfaces and injected fake implementations. Some domain packages still import infrastructure. |
| Event-driven architecture | Implemented | `app/messaging/domain/events.py`, `app/messaging/rabbitmq.py`; `payment.finished` and `reconciliation.requested` consumers; separate workers in `compose.yaml`. |
| Single database with logical ownership | Chosen, partially enforced | ADR-003 assigns tables to modules, and migrations provide foreign keys. Several writers still cross ownership boundaries (findings A1–A4). |
| Dependency Injection / Composition Root | Implemented | FastAPI `Depends` and `app/common/deps.py`, `app/payments/deps.py`; worker builders select concrete adapters. Dependencies injected into domain services for testing. |

**Not microservices:** Workers run in separate processes/containers, but they share the same repository, database and core code. The core modules communicate through local calls rather than independent service APIs. This is consistent with the selected architecture.

### 2.2 Main interaction flow

```mermaid
flowchart TD
    Client --> API["FastAPI routers"]
    API --> Pay["Payment application service"]
    Pay --> Wallet["Wallet and fraud ports"]
    Pay --> Fees["Fee strategy"]
    Pay --> Gateway["Biller gateway"]
    Gateway --> Adapters["Protocol adapters"]
    Pay --> Bus["RabbitMQ event bus"]
    Bus --> Notify["Notification worker"]
    Bus --> Recon["Reconciliation worker"]
```

The diagram shows the intended logical dependencies. Some of the actual HTTP/persistence code crosses the boundaries, as described in section 5.

### 2.3 Module organization

| Module | Main responsibility | Main building blocks |
|---|---|---|
| Accounts & Wallet | Account registration/verification, ledger and holds | `AccountService`, `WalletService` |
| Fraud Checks | Validate and block risky payments | `FraudRule`, `SqlFraudCheckService` |
| Biller Catalog | Manage billers, services, required fields and limits | `app/billers/router.py`, `models.py` |
| Biller Integration | External protocol translation and routing | `BillerAdapter`, `BillerAdapterFactory`, `RoutingBillerGateway` |
| Payment Processing | Idempotency, lifecycle, recovery, callbacks and refunds | `PaymentService`, `PayBillService`, `RecoveryService`, `BillerCallbackService`, `RefundService` |
| Fees & Commissions | Determine fees, promotions and commission | `FeeCalculator`, strategies, `CommissionPayoutService` |
| Notifications | Deliver events via channels and retry | `NotificationEventHandler`, `NotificationDispatcher` |
| Reconciliation | Compare settlement files, reports, resolve unknowns | `ReconciliationService`, `SqlPaymentReader`, `SqlUnknownPaymentResolver` |

## 3. SOLID principles

| Principle | Status | Positive evidence | Limitation or violation |
|---|---|---|---|
| **S — Single Responsibility** | Partial | Independent fee formulas, payment states, fraud rules and biller adapters each handle one concern. Notification dispatch and event consumption are separate. | Catalog and Payments routers combine HTTP, application orchestration, business validation, storage and audit logic. Wallet and account services contain SQL as well as business rules. |
| **O — Open/Closed** | Mostly applied | Register new biller adapter builders; add fraud rules or fee strategies without rewriting payment algorithms. | Production biller factory registers built-ins explicitly and Docker defaults are code-based. Fee factory, SQL mapping, API fee types and database constraint must change for a genuinely new fee type. Explicit composition registration is acceptable; core logic should not change. |
| **L — Liskov Substitution** | Partial | AquaCo, ElectroCo, TopUpNet and injected fakes implement the same adapter shape; fee strategies share calculate behavior; terminal State objects consistently reject disallowed events. | Legacy BillerPort send/query lacks biller identity while a multi-adapter gateway requires it. Dynamic fallbacks mean satisfying the annotated port does not ensure all production behavior. No evidence that every adapter violates LSP. |
| **I — Interface Segregation** | Mostly applied | FeeQuoter, FraudChecker, PaymentNotifier, CommissionWallet, RefundWallet, EventPublisher, PaymentReader and NotificationProvider are narrow Protocols. | IdempotencyStore mixes reservation, lifecycle persistence and recovery operations; BillerAdapter includes inquiry for non-inquiry billers. The latter is acceptable because unsupported inquiry has an explicit unverified result, but separate capability contracts would be useful if more billers differ. |
| **D — Dependency Inversion** | Partial | PaymentService accepts WalletPort, BillerPort, IdempotencyStore, FraudChecker and a clock; notifications/reconciliation inject ports. | Payment code uses undeclared methods via hasattr; account/wallet and SQL fraud implementations live in domain packages and depend directly on SQLAlchemy. Concrete wiring belongs at boundaries; the pure domain should not depend on SQL infrastructure. |

### 3.1 Examples explaining the principles

- **SRP:** `PercentageFeeStrategy.calculate()` computes one fee formula; it does not perform payment persistence, promotion lookup or notifications. By contrast, `create_biller()` in the catalog router creates ORM rows, validates relationships, builds audit data, commits and maps HTTP errors.
- **OCP:** `BillerAdapterFactory.register()` accepts a builder. A new protocol implementation can be routed without adding biller-specific branches to PaymentService. A new fee algorithm is harder to add because the allowed fee types are repeated beyond the strategy class.
- **LSP:** A caller can use any fee strategy's `calculate(amount)` with the same expected Decimal result. A gateway supporting multiple billers cannot safely implement the legacy `send(payment_ref, bill_reference, amount)` operation without extra context; its fallback deliberately raises when there are multiple adapters.
- **ISP:** `RefundWallet.credit()` and `CommissionWallet.credit()` expose only the operation those workflows need rather than forcing them to depend on the entire WalletService.
- **DIP:** Tests inject FakeWallet and FakeBiller into PaymentService. Switching protocols or substituting a test double requires no SQL or HTTP in the core payment algorithm. The contract should nevertheless declare all methods that callers use.

## 4. Design patterns actually used

### 4.1 Core patterns

| Pattern / category | Where implemented | Participants and benefit | Passing test evidence |
|---|---|---|---|
| **State** / Behavioral | `app/payments/domain/states.py` (PaymentState and eight state subclasses); `lifecycle.py` (transition, state_for) | Current state object handles allowed events and rejects other events. Protects final states and prevents direct UNKNOWN-to-REFUNDED. | `tests/payments/test_payment_states.py`, `test_payment_lifecycle.py` |
| **Strategy** / Behavioral | `app/fees/domain/strategies.py`, `fee_calculator.py` | FixedFeeStrategy, PercentageFeeStrategy and TieredFeeStrategy implement calculate(amount); FeeCalculator dispatches based on configured rule. Promotion stays separate; calculation uses Decimal. | `tests/fees/test_fixed_fee.py`, `test_percentage_fee.py`, `test_tiered_fee.py` |
| **Factory (Simple Factory / registry factory)** / Creational | `app/fees/domain/factory.py` (build_strategy); `app/biller_integration/domain/factory.py` (BillerAdapterFactory) | Builds concrete fee strategies and protocol adapters from config; keeps creation decisions out of payment orchestration. Registry supports extension. This is not necessarily GoF Factory Method or Abstract Factory. | `tests/fees/test_fee_config.py`, `tests/biller_integration/test_adapters.py` |
| **Adapter** / Structural | `app/biller_integration/adapters/{electroco,aquaco,topupnet}.py`; `domain/ports.py`; `app/payments/adapters/notifier.py` | Translates REST/JSON, SOAP XML and async REST to BillerCallResult/InquiryResult; notifier converts payment outcome to event bus messages. | `tests/biller_integration/test_adapters.py`, `test_adapter_safety.py`, `tests/notifications/test_event_driven_notifications.py` |
| **Chain of Responsibility** / Behavioral | `app/fraud/domain/chain.py`, `rules.py`, `service.py` | FraudRule.set_next/check delegates through BlockedAccountRule, AmountRangeRule, DailyLimitRule and VelocityRule; rejection stops the chain. | `tests/fraud/test_rules_unit.py::test_chain_order_short_circuits_block_before_amount` |
| **Observer / Publish–Subscribe** / Behavioral and architectural messaging | `app/messaging/domain/events.py`, `rabbitmq.py`, `app/payments/adapters/notifier.py`, worker handlers | InMemoryEventBus directly supports subscriptions; RabbitMQ provides mediated pub/sub between publisher and consumers. Decouples notification and reconciliation from request processing. | `tests/messaging/test_event_bus.py`, `tests/notifications/test_event_driven_notifications.py` |

### 4.2 Supporting patterns and idioms

| Pattern / technique | Evidence | Classification |
|---|---|---|
| Repository / Data Mapper | `SqlIdempotencyStore`, `SqlRefundStore`, `SqlNotificationStore`, `SqlReconciliationReportStore`, SQLAlchemy models | Persistence boundary / enterprise pattern; not GoF. |
| Service Layer | `PayBillService`, `RecoveryService`, `RefundService`, `ReconciliationService`, `WalletService` | Application/domain use-case coordination; not GoF. |
| Gateway / Facade-like routing | `RoutingBillerGateway`, `FeeCalculator` | Simplifies multiple implementations for callers. Gateway is the most precise description. |
| Template Method-like algorithm | `FraudRule.check()` calls subclass `_verify()` and delegates to next rule | Supporting idiom inside the chain, not a separate major pattern claim. |
| Dependency Injection | Constructor arguments and FastAPI Depends in deps.py | Design technique, not GoF. |
| Cached shared resource | `app/common/db.py::get_engine()` with `@lru_cache(maxsize=1)`, reset_engine_cache | Singleton-like within a process; not a strict GoF Singleton, not shared between workers. |
| Idempotency / retry policy | `PaymentService.submit()`, `retry_policy.py`, store unique key | Reliability patterns, not GoF. |

Do not claim MVC, Abstract Factory, CQRS, Saga, Event Sourcing, Decorator, Builder or a strict Singleton just because classes, routers, events or database records exist. The wallet's append-only ledger and payment history are auditing/accounting mechanisms; they do not establish full application Event Sourcing. A transactional outbox is recommended below, not currently implemented.

### 4.3 Member 3 evidence — biller integration change isolation

ElectroCo v2 translates field names, exact integer piasters and HMAC request signing within its adapter. AquaCo uses SOAP XML and TopUpNet accepts asynchronously. The factory loads configuration and the gateway routes to the correct adapter. The passing test `tests/biller_integration/test_adapters.py::test_hard_case_8_adding_new_biller_touches_only_adapter_and_config` registers a test-only GasCo builder, creates a gateway from configuration, runs PaymentService with fake storage/wallet, and verifies the result and remaining balance. This demonstrates extension at the payment-domain boundary.

**Evidence limitation:** That test does not add a production biller to the seeded catalog, fee store and actual Compose stack; it also does not inspect a real git diff. A production extension demonstration and a real `git diff --name-only` are needed before claiming full NFR-4 compliance. In the current structure, registering a production adapter in the Integration composition factory is within the allowed module; configuring catalog/fees through existing admin interfaces should not require editing their code.

## 5. Architectural violations and improvement backlog

Severity is an engineering priority based on the potential effect on integrity, modifiability and testability. **Confirmed** means the static code shows the discrepancy; **risk** means the failure scenario was not reproduced in this audit. No source code was changed.

| ID | Priority / classification | Actual evidence (reviewed code) | Architectural impact | Recommended change |
|---|---|---|---|---|
| A1 | High — confirmed ADR-002/003 violation | `app/payments/callback_store.py`: SqlCallbackStore.record_conflict and apply_resolution insert BillerCallback (Catalog-owned). | Payment Processing writes another module's table; ADR itself records this gap. | Add Catalog-owned callback-receipt port/adapter and retain one transaction for recording receipt and payment resolution. Keep business callback decisions in Payments. |
| A2 | High — confirmed ADR-002 violation | `app/payments/router.py::_verify_callback_secret`, TopUpNetCallbackBody and receive_biller_callback parse protocol fields and authenticate environment secret in Payments. | Adding a biller with different callback format/auth may change Payments; violates integration ownership and NFR-4 intent. | Implement integration callback authenticator/parser registry. Deliver normalized canonical callback to Payment Processing; keep provider secrets in environment. |
| A3 | High — confirmed ADR-003 violation | `app/reconciliation/store.py::SqlUnknownPaymentResolver.resolve` directly sets Payment.status, unknown_since, updated_at; writes AuditLog but does not append PaymentStateChange. | Reconciliation bypasses Payment-owned transition service/history and may leave audit/state history inconsistent. It does use the domain transition function and wallet port, which is good. | Expose a Payment-owned resolution command that validates state, writes history, handles funds and commission once. Reconciliation submits a resolution instruction. |
| A4 | High — confirmed contract gap; concurrency risk | `app/payments/callback_store.py::get_payment_for_update` performs a select without FOR UPDATE, returns snapshot and closes session; BillerCallbackService.process checks duplicate and mutates wallet before apply_resolution acquires a separate row lock and updates. Recovery and reconciliation use separate operations too. | The name overstates locking. Concurrent or conflicting outcomes and process interruption may leave state/ledger coordination gaps. Sequential duplicate tests pass; this audit did not reproduce a race or double charge. | Add a Payment-owned atomic outcome coordination boundary with lock/recheck and receipt uniqueness. Define transaction/unit-of-work strategy across state and wallet effects; add concurrent callbacks and callback-vs-recovery tests. |
| A5 | High — confirmed architecture/contract gap | `app/payments/domain/ports.py::BillerPort` declares send/query returning BillerOutcome; PaymentService._call_biller and RecoveryService._query_biller use hasattr to invoke undeclared send_payment/query_payment returning BillerCallResult. Router inquiry similarly uses hasattr. | DIP, ISP and LSP are undermined by optional production capabilities and inconsistent result contracts. | Define explicit routed payment, status and inquiry ports with required biller code and canonical result; implement gateway and fakes accordingly. Remove legacy fallbacks only after compatibility tests. |
| A6 | High — confirmed state invariant bypass | `app/payments/store.py::save_status` updates status without validating transition, while save_transition validates with the State pattern. _persist_transition dynamically falls back to save_status; list_stale_sent_to_biller is undeclared. | A caller satisfying the declared IdempotencyStore contract can bypass state rules and transition reasons. | Make validated transition operation explicit in a lifecycle port; separate reservation and recovery query interfaces. Remove/guard raw status mutation; test forbidden transitions at persistence boundary. |
| A7 | Medium — confirmed SRP/DIP boundary gap | `app/billers/router.py::create_biller`, update handlers include SQLAlchemy, validation, audit and transaction management; `app/payments/router.py::_resolve_catalog_service` directly reads Catalog models and validates active/min/max. | Catalog rules are spread into another module; no Catalog service/port isolates domain from FastAPI/SQL. | Extract CatalogService with catalog read/management ports, owned SQL store, and application-level catalog validation. Routers handle DTO mapping and HTTP errors only. |
| A8 | Medium — confirmed strict hexagonal gap | `app/accounts_wallet/domain/accounts.py::AccountService`, `service.py::WalletService`, `app/fraud/domain/service.py::SqlFraudCheckService` accept SQLAlchemy Engine and issue direct SQL in domain packages. | Business behavior and persistence implementation are coupled; API consumers still benefit from ports, so this is partial hexagonal compliance rather than a total failure. | Move concrete SQL implementations to infrastructure/adapters; extract pure policies only where independently valuable. Preserve atomic ledger transactions and row locks. |
| A9 | Medium — confirmed ownership inconsistency | `AuditLog` is owned by Accounts & Wallet under ADR-003, but Catalog router, Fee store, Payment stores and Reconciliation store add AuditLog directly. | The ADR's strict ownership rule does not reflect actual auditing policy. Audit is a cross-cutting concern; direct shared writes are an acceptable alternative only if explicitly agreed and documented. | Agree on shared append-only AuditWriter port (session/transaction-aware) or update ADR to explicitly authorize audited shared-table writes; protect immutable history. |
| A10 | Medium — confirmed limited OCP | `app/fees/domain/factory.py::build_strategy` branches on fee type; `app/fees/models.py::FeeRule` has a check constraint for fixed/percentage/tiered and store conversion maps variants. | New algorithm requires changing factory, persisted schema and validation. Changing an existing rate at runtime is supported and is not a violation. | Keep current explicit supported types unless extensibility is required; if needed, centralize registry + validation and intentionally migrate schema. |
| A11 | Medium — confirmed reliability gap; delivery loss/heartbeat risk | `app/payments/adapters/notifier.py::EventPublishingPaymentNotifier.payment_finished` logs and swallows broker failure. `app/messaging/rabbitmq.py::publish` emits persistent messages but does not establish a durable application outbox. `app/notifications/domain/dispatcher.py::deliver` uses blocking sleep (up to 300 seconds in production). | Event publication does not prove delivery after a broker outage; long retries can starve worker heartbeat. ADR intentionally isolates payment success from broker failure, but that is not guaranteed notification delivery. | Add transactional outbox and publisher-confirm/consumer idempotency strategy. Schedule retries without blocking broker heartbeat; test outage and redelivery on production-style delays. |
| A12 | High — acknowledged security architecture gap | ADR-002 records request-body customer identity and X-Actor-Role/X-Actor-Id headers; `app/common/deps.py` role checks accept headers; callback secret check returns True if no secret is configured. | Client-supplied identity is not authentication; local demo configuration must not be considered production-safe. Wallet-owner matching fixes inconsistency, not identity proof. | Agree unified authentication and authorization boundary; fail closed on missing callback secrets outside explicit test/demo mode; prove authorization with integration tests. |

### 5.1 What is not a violation

- Shared PostgreSQL or cross-module **read-only** joins behind a dedicated read adapter are allowed by ADR-003. They are not, by themselves, a breach. Writing a foreign table is different.
- Importing abstractions owned by the consumer is normal in hexagonal architecture; e.g., an integration adapter implementing Payment's outbound port. Importing a payment retry-policy constant from Integration config, however, couples transport configuration to business recovery policy; consider a shared typed configuration contract.
- FastAPI composition roots and worker builders are expected to import concrete classes.
- Branching inside a factory or simple state dispatcher is not inherently a SOLID failure.
- A use-case service coordinating several collaborators does not automatically violate SRP; one coherent use case is a valid responsibility.
- Unsupported TopUpNet inquiry returns an explicit unverified result; the adapter need not fake a verified amount.

## 6. Recommended priority plan

| Order | Refactor | Acceptance evidence |
|---|---|---|
| 1 | Payment-owned outcome command and explicit transition contracts (A3–A6). | Forbidden transitions rejected at persistence boundary; concurrent duplicate/conflicting callbacks and recovery resolve money only once; full history and ledger match. |
| 2 | Member 3: Catalog-owned callback receipt store and Integration-owned normalization/authentication (A1–A2), coordinating with Payments owner. | New callback protocol requires only Integration/config changes; duplicate receipt and state changes are transactionally consistent. |
| 3 | Unified authentication/authorization (A12). | Claimed identities cannot impersonate users, admins or support; protected callbacks reject unauthenticated requests. |
| 4 | Extract Catalog application service and formalize audit boundary (A7/A9). | Router tests still pass; domain tests need no HTTP server; architecture test rejects disallowed foreign writes. |
| 5 | Improve outbox/retry reliability (A11), then selectively separate domain persistence (A8) and extend fee registry if needed (A10). | Broker outage does not lose events; retries do not block heartbeat; domain coverage remains above 70%. |

For each refactor: use a separate branch, write regression tests first, preserve public API behavior and exact Decimal money semantics, and rerun CI including Docker. Add automated dependency-boundary checks with an explicit list of allowed cross-module imports and intentional exceptions. Do not refactor merely to maximize the number of patterns.

## 7. Final conclusion

**Patterns used:** State, Strategy, Factory (simple/registry), Adapter, Chain of Responsibility, Observer/Publish–Subscribe. Supporting patterns: Repository, Service Layer, Gateway, Dependency Injection, and idempotent retry workflows.

**Architecture used:** Modular Monolith with Ports & Adapters (partially achieved), layered modules, single database with logical ownership, and event-driven Notification and Reconciliation workers.

**SOLID:** Strong in several core abstractions, especially strategies, biller integration, fraud rules and narrow ports. Not fully compliant due to responsibilities mixed in routers, the legacy port contracts and cross-module writes. Prioritize correctness and agreed module boundaries over cosmetic refactoring.

### References within repository

- [ADR-001: Architecture Style](adr/001-architecture-style.md)
- [ADR-002: Inter-Module Communication](adr/002-inter-module-communication.md)
- [ADR-003: Data Ownership and Module Boundaries](adr/003-data-ownership-and-boundaries.md)
- [Existing Design Patterns Catalogue](design-patterns.md)
- [Project Requirements](requirements.md)
- [Reviewed commit](https://github.com/janahakeem/PayLink/commit/218be318fa578669705f289c4aa2c8406296aaf9)
- [Passing CI run](https://github.com/janahakeem/PayLink/actions/runs/50188190871)
