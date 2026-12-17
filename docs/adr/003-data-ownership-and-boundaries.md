# ADR-003: Data Ownership and Module Boundaries

- **Status:** Accepted
- **Date:** 2026-12-16
- **Authors:** Member 2 (Payment Processing) & Member 3 (Biller Catalog & Integration)

## Context

PayLink stores relational data in PostgreSQL across more than 10 tables managed by Alembic migrations (`migrations/versions/`). Multiple workflows read or trigger changes across modules (for example, `Payment Processing` triggers `Wallet` holds/captures, `Fees` reads fee rules, `Reconciliation` reads payments and triggers `Wallet` captures/releases). Clear table ownership is required to avoid conflicting writes, balance corruption, or missing audit logs.

## Options Considered

### Option A: Unrestricted Shared Schema
- Any module can `INSERT`/`UPDATE` any table via SQLAlchemy ORM.
- **Pros:** Quick ad-hoc queries.
- **Cons:** Violates ledger-derived balance invariants (balances could be overwritten directly, or ledger entries written without `audit_logs`); reconciliation could mutate `FAILED` payments or bypass state-transition rules.

### Option B: Module-Owned Tables with Explicit Port Contracts (Chosen)
Each module owns write access to its tables and exposes read/write operations only through its public service or port:

| Module | Owned Tables | Key Invariants Enforced |
| --- | --- | --- |
| **Accounts & Wallet** (Member 1) | `users`, `wallets`, `ledger_entries`, `account_blocks`, `audit_logs` | Balances are always `SUM(ledger_entries.amount)`; `audit_logs` is append-only (DB trigger `trg_audit_append_only`); `wallets` row locked `FOR UPDATE` on money moves |
| **Fraud Checks** (Member 1) | Writes `account_blocks` (velocity), reads `payments`/`users` | Short-circuits via Chain of Responsibility before any wallet hold |
| **Biller Catalog** (Member 3) | `billers`, `biller_services`, `biller_required_fields`, `biller_callbacks` | Owns callback receipt and duplicate-audit persistence behind a public port; unique `(biller_id, event_id)` identifies a callback; inactive billers/services reject new inquiries and payments |
| **Biller Integration** (Member 3) | No relational tables | Owns biller protocols, request/transport behavior, callback authentication, and normalization; uses Catalog's port for callback receipt persistence |
| **Payment Processing** (Member 2) | `payments`, `payment_state_history`, `refund_requests` | Unique `(wallet_id, idempotency_key)` prevents payment duplicates; owns business recovery scheduling, callback idempotency decisions, state transitions, and wallet effects; `payments.service_id` links to `biller_services` |
| **Fees & Commissions** (Member 4) | `fee_rules`, `fee_promotions` | Snapshot fee stored on `payments.service_fee` at payment creation; runtime updates audited |
| **Notifications** (Member 4) | `notifications` | Delivery attempts and `UNDELIVERED` status tracked per `(payment_id, channel)` |
| **Reconciliation** (Member 4) | `reconciliation_reports`, `reconciliation_differences`, `reconciliation_resolutions` | File SHA-256 deduplication; resolves only `UNKNOWN` payments via `WalletPort` and `PaymentStatus` transitions |

### Option C: Separate PostgreSQL Database per Module
- **Pros:** Physical schema isolation.
- **Cons:** Eliminates foreign-key integrity (`fk_ledger_payment`, `fk_payments_service`, `biller_callbacks.payment_id`) and atomic single-transaction invariants (e.g., `LedgerEntry` + `AuditLog` in `WalletService`, or `Payment` + `PaymentStateChange`).

## Decision

We adopt **Option B: Single PostgreSQL Database with Strict Module Table Ownership**.
- Only `WalletService` writes to `ledger_entries`; `PaymentService`, `RecoveryService`, `BillerCallbackService`, `RefundService`, and `CommissionPayoutService` interact with money strictly through `WalletPort` / `RefundWallet` / `CommissionWallet`.
- `PaymentService` and `SqlIdempotencyStore` own `payments`, `payment_state_history`, and `refund_requests`.
- `Biller Catalog` owns callback receipt persistence (`biller_callbacks`) and exposes it through a public port. `Biller Integration` authenticates and normalizes biller callbacks; `Payment Processing` decides whether a canonical callback is new or duplicate and applies the payment/ledger outcome.
- `Payment Processing` schedules business recovery; `Biller Integration` owns biller-specific protocol retries and request timeouts. Both must preserve the payment's idempotency and state-transition invariants.
- Cross-module reads needed for reporting or reconciliation (such as `SqlPaymentReader` joining `payments` with `biller_services` and `billers`, or `SqlFraudCheckService` summing daily `payments.amount`) are read-only queries wrapped behind module adapter classes (`PaymentReader`).

## Consequences
- Foreign keys (`fk_payments_service`, `biller_callbacks.payment_id`, `notifications.payment_id`) remain enforceable at the database level.
- 100% of money movements and administrative actions write `audit_logs` atomically within the owning module's transaction.
- Failed-payment refunds (`FAILED -> REFUNDED` via `WalletPort.release_hold`) and FR-27 completed-payment refunds (`RefundRequestRow` + `Wallet.credit("REFUND")` while `Payment.status` stays `COMPLETED`) stay cleanly separated.
- Callback receipt storage remains in Biller Catalog, while callback idempotency and payment effects remain in Payment Processing. The current direct model write from `app/payments/callback_store.py` must be replaced with a Catalog-owned port before that boundary is considered implemented.
