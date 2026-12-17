# ADR-002: Inter-Module Communication

- **Status:** Accepted
- **Date:** 2026-12-16
- **Authors:** Member 2 (Payment Processing) & Member 3 (Biller Catalog & Integration)

## Context

PayLink comprises 8 modules that collaborate across a bill payment's lifecycle:
1. `Payment Processing` orchestrates `Biller Catalog`, `Fees & Commissions`, `Fraud Checks`, `Accounts & Wallet`, `Biller Integration`, and `Notifications`.
2. `Reconciliation` reads payment snapshots and resolves `UNKNOWN` payments via `Accounts & Wallet` and `Fees & Commissions`.
3. `Biller Integration` must handle synchronous REST/SOAP billers and asynchronous TopUpNet callbacks. `Payment Processing` schedules business recovery retries (`1, 5, 15` minutes); `Biller Integration` owns the biller-specific protocol and transport behavior.

We must decide how modules communicate synchronously vs. asynchronously while keeping dependencies clean and testable.

## Options Considered

### Option A: Direct Cross-Module Imports of ORM Models and Concrete Classes
- `PayBillService` imports `WalletService`, `FeeCalculator`, `SqlFraudCheckService`, and `NotificationDispatcher` directly.
- **Pros:** Fewer interface files.
- **Cons:** Tight coupling to SQLAlchemy sessions and concrete implementations; unit testing payment state machine or idempotency requires spinning up PostgreSQL and RabbitMQ; synchronous notification retries stall payment HTTP responses.

### Option B: In-Process `Protocol` Ports (Sync) + RabbitMQ `DomainEvent` Bus (Async) (Chosen)
- **Synchronous boundary (in-process Python `Protocol`s):**
  - `PaymentService` and `PayBillService` depend only on structural `Protocol` interfaces defined in `app/payments/domain/ports.py`: `WalletPort`, `BillerPort`, `FeeQuoter`, `FraudChecker`, `CommissionPayoutPort`, `PaymentNotifier`, and `IdempotencyStore`.
  - `BillerIntegration` exposes `BillerAdapter` (`app/biller_integration/domain/ports.py`) and `RoutingBillerGateway`, wired in `app/payments/deps.py` and `app/common/deps.py`.
- **Asynchronous boundary (Message Broker):**
  - `EventPublishingPaymentNotifier` (`app/payments/adapters/notifier.py`) publishes `payment.finished` events to `RabbitMQEventBus` (`paylink.events` topic exchange), consumed by `app/notifications/worker.py` (`paylink.notifications` queue).
  - `ReconciliationEventPublisher` (`app/reconciliation/domain/events.py`) publishes `reconciliation.requested` events, consumed by `app/reconciliation/worker.py` (`paylink.reconciliation` queue).
  - `InMemoryEventBus` (`app/messaging/domain/events.py`) implements the same `EventPublisher` contract for fast deterministic tests.

### Option C: Internal HTTP Calls Between Every Module
- Each module exposes localhost HTTP endpoints that `Payment Processing` calls via `httpx`.
- **Pros:** Uniform transport.
- **Cons:** Breaks atomicity and low-latency guarantees between fraud checks, wallet holds, and payment state transitions; multiplies network serialization cost per payment.

## Decision

We adopt **Option B**:
1. **Sync money & validation path** uses in-process `Protocol` ports (`app/payments/domain/ports.py`) wired via FastAPI dependencies (`app/common/deps.py`, `app/payments/deps.py`).
2. **Async side effects** (`Notifications`, `Reconciliation`) use `DomainEvent` envelopes published through `EventPublisher` -> `RabbitMQEventBus` (`app/messaging/rabbitmq.py`).
3. **Failure isolation:** Broker publication failures in `EventPublishingPaymentNotifier` are logged and swallowed so they never fail a payment whose money has already been captured or released.
4. **Biller/payment boundary:**
   - `Biller Integration` owns biller-specific protocols, configured request timeouts, transport retry mechanics, callback authentication, and parsing/normalization into a canonical result.
   - `Payment Processing` owns business recovery scheduling, callback idempotency decisions, payment state transitions, and wallet effects. It receives canonical biller outcomes through a public port rather than depending on adapter internals.
   - `Biller Catalog` owns durable callback receipt and duplicate-audit persistence, exposed through a public port. It records receipts but does not decide payment outcomes.

## Known Gap Recorded
- Customer authentication is currently passed via `customer_id` in the request body and `X-Actor-Role` / `X-Actor-Id` headers (`app/common/deps.py`, `app/payments/router.py`) until a unified JWT/session authentication layer is adopted across all endpoints.
- Callback receipt persistence does not yet follow the agreed boundary: `app/payments/callback_store.py` writes the `BillerCallback` model owned by `app/billers/models.py` directly. Aligning that implementation requires a Catalog-owned callback-receipt port; this ADR update does not change module code.

## Consequences
- Domain unit tests run in milliseconds with in-memory fakes (`FakeWallet`, `FakeBiller`, `InMemoryEventBus`).
- Integration tests swap in real `WalletService`, `SqlFraudCheckService`, `SqlIdempotencyStore`, and `TestClient`/HTTP transports against real PostgreSQL and mock biller apps.
- Adding a new notification channel or changing reconciliation triggers does not touch `app/payments/domain/`.
