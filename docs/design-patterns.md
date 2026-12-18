# PayLink Design Patterns Catalogue

This document collects and reviews the five core design patterns applied in PayLink, mapping each pattern to its problem, before/after structure, AI refactoring prompt and critique, and repository location.

## Pattern-to-Repository Mapping

| # | Pattern | Problem Solved | Key Modules & Folders |
| --- | --- | --- | --- |
| 1 | **State** | Enforce the exact payment lifecycle state machine (Section 2.5) and forbid invalid transitions or auto-refunding `UNKNOWN` | `app/payments/domain/states.py`, `app/payments/domain/lifecycle.py`, `tests/payments/test_payment_states.py` |
| 2 | **Strategy** | Encapsulate interchangeable fee formulas (fixed, percentage with minimum, tiered) with exact `Decimal` math | `app/fees/domain/strategies.py`, `app/fees/domain/fee_calculator.py`, `tests/fees/` |
| 3 | **Factory** | Construct fee strategies from dynamic rules and construct protocol-specific biller adapters from configuration (`Hard Case #8`) | `app/fees/domain/factory.py`, `app/biller_integration/domain/factory.py`, `config/billers.json` |
| 4 | **Adapter** | Hide incompatible external biller protocols (REST/JSON v1 & v2, SOAP/XML, Async REST) and notification/broker transports behind uniform ports | `app/biller_integration/adapters/`, `app/payments/adapters/notifier.py`, `app/messaging/rabbitmq.py` |
| 5 | **Chain of Responsibility** | Run ordered, short-circuiting fraud validations (block -> amount -> daily limit -> velocity) before holding wallet funds | `app/fraud/domain/chain.py`, `app/fraud/domain/rules.py`, `app/fraud/domain/service.py` |

---

## 1. State Pattern — Payment Lifecycle (`app/payments/domain/states.py`)

### Problem
Section 2.5 defines 8 payment states (`INITIATED`, `REJECTED`, `FUNDS_HELD`, `SENT_TO_BILLER`, `COMPLETED`, `FAILED`, `UNKNOWN`, `REFUNDED`) and forbids all unlisted transitions—especially transitioning directly from `UNKNOWN` to `REFUNDED` or mutating final states (`COMPLETED`, `REJECTED`, `REFUNDED`). A flat lookup dictionary or large `if/elif` block mixes state rules with orchestration and scales poorly when inspecting per-state behavior.

### Code Before
TRANSITIONS = {
    (PaymentStatus.INITIATED, "funds_ok"): PaymentStatus.FUNDS_HELD,
    (PaymentStatus.INITIATED, "checks_failed"): PaymentStatus.REJECTED,
    (PaymentStatus.FUNDS_HELD, "sent_to_biller"): PaymentStatus.SENT_TO_BILLER,
    (PaymentStatus.SENT_TO_BILLER, "biller_confirmed"): PaymentStatus.COMPLETED,
    (PaymentStatus.SENT_TO_BILLER, "biller_refused"): PaymentStatus.FAILED,
    (PaymentStatus.SENT_TO_BILLER, "timeout"): PaymentStatus.UNKNOWN,
    (PaymentStatus.UNKNOWN, "biller_confirmed"): PaymentStatus.COMPLETED,
    (PaymentStatus.UNKNOWN, "biller_refused"): PaymentStatus.FAILED,
    (PaymentStatus.FAILED, "hold_released"): PaymentStatus.REFUNDED,
}

def transition(current, event):
    try:
        return TRANSITIONS[(current, event)]
    except KeyError:
        raise ValueError(f"Invalid transition: {current} + {event}")

### AI Refactoring Prompt & Answer
- **Prompt (Claude):** *"Refactor `app/payments/domain/lifecycle.py` to apply the GoF State pattern: one class per `PaymentStatus` (`InitiatedState`, `FundsHeldState`, `SentToBillerState`, `UnknownState`, `FailedState`, `CompletedState`, `RejectedState`, `RefundedState`), where the base `PaymentState` rejects every event with `InvalidTransition`, each concrete state overrides only its allowed transitions, and `transition(current, event)` delegates to `state_for(current)`."*
- **AI Answer Summary:** Generated `states.py` with base `PaymentState` and 8 subclasses plus `state_for()`, and updated `lifecycle.py` to map event strings to state methods.

### Critique of AI Answer
- **What was wrong initially:** The first AI draft placed `PaymentStatus` in `lifecycle.py` and imported it from `states.py` while `lifecycle.py` imported `state_for` from `states.py`, causing a circular import (`ImportError` on startup). It also missed `on_sent_to_biller` on `FundsHeldState` in an earlier draft before `SENT_TO_BILLER` was added to the sequence diagram.
- **Fix applied:** Moved `PaymentStatus` and `InvalidTransition` into `app/payments/domain/states.py` (fixed in commit `869a020`) and kept `lifecycle.py` as a thin entry point delegating to `state_for(current)`.

### Final Code (`app/payments/domain/states.py` & `lifecycle.py`)
```python
class SentToBillerState(PaymentState):
    status = PaymentStatus.SENT_TO_BILLER

    def on_biller_confirmed(self):
        return CompletedState()

    def on_biller_refused(self):
        return FailedState()

    def on_timeout(self):
        return UnknownState()

class UnknownState(PaymentState):
    status = PaymentStatus.UNKNOWN

    def on_biller_confirmed(self):
        return CompletedState()

    def on_biller_refused(self):
        return FailedState()
```
`transition(current, event)` resolves `getattr(state_for(current), method)().status`, and `SqlIdempotencyStore.save_transition()` verifies every DB state transition against the same rules.

---

## 2. Strategy Pattern — Fee Calculation (`app/fees/domain/strategies.py`)

### Problem
PayLink supports three distinct fee models in Section 2.6:
- Fixed fee (ElectroCo, AquaCo: 2.50 EGP)
- Percentage fee with minimum floor and half-up rounding (TopUpNet: 1.5%, min 1.00 EGP)
- Tiered fee (NetCo: 2.00 EGP up to 200.00 EGP, 4.00 EGP above)
Plus FR-24 requires admins to reconfigure fee types and values at runtime without redeploying.

### Code Before
def calculate_fee(biller: str, amount: float) -> float:
    if biller == "ElectroCo" or biller == "AquaCo":
        return 2.50
    elif biller == "TopUpNet":
        fee = amount * 0.015
        if fee < 1.00:
            fee = 1.00
        return round(fee, 2)
    elif biller == "NetCo":
        if amount <= 200:
            return 2.00
        return 4.00
    raise ValueError("Unknown biller")

### AI Refactoring Prompt & Answer
- **Prompt:** *"Extract fee calculation in `app/fees/domain/` into the Strategy pattern with `FixedFeeStrategy`, `PercentageFeeStrategy`, and `TieredFeeStrategy`, using `Decimal` and `ROUND_HALF_UP` via `round_money()`, and keep promotion override logic separate in `FeeCalculator`."*
- **AI Answer Summary:** Created `strategies.py` with the three strategy classes implementing `.calculate(amount: Decimal) -> Decimal`, and `FeeCalculator` holding a `rule -> strategy` dictionary.

### Critique of AI Answer
- **What was risky/unnecessary:** Early AI suggestions used `float` or forgot `ROUND_HALF_UP` (e.g., 1.5% of 103.00 EGP = 1.545 must round half-up to 1.55, not banker's rounding 1.54), and mixed promotion date checks inside each strategy class instead of applying promotions before strategy dispatch.
- **Fix applied:** Enforced `ROUND_HALF_UP` in `app/fees/domain/rounding.py` (`round_money`) and kept `Promotion` evaluation in `FeeCalculator.calculate_fee()` (`app/fees/domain/fee_calculator.py`).

### Final Code (`app/fees/domain/strategies.py`)
```python
class PercentageFeeStrategy:
    def __init__(self, rate: Decimal, minimum: Decimal) -> None:
        self._rate = rate
        self._minimum = minimum

    def calculate(self, amount: Decimal) -> Decimal:
        fee = round_money(amount * self._rate)
        return max(fee, self._minimum)
```

---

## 3. Factory Pattern — Fee Rules & Biller Adapters (`app/fees/domain/factory.py`, `app/biller_integration/domain/factory.py`)

### Problem
Both fee rules (loaded from PostgreSQL `fee_rules` or `config/fees.json`) and biller integrations (`config/billers.json`) must instantiate concrete Strategy/Adapter objects dynamically from configuration without scattering `if fee_type == ...` or `if biller == ...` logic in callers (`PayBillService`, `PaymentService`, `SqlFeeConfigStore`). This is essential for FR-24 and Hard Case #8.

### Code Before
# Fees: callers chose and built the strategy themselves (before)
def get_fee(rule, amount):
    if rule.fee_type == "FIXED":
        strategy = FixedFeeStrategy(rule.value)
    elif rule.fee_type == "PERCENTAGE":
        strategy = PercentageFeeStrategy(rule.value, rule.minimum_fee)
    elif rule.fee_type == "TIERED":
        strategy = TieredFeeStrategy(rule.tier_threshold, rule.low_fee, rule.high_fee)
    else:
        raise ValueError("Unknown fee type")
    return strategy.calculate(amount)

# Billers: adapters were created by hand in the caller (before)
def build_gateway():
    return RoutingBillerGateway({
        "electroco": ElectroCoAdapter(base_url="http://electroco-mock:8101"),
        "aquaco": AquaCoAdapter(base_url="http://aquaco-mock:8102"),
        "topupnet": TopUpNetAdapter(base_url="http://topupnet-mock:8103"),
    })

"first AI draft (rejected)":

class BillerAdapterFactory:
    def build_all(self, config):
        adapters = {}
        for entry in config:
            if entry["adapter_key"] == "electroco":
                adapters["electroco"] = ElectroCoAdapter(entry)
            elif entry["adapter_key"] == "aquaco":
                adapters["aquaco"] = AquaCoAdapter(entry)
            elif entry["adapter_key"] == "topupnet":
                adapters["topupnet"] = TopUpNetAdapter(entry)
        return adapters

### AI Refactoring Prompt & Answer
- **Prompt:** *"Create a Factory (`BillerAdapterFactory`) in `app/biller_integration/domain/factory.py` that builds `ElectroCoAdapter`, `AquaCoAdapter`, and `TopUpNetAdapter` from `config/billers.json` keyed by `adapter_key`, and supports registering new adapter builders without modifying existing modules (Hard Case #8)."*
- **AI Answer Summary:** Generated `build_strategy(entry)` in `app/fees/domain/factory.py` and `BillerAdapterFactory` with `.register(adapter_key, builder)` and `.build_all(config)` in `app/biller_integration/domain/factory.py`.

### Critique of AI Answer
- **What was wrong/risky:** An initial hardcoded `if/elif` inside `BillerAdapterFactory.build_all()` meant adding a new biller still required editing the factory file itself.
- **Fix applied:** Used a registry dictionary (`self._builders`) plus `register(adapter_key, builder)`, and raised `UnknownBillerAdapterError` cleanly when an unconfigured `adapter_key` is requested.

### Final Code (`app/biller_integration/domain/factory.py`)
```python
class BillerAdapterFactory:
    def __init__(self) -> None:
        self._builders: dict[str, AdapterBuilder] = {
            "electroco": _build_electroco,
            "aquaco": _build_aquaco,
            "topupnet": _build_topupnet,
        }

    def register(self, adapter_key: str, builder: AdapterBuilder) -> None:
        self._builders[adapter_key.strip().lower()] = builder
```

---

## 4. Adapter Pattern — External Billers & Payment Notifier (`app/biller_integration/adapters/`, `app/payments/adapters/notifier.py`)

### Problem
1. The three external billers use completely incompatible protocols and contracts:
   - **ElectroCo:** REST/JSON (and in Phase 2 v2, fields change to `subscriberMeter`/`transactionRef`, amounts move to `amountPiasters`, and requests require HMAC-SHA256 headers).
   - **AquaCo:** SOAP 1.1 XML over HTTP (`GetWaterBill`, `PayWaterBill`, `<AquaCoError><Code>...</Code></AquaCoError>`).
   - **TopUpNet:** Asynchronous REST/JSON returning `202 accepted` first and posting callbacks later.
2. Payment Processing defines `PaymentNotifier` (`app/payments/domain/ports.py`), while Notifications consumes `DomainEvent` messages over RabbitMQ (`app/messaging/rabbitmq.py`) or `NotificationDispatcher`.

### Code Before
# app/payments/deps.py (before)
from fastapi import HTTPException

def get_biller_port():
    raise HTTPException(
        status_code=503,
        detail="Biller integration is not available yet",
    )

# What PaymentService would have needed without adapters (before)
def pay_bill(biller, ref, amount):
    if biller == "electroco":
        r = httpx.post(ELECTROCO_URL, json={"meter": ref, "amount": float(amount)})
        ok = r.json()["status"] == "paid"
    elif biller == "aquaco":
        xml = f"<PayWaterBill><AccountNumber>{ref}</AccountNumber><PaymentAmount>{amount}</PaymentAmount></PayWaterBill>"
        r = httpx.post(AQUACO_URL, content=xml)
        ok = "<Success>" in r.text
    elif biller == "topupnet":
        r = httpx.post(TOPUPNET_URL, json={"phone": ref, "topupAmount": float(amount)})
        ok = r.json()["status"] == "accepted"
    return ok

### AI Refactoring Prompt & Answer
- **Prompt:** *"Implement one Adapter per biller (`ElectroCoAdapter`, `AquaCoAdapter`, `TopUpNetAdapter`) conforming to `BillerAdapter` (`inquire`, `pay`, `query`), enforcing a 10-second `httpx` timeout and mapping timeouts to `BillerOutcome.TIMEOUT`, AquaCo SOAP faults to `BillerOutcome.REFUSED` with error code/message, and TopUpNet `202 accepted` to `BillerOutcome.ACCEPTED`."*
- **AI Answer Summary:** Produced the three adapter classes and `RoutingBillerGateway` (adapting `BillerAdapter` map to Payment Processing's `BillerPort`), alongside `EventPublishingPaymentNotifier` (adapting `PaymentNotifier` to `EventPublisher`).

### Critique of AI Answer
- **What was wrong/risky:** The initial AI answer returned generic `"refused"` strings without extracting AquaCo's `<AquaCoError><Code>` (breaking Hard Case #3's requirement for a clear SMS reason), and serialized TopUpNet's `topupAmount` as JSON `float` instead of a two-decimal string (`mocks/topupnet/app.py` rejects non-string/float inputs in `require_exact_decimal`).
- **Fix applied:** Added `_extract_fault_reason()` in `AquaCoAdapter` (`f"{code}: {message}"`), formatted `topupAmount` as `f"{amount:.2f}"` string in `TopUpNetAdapter`, and isolated v1 vs. v2 piaster/HMAC signing exclusively inside `ElectroCoAdapter`.

### ElectroCo v2 Change Request

ElectroCo v2 protocol behavior is isolated in `ElectroCoAdapter` and the ElectroCo mock. Biller configuration loads the signing secret and the factory rejects v2 startup without it; AquaCo and TopUpNet adapters keep their existing contracts.

- **Request and response fields:** Inquiries use `subscriberMeter` and read integer `billAmountPiasters`. Payments use `transactionRef`, `subscriberMeter`, and integer `amountPiasters`; the adapter converts between piasters and EGP with `Decimal` arithmetic.
- **Request signing:** Every v2 request, including status queries, includes `X-ElectroCo-Timestamp` and `X-ElectroCo-Signature`. The signature is the lowercase HMAC-SHA256 hex digest of `timestamp + "." + raw_request_body`, keyed by the secret.
- **Secret configuration:** `ELECTROCO_SIGNING_SECRET` is read from the environment, is not stored in checked-in JSON, and is required when the v2 adapter is constructed. The mock verifies the signature.
- **Compatibility and timeout:** The adapter retains the v1 request shape when configured for v1. Requests use the configured biller timeout (10 seconds by default).
- **Verification evidence:** `tests/biller_integration/test_adapters.py` checks piaster conversion, exact v2 fields, signature headers, environment-only secret loading, missing-secret failure, timeout behavior, and the v1 request shape. `tests/mocks/test_electroco.py` covers mock signature rejection and failure-mode handling.

### Final Code (`app/biller_integration/adapters/aquaco.py` & `electroco.py`)
```python
class AquaCoAdapter:
    def pay(self, payment_ref: str, bill_reference: str, amount: Decimal) -> BillerCallResult:
        envelope = _build_soap_envelope(
            "PayWaterBill",
            {"InvoiceNumber": payment_ref, "AccountNumber": bill_reference, "PaymentAmount": f"{amount:.2f}"},
        )
        try:
            response = self._post_soap(envelope)
        except httpx.TimeoutException:
            return BillerCallResult(BillerOutcome.TIMEOUT, "AQUACO_TIMEOUT")
        if response.status_code >= 400:
            code, message = _extract_fault_reason(response.text)
            return BillerCallResult(BillerOutcome.REFUSED, f"{code}: {message}")
        ...
```
```python
def to_piasters(amount: Decimal) -> int:
    return int((amount * PIASTERS_PER_EGP).to_integral_value())


def from_piasters(piasters: int) -> Decimal:
    return (Decimal(piasters) / PIASTERS_PER_EGP).quantize(Decimal("0.01"))
```
```python
    def _sign_headers(self, body_bytes: bytes) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_version == "v2":
            ts = str(self._timestamp_fn())
            message = f"{ts}.".encode("utf-8") + body_bytes
            sig = hmac.new(
                self._signing_secret.encode("utf-8"), message, hashlib.sha256
            ).hexdigest()
            headers["X-ElectroCo-Timestamp"] = ts
            headers["X-ElectroCo-Signature"] = sig
        return headers
```

---

## 5. Chain of Responsibility Pattern — Fraud Checks (`app/fraud/domain/chain.py`, `rules.py`)

### Problem
Before holding funds in a wallet, every payment must pass multiple independent checks in order:
1. Active block check (manual or non-expired velocity block)
2. Single-payment range check (`5.00` to `10,000.00` EGP)
3. Daily limit check (`5,000` Basic / `30,000` Verified in `Africa/Cairo` day, bill amount only)
4. Velocity check (> 5 requests in 60 seconds triggers a 10-minute velocity block)
If an earlier rule rejects, subsequent rules (especially velocity counting/blocking) must not run.

### Code Before
def check_payment(conn, user, amount, now):
    if user.has_active_block(conn, now):
        raise FraudRejection("ACCOUNT_BLOCKED")

    if amount < Decimal("5.00") or amount > Decimal("10000.00"):
        raise FraudRejection("AMOUNT_OUT_OF_RANGE")

    spent_today = conn.execute(DAILY_TOTAL_SQL, {"user": user.id, "day": cairo_day(now)}).scalar()
    limit = Decimal("30000") if user.level == "VERIFIED" else Decimal("5000")
    if spent_today + amount > limit:
        raise FraudRejection("DAILY_LIMIT_EXCEEDED")

    recent = conn.execute(RECENT_COUNT_SQL, {"user": user.id, "since": now - timedelta(seconds=60)}).scalar()
    if recent >= 5:
        conn.execute(INSERT_VELOCITY_BLOCK_SQL, {"user": user.id, "until": now + timedelta(minutes=10)})
        raise FraudRejection("VELOCITY_BLOCK")

### AI Refactoring Prompt & Answer
- **Prompt:** *"Model the fraud checks in `app/fraud/domain/` as a short-circuiting Chain of Responsibility (`FraudRule` with `set_next`, `check`, `_verify(ctx)`) and wire `BlockedAccountRule -> AmountRangeRule -> DailyLimitRule -> VelocityRule` in `build_fraud_chain()`."*
- **AI Answer Summary:** Produced `FraudRule`, `FraudContext`, `FraudRejection` in `chain.py`, four rule classes in `rules.py`, and `SqlFraudCheckService` in `service.py`.

### Critique of AI Answer
- **What was wrong/risky:** An early draft ran the velocity block insert inside `engine.begin()` and raised `FraudRejection` immediately inside the `with` block—which caused SQLAlchemy to **roll back** the velocity `account_blocks` insert and `audit_logs` row!
- **Fix applied:** Caught `FraudRejection` inside `engine.begin()`, persisted the velocity block and `audit_logs` entry, committed the transaction, and re-raised `rejection` outside the `with` block (`app/fraud/domain/service.py` lines 213-260).

### Final Code (`app/fraud/domain/chain.py` & `service.py`)
```python
class FraudRule:
    """One link in a short-circuiting Chain of Responsibility."""

    def __init__(self) -> None:
        self._next: FraudRule | None = None

    def set_next(self, rule: "FraudRule") -> "FraudRule":
        self._next = rule
        return rule

    def check(self, ctx: FraudContext) -> None:
        self._verify(ctx)
        if self._next is not None:
            self._next.check(ctx)

    def _verify(self, ctx: FraudContext) -> None:
        raise NotImplementedError
```
```python
def build_fraud_chain(limits: dict[str, Any] | None = None):
    """Build the approved order: block -> amount -> daily -> velocity."""
    resolved = limits if limits is not None else load_limits_config()
    daily_limits = {
        key: Decimal(str(value))
        for key, value in resolved["daily_limit"].items()
    }
    single = resolved["single_payment"]
    minimum = Decimal(str(single["min"]))
    maximum = Decimal(str(single["max"]))

    blocked = BlockedAccountRule()
    amount = AmountRangeRule(minimum, maximum)
    daily = DailyLimitRule(daily_limits)
    velocity = VelocityRule()
    blocked.set_next(amount).set_next(daily).set_next(velocity)
    return blocked
```
