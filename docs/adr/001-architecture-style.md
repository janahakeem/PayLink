# ADR-001: Architecture Style — Modular Monolith with Event-Driven Workers

- **Status:** Accepted
- **Date:** 2026-12-16
- **Authors:** Member 2 (Payment Processing) & Member 3 (Biller Catalog & Integration)

## Context

PayLink must process bill payments from digital wallets with strict financial correctness (zero double charges, zero negative balances, exact decimal ledger entries, idempotency) while handling slow or failing external billers (10-second timeout, async callbacks) and sustaining 100 payments/second. At the same time, the team consists of 4 developers working across 8 functional areas (Accounts & Wallet, Fraud Checks, Biller Catalog, Biller Integration, Payment Processing, Fees & Commissions, Notifications, and Reconciliation), and Phase 2 explicitly requires:
1. Building a layered/hexagonal modular monolith first.
2. Evolving at least Notifications and Reconciliation to an event-driven or service-based style running in Docker Compose.
3. Absorbing the ElectroCo v2 API change (field renames, piasters, request signing) and adding new billers without modifying unrelated modules.

## Options Considered

### Option A: Traditional Layered Monolith (Shared ORM & Direct Service Calls)
- Controllers call fat services that directly query all tables (`wallets`, `ledger_entries`, `payments`, `notifications`, `reconciliation_reports`) in one shared codebase.
- **Pros:** Minimal boilerplate initially; simple local debugging.
- **Cons:** High coupling across team members; notification retries (`10s`, `60s`, `300s`) or reconciliation batches block API worker threads; difficult to enforce invariants (e.g., ledger-only balance calculation) when any module can mutate any table.

### Option B: Hexagonal Modular Monolith + Event-Driven Async Workers (Chosen)
- Core synchronous payment path (`Accounts & Wallet`, `Fraud Checks`, `Biller Catalog`, `Fees & Commissions`, `Payment Processing`, `Biller Integration`) runs inside one FastAPI application structured as isolated module packages with explicit `domain/` logic and `Protocol` ports/adapters.
- `Notifications` and `Reconciliation` run as independent RabbitMQ consumer workers (`app/notifications/worker.py`, `app/reconciliation/worker.py`) deployed as separate containers in `compose.yaml`, receiving `DomainEvent` messages over `paylink.events`.
- **Pros:** Strong ACID consistency where money moves (wallet hold/capture/release, idempotency reservation, fraud velocity blocks), zero distributed transaction complexity, and full isolation of slow/retry-heavy notification delivery and nightly CSV reconciliation from the API request path.
- **Cons:** Requires maintaining `Protocol` port boundaries and running RabbitMQ alongside PostgreSQL in Docker Compose.

### Option C: Full Microservices (Separate Service & DB per Module)
- Separate FastAPI/HTTP services and databases for Accounts, Wallet, Payments, Fraud, Fees, Billers, Notifications, and Reconciliation.
- **Pros:** Independent deployment and scaling per bounded context.
- **Cons:** Introduces distributed two-phase commit or Saga orchestration overhead between Payment reservation, Fraud checks, and Wallet holds; increases network latency on every payment step; excessive operational complexity for a 4-person team and 100 req/s target.

## Decision

We adopt **Option B: Hexagonal Modular Monolith with Event-Driven Workers for Notifications and Reconciliation**.
- Domain rules live in `app/<module>/domain/` with zero FastAPI/SQLAlchemy dependencies, tested via fast unit tests and measured in CI (`.coveragerc` targets `*/domain/*`).
- External I/O (PostgreSQL stores, HTTP/SOAP biller adapters, RabbitMQ bus) lives behind `Protocol` ports (`WalletPort`, `BillerPort`, `FeeQuoter`, `FraudChecker`, `PaymentNotifier`, `EventPublisher`).
- `app` publishes `payment.finished` and `reconciliation.requested` events to RabbitMQ (`paylink.events` topic exchange); `notifications-worker` and `reconciliation-worker` consume them asynchronously.

---

## One-Page Quality Analysis

### 1. Performance
- **Synchronous payment path:** Keeping Fraud checks, Wallet `FOR UPDATE` holds, Fee calculation, and Payment state recording in-process avoids inter-service HTTP serialization hops. Only one external network call is made per payment (to the target biller, bounded by a strict 10-second timeout).
- **Offloading slow I/O:** Moving Notifications (with `10s / 60s / 300s` retry backoffs) and Reconciliation (large CSV parsing, e.g., 1,000+ rows in NFR-7) to RabbitMQ workers prevents slow SMS/push providers or batch reports from exhausting FastAPI's HTTP worker pool.
- **Bottleneck & mitigation:** Row-level locking (`SELECT ... FOR UPDATE`) on `wallets` serializes concurrent payments *on the same wallet* (Hard Case #4) while allowing payments across distinct wallets to scale horizontally across Uvicorn workers.

### 2. Availability & Resilience
- **Fault containment:** If RabbitMQ or an SMS provider is down (`EventPublishingPaymentNotifier` catches broker exceptions; `NotificationDispatcher` retries 3x and marks `UNDELIVERED`), already-completed or refunded payments are **never** rolled back or blocked (Hard Case #5).
- **Biller isolation:** Each biller adapter in `app/biller_integration/adapters/` has its own `httpx.Client` with a 10-second timeout (`BILLER_TIMEOUT`). An outage or 12-second hang at ElectroCo marks only ElectroCo payments as `UNKNOWN` (with funds safely held for `RecoveryService` retries at 1, 5, and 15 minutes) without affecting AquaCo or TopUpNet throughput (NFR-3).
- **Operational trade-off:** `NotificationDispatcher` uses blocking `time.sleep` inside `pika.BlockingConnection` for `10s/60s/300s` retries in `production` profile, which can exceed RabbitMQ's 60s AMQP heartbeat on sustained outages (documented in `README.md` and `app/notifications/worker.py`).

### 3. Modifiability
- **Protocol & Adapter isolation:** External biller formats (REST/JSON v1 & v2, SOAP XML, Async REST + Callback) are encapsulated behind `BillerAdapter` and `BillerAdapterFactory` (`app/biller_integration/`). Adding a new biller (Hard Case #8) requires only adding an adapter and an entry in `config/billers.json` + Biller Catalog DB, touching zero code in `payments`, `wallet`, `fees`, `fraud`, `notifications`, or `reconciliation`.
- **Change Request proof (ElectroCo v2):** Upgrading ElectroCo to v2 (renaming `meter_number` -> `subscriberMeter`, converting pounds to integer `amountPiasters`, and adding HMAC-SHA256 headers) is isolated exclusively inside `app/biller_integration/adapters/electroco.py` and `config/billers.json`.
- **Evolution readiness:** Because `notifications` and `reconciliation` already communicate strictly through `DomainEvent` schemas (`app/messaging/domain/events.py`), either worker can be extracted into a separate repository or scaled independently without changing `app/payments/`.
