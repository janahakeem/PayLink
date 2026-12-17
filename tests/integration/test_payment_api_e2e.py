"""End-to-end PostgreSQL integration tests for Member 2 payment flows & hard cases."""


from concurrent.futures import ThreadPoolExecutor
import socket
import threading
import time

from datetime import datetime, timedelta
from decimal import Decimal
from threading import Event
from uuid import UUID, uuid4
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
import uvicorn

from app.accounts_wallet.domain.service import WalletService
from app.biller_integration.adapters.aquaco import AquaCoAdapter
from app.biller_integration.adapters.electroco import ElectroCoAdapter
from app.biller_integration.adapters.topupnet import TopUpNetAdapter
from app.biller_integration.domain.gateway import RoutingBillerGateway
from app.common.db import reset_engine_cache
from app.common.deps import get_event_publisher
from app.common.domain.clock import CAIRO_TZ
from app.main import app
from app.messaging.domain.events import InMemoryEventBus
from app.payments.deps import get_biller_port
from app.payments.models import Payment, PaymentStateChange
from mocks.aquaco.app import app as aquaco_app
from mocks.topupnet.app import app as topupnet_app

pytestmark = pytest.mark.usefixtures("clean_payments")


def _seed_user_wallet(engine, role="CUSTOMER", available=Decimal("2000.00")):
    user_id = uuid4()
    wallet_id = uuid4()
    tag = uuid4().hex[:18]
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (user_id, full_name, phone_number, national_id, "
                "password_hash, role, verification_level, account_status) "
                "VALUES (:u, 'E2E User', :p, :n, 'hash', :r, 'VERIFIED', 'ACTIVE')"
            ),
            {"u": user_id, "p": tag, "n": tag, "r": role},
        )
        conn.execute(
            text(
                "INSERT INTO wallets (wallet_id, user_id, currency, status) "
                "VALUES (:w, :u, 'EGP', 'ACTIVE')"
            ),
            {"w": wallet_id, "u": user_id},
        )
    if available > Decimal("0"):
        WalletService(engine).credit(
            wallet_id, available, "TOPUP", f"SEED-{uuid4()}"
        )
    return user_id, wallet_id


@pytest.fixture
def api_env(engine, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", engine.url.render_as_string(hide_password=False))
    reset_engine_cache()
    bus = InMemoryEventBus(auto_dispatch=False)
    app.dependency_overrides[get_event_publisher] = lambda: bus
    yield engine, bus
    app.dependency_overrides.clear()
    reset_engine_cache()


def test_hard_case_1_and_full_state_history_with_real_postgres(api_env, session_factory):
    engine, bus = api_env
    customer_id, wallet_id = _seed_user_wallet(engine)
    support_id, _ = _seed_user_wallet(engine, role="SUPPORT", available=Decimal("0"))

    def electroco_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/inquiries":
            return httpx.Response(200, json={"billAmountPiasters": 35000, "status": "FOUND"})
        return httpx.Response(200, json={"status": "CONFIRMED"})

    gateway = RoutingBillerGateway(
        {
            "ELECTROCO": ElectroCoAdapter(
                "http://electroco",
                api_version="v2",
                signing_secret="test-secret",
                client=httpx.Client(transport=httpx.MockTransport(electroco_handler)),
            )
        }
    )
    app.dependency_overrides[get_biller_port] = lambda: gateway
    client = TestClient(app)

    # FR-8 inquiry
    inq = client.post(
        "/api/v1/payments/inquiry",
        json={"biller_code": "ELECTROCO", "bill_reference": "METER-100"},
    )
    assert inq.status_code == 200
    assert Decimal(inq.json()["amount"]) == Decimal("350.00")
    assert Decimal(inq.json()["service_fee"]) == Decimal("2.50")
    assert Decimal(inq.json()["total_amount"]) == Decimal("352.50")
    assert inq.json()["is_verified"] is True

    # Hard Case #1: send identical payment twice
    headers = {"Idempotency-Key": f"idem-hc1-{uuid4()}"}
    body = {
        "wallet_id": str(wallet_id),
        "customer_id": str(customer_id),
        "biller_code": "ELECTROCO",
        "bill_reference": "METER-100",
        "amount": "350.00",
    }
    r1 = client.post("/api/v1/payments", json=body, headers=headers)
    r2 = client.post("/api/v1/payments", json=body, headers=headers)

    assert r1.status_code == 201
    assert r1.json()["status"] == "COMPLETED"
    assert r1.json()["replayed"] is False
    assert r2.status_code == 200
    assert r2.json()["replayed"] is True
    assert r2.json()["payment_id"] == r1.json()["payment_id"]
    assert len(bus.published) == 1

    payment_id = UUID(r1.json()["payment_id"])
    assert WalletService(engine).get_balance(wallet_id) == {
        "available": Decimal("1647.50"),
        "held": Decimal("0.00"),
    }

    with session_factory() as session:
        saved = session.get(Payment, payment_id)
        assert saved.service_id is not None
        changes = (
            session.execute(
                select(PaymentStateChange)
                .where(PaymentStateChange.payment_id == payment_id)
                .order_by(PaymentStateChange.occurred_at)
            )
            .scalars()
            .all()
        )
    assert [(c.from_status, c.to_status) for c in changes] == [
        (None, "INITIATED"),
        ("INITIATED", "FUNDS_HELD"),
        ("FUNDS_HELD", "SENT_TO_BILLER"),
        ("SENT_TO_BILLER", "COMPLETED"),
    ]

    # US-20 full history
    hist = client.get(
        f"/api/v1/payments/{payment_id}/full-history",
        headers={"X-Actor-Role": "SUPPORT", "X-Actor-Id": str(support_id)},
    )
    assert hist.status_code == 200
    assert len(hist.json()["state_history"]) == 4
    assert len(hist.json()["ledger_entries"]) >= 2


def test_hard_case_2_timeout_to_unknown_then_recovery_completes(api_env, session_factory):
    engine, bus = api_env
    customer_id, wallet_id = _seed_user_wallet(engine)
    calls = {"pay": 0, "query": 0}

    def slow_then_ok(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            calls["pay"] += 1
            raise httpx.ReadTimeout("took 12s", request=request)
        calls["query"] += 1
        return httpx.Response(200, json={"status": "CONFIRMED"})

    gateway = RoutingBillerGateway(
        {
            "ELECTROCO": ElectroCoAdapter(
                "http://electroco",
                api_version="v2",
                signing_secret="test-secret",
                client=httpx.Client(transport=httpx.MockTransport(slow_then_ok)),
            )
        }
    )
    app.dependency_overrides[get_biller_port] = lambda: gateway
    client = TestClient(app)

    resp = client.post(
        "/api/v1/payments",
        json={
            "wallet_id": str(wallet_id),
            "customer_id": str(customer_id),
            "biller_code": "ELECTROCO",
            "bill_reference": "METER-SLOW",
            "amount": "350.00",
        },
        headers={"Idempotency-Key": f"idem-hc2-{uuid4()}"},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "UNKNOWN"
    assert "being processed" in (data["message"] or "").lower()
    assert bus.published == []
    assert WalletService(engine).get_balance(wallet_id) == {
        "available": Decimal("1647.50"),
        "held": Decimal("352.50"),
    }

    # Backdate unknown_since by 2 minutes so 1-minute retry is due
    payment_id = UUID(data["payment_id"])
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE payments SET unknown_since = :ts WHERE payment_id = :pid"),
            {"ts": datetime.now(CAIRO_TZ) - timedelta(minutes=2), "pid": payment_id},
        )

    rec = client.post("/api/v1/payments/recovery/run")
    assert rec.status_code == 200
    assert rec.json()["checked"] == 1
    assert calls["pay"] == 1  # Never re-sent payment
    assert calls["query"] == 1
    assert len(bus.published) == 1
    assert bus.published[0].payload["event_type"] == "PAYMENT_COMPLETED"
    assert WalletService(engine).get_balance(wallet_id) == {
        "available": Decimal("1647.50"),
        "held": Decimal("0.00"),
    }


def test_hard_case_3_aquaco_refusal_releases_hold_with_clear_reason(api_env, monkeypatch):
    engine, bus = api_env
    customer_id, wallet_id = _seed_user_wallet(engine)

    async def _no_delay(_: float) -> None:
        return None

    monkeypatch.setattr("mocks.aquaco.app.asyncio.sleep", _no_delay)
    monkeypatch.setenv("AQUACO_BILL_AMOUNT", "200.00")
    monkeypatch.setenv("AQUACO_FAILURE_MODE", "none")

    gateway = RoutingBillerGateway(
        {
            "AQUACO": AquaCoAdapter(
                "http://aquaco/soap",
                client=TestClient(aquaco_app),
            )
        }
    )
    app.dependency_overrides[get_biller_port] = lambda: gateway
    client = TestClient(app)

    resp = client.post(
        "/api/v1/payments",
        json={
            "wallet_id": str(wallet_id),
            "customer_id": str(customer_id),
            "biller_code": "AQUACO",
            "bill_reference": "ACC-55",
            "amount": "250.00",
        },
        headers={"Idempotency-Key": f"idem-hc3-{uuid4()}"},
    )
    assert resp.status_code == 201
    assert resp.json()["status"] == "REFUNDED"
    assert WalletService(engine).get_balance(wallet_id) == {
        "available": Decimal("2000.00"),
        "held": Decimal("0.00"),
    }
    assert len(bus.published) == 1
    assert bus.published[0].payload["event_type"] == "PAYMENT_FAILED"
    assert "AQUA-3001" in bus.published[0].payload["reason"]


def test_hard_case_6_topupnet_async_and_duplicate_callback_e2e(api_env, monkeypatch):
    engine, bus = api_env
    customer_id, wallet_id = _seed_user_wallet(engine)
    callbacks = []
    callbacks_received = threading.Event()
    callbacks_lock = threading.Lock()

    async def post_callback_to_paylink(callback_url, payload):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://paylink.test",
        ) as callback_client:
            response = await callback_client.post(
                urlsplit(callback_url).path, json=payload
            )
            response.raise_for_status()
            with callbacks_lock:
                callbacks.append(response.json())
                if len(callbacks) == 2:
                    callbacks_received.set()

    monkeypatch.setattr(
        "mocks.topupnet.app._post_callback", post_callback_to_paylink
    )
    monkeypatch.setenv("TOPUPNET_FAILURE_MODE", "none")
    monkeypatch.setenv("TOPUPNET_CALLBACK_DELAY_SECONDS", "0.2")
    monkeypatch.setenv("TOPUPNET_DUPLICATE_CALLBACK", "true")
    monkeypatch.delenv("TOPUPNET_CALLBACK_SECRET", raising=False)
    monkeypatch.delenv("BILLER_CALLBACK_SECRET", raising=False)

    mock_socket = socket.socket()
    mock_socket.bind(("127.0.0.1", 0))
    mock_socket.listen()
    mock_port = mock_socket.getsockname()[1]
    mock_server = uvicorn.Server(
        uvicorn.Config(topupnet_app, log_level="error", lifespan="off")
    )
    mock_thread = threading.Thread(
        target=mock_server.run,
        kwargs={"sockets": [mock_socket]},
        daemon=True,
    )
    mock_thread.start()
    server_deadline = time.monotonic() + 5
    while not mock_server.started and time.monotonic() < server_deadline:
        time.sleep(0.01)
    if not mock_server.started:
        mock_server.should_exit = True
        mock_thread.join(timeout=5)
        raise AssertionError("TopUpNet mock server did not start")

    gateway = RoutingBillerGateway(
        {
            "TOPUPNET": TopUpNetAdapter(
                f"http://127.0.0.1:{mock_port}",
                callback_url="http://app:8000/api/v1/payments/callbacks/TOPUPNET",
            )
        }
    )
    app.dependency_overrides[get_biller_port] = lambda: gateway
    client = TestClient(app)

    try:
        resp = client.post(
            "/api/v1/payments",
            json={
                "wallet_id": str(wallet_id),
                "customer_id": str(customer_id),
                "biller_code": "TOPUPNET",
                "bill_reference": "01000000001",
                "amount": "100.00",
            },
            headers={"Idempotency-Key": f"idem-hc6-{uuid4()}"},
        )
        both_callbacks_received = callbacks_received.wait(timeout=5)
    finally:
        mock_server.should_exit = True
        mock_thread.join(timeout=5)

    assert not mock_thread.is_alive(), "TopUpNet mock server did not stop"
    assert both_callbacks_received, "TopUpNet did not send both callbacks"

    assert resp.status_code == 201
    assert resp.json()["status"] in {"SENT_TO_BILLER", "COMPLETED"}
    payment_id = resp.json()["payment_id"]
    assert [callback["status"] for callback in callbacks] == [
        "PROCESSED",
        "DUPLICATE_IGNORED",
    ]
    assert callbacks[0]["payment_id"] == callbacks[1]["payment_id"] == payment_id
    assert len(bus.published) == 1
    assert WalletService(engine).get_balance(wallet_id) == {
        "available": Decimal("1898.50"),
        "held": Decimal("0.00"),
    }
    payment_ref = f"PAY-{payment_id}"
    with engine.connect() as conn:
        payment_status = conn.execute(
            text("SELECT status FROM payments WHERE payment_id = :payment_id"),
            {"payment_id": payment_id},
        ).scalar_one()
        customer_captures = conn.execute(
            text(
                "SELECT count(*) FROM ledger_entries "
                "WHERE wallet_id = :wallet_id AND entry_type = 'CAPTURE' "
                "AND reference = :payment_ref"
            ),
            {"wallet_id": wallet_id, "payment_ref": payment_ref},
        ).scalar_one()
        duplicate_logs = conn.execute(
            text(
                "SELECT count(*) FROM audit_logs WHERE entity_type = 'PAYMENT' "
                "AND entity_id = :payment_id "
                "AND action = 'CALLBACK_DUPLICATE_IGNORED'"
            ),
            {"payment_id": payment_id},
        ).scalar_one()

    assert payment_status == "COMPLETED"
    assert customer_captures == 1
    assert duplicate_logs == 1


def test_disabled_biller_and_fr27_refund_audit_in_postgres(api_env):
    engine, _ = api_env
    customer_id, wallet_id = _seed_user_wallet(engine)
    support_id, _ = _seed_user_wallet(engine, role="SUPPORT", available=Decimal("0"))

    def electroco_ok(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "CONFIRMED"})

    gateway = RoutingBillerGateway(
        {
            "ELECTROCO": ElectroCoAdapter(
                "http://electroco",
                api_version="v2",
                signing_secret="test-secret",
                client=httpx.Client(transport=httpx.MockTransport(electroco_ok)),
            )
        }
    )
    app.dependency_overrides[get_biller_port] = lambda: gateway
    client = TestClient(app)

    # Disabled biller in seeded catalog (NETCO is seeded inactive)
    disabled_resp = client.post(
        "/api/v1/payments",
        json={
            "wallet_id": str(wallet_id),
            "customer_id": str(customer_id),
            "biller_code": "NETCO",
            "bill_reference": "DSL-1",
            "amount": "100.00",
        },
        headers={"Idempotency-Key": f"idem-netco-{uuid4()}"},
    )
    assert disabled_resp.status_code == 422

    # Pay via ElectroCo -> COMPLETED
    pay_resp = client.post(
        "/api/v1/payments",
        json={
            "wallet_id": str(wallet_id),
            "customer_id": str(customer_id),
            "biller_code": "ELECTROCO",
            "bill_reference": "METER-REFUND",
            "amount": "350.00",
        },
        headers={"Idempotency-Key": f"idem-ref-{uuid4()}"},
    )
    assert pay_resp.status_code == 201
    payment_id = pay_resp.json()["payment_id"]

    # FR-27 customer requests refund -> PENDING, no money moved
    req_resp = client.post(
        f"/api/v1/payments/{payment_id}/refund-requests",
        json={"reason": "wrong meter entered"},
    )
    assert req_resp.status_code == 201
    refund_id = req_resp.json()["refund_id"]
    assert req_resp.json()["status"] == "PENDING"

    # Support approves -> credits 350.00 (not 352.50 fee), payment stays COMPLETED, audited
    dec_resp = client.post(
        f"/api/v1/refund-requests/{refund_id}/decision",
        json={"approve": True, "reason_code": "WRONG_METER_VERIFIED"},
        headers={"X-Actor-Role": "SUPPORT", "X-Actor-Id": str(support_id)},
    )
    assert dec_resp.status_code == 200
    assert dec_resp.json()["status"] == "APPROVED"

    assert WalletService(engine).get_balance(wallet_id) == {
        "available": Decimal("1997.50"),  # 2000 - 352.50 + 350.00
        "held": Decimal("0.00"),
    }
    support_get = client.get(
        f"/api/v1/payments/{payment_id}",
        headers={"X-Actor-Role": "SUPPORT", "X-Actor-Id": str(support_id)},
    )
    assert support_get.json()["status"] == "COMPLETED"

    with engine.connect() as conn:
        audit_actions = conn.execute(
            text(
                "SELECT action, actor_id, reason FROM audit_logs "
                "WHERE entity_id = :rid ORDER BY created_at"
            ),
            {"rid": UUID(refund_id)},
        ).all()
    assert [(a.action, a.actor_id, a.reason) for a in audit_actions] == [
        ("REFUND_REQUESTED", None, "wrong meter entered"),
        ("REFUND_APPROVED", support_id, "WRONG_METER_VERIFIED"),
    ]


def test_inflight_payment_completes_after_biller_is_disabled(api_env):
    engine, _ = api_env
    customer_id, wallet_id = _seed_user_wallet(engine)
    admin_id, _ = _seed_user_wallet(engine, role="ADMIN", available=Decimal("0"))
    biller_call_started = Event()
    allow_biller_response = Event()

    def electroco_ok(request: httpx.Request) -> httpx.Response:
        biller_call_started.set()
        if not allow_biller_response.wait(timeout=10):
            raise httpx.ReadTimeout("test did not release biller response", request=request)
        return httpx.Response(200, json={"status": "CONFIRMED"})

    gateway = RoutingBillerGateway(
        {
            "ELECTROCO": ElectroCoAdapter(
                "http://electroco",
                api_version="v2",
                signing_secret="test-secret",
                client=httpx.Client(transport=httpx.MockTransport(electroco_ok)),
            )
        }
    )
    app.dependency_overrides[get_biller_port] = lambda: gateway
    client = TestClient(app)
    headers = {
        "Idempotency-Key": f"idem-disable-inflight-{uuid4()}",
    }
    payment_body = {
        "wallet_id": str(wallet_id),
        "customer_id": str(customer_id),
        "biller_code": "ELECTROCO",
        "bill_reference": "METER-IN-FLIGHT",
        "amount": "350.00",
    }

    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            payment_future = executor.submit(
                client.post, "/api/v1/payments", json=payment_body, headers=headers
            )
            try:
                assert biller_call_started.wait(timeout=5), (
                    "payment did not reach ElectroCo before the disable request"
                )
                disable_response = client.patch(
                    "/api/v1/billers/ELECTROCO/status",
                    json={"is_active": False, "reason": "BILLER_MAINTENANCE"},
                    headers={
                        "X-Actor-Role": "ADMIN",
                        "X-Actor-Id": str(admin_id),
                    },
                )
                assert disable_response.status_code == 200
                assert disable_response.json()["status"] == "UNAVAILABLE"
            finally:
                allow_biller_response.set()

            payment_response = payment_future.result(timeout=15)
    finally:
        reenable_response = client.patch(
            "/api/v1/billers/ELECTROCO/status",
            json={"is_active": True, "reason": "TEST_CLEANUP"},
            headers={
                "X-Actor-Role": "ADMIN",
                "X-Actor-Id": str(admin_id),
            },
        )
        assert reenable_response.status_code == 200

    assert payment_response.status_code == 201
    assert payment_response.json()["status"] == "COMPLETED"
    assert WalletService(engine).get_balance(wallet_id) == {
        "available": Decimal("1647.50"),
        "held": Decimal("0.00"),
    }

def test_wrong_biller_callback_preserves_payment_and_funds(api_env, monkeypatch):
    engine, bus = api_env
    customer_id, wallet_id = _seed_user_wallet(engine)
    monkeypatch.delenv("ELECTROCO_CALLBACK_SECRET", raising=False)
    monkeypatch.delenv("TOPUPNET_CALLBACK_SECRET", raising=False)
    monkeypatch.delenv("BILLER_CALLBACK_SECRET", raising=False)
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(202, json={"status": "accepted"})
        )
    ) as biller_client:
        gateway = RoutingBillerGateway({
            "TOPUPNET": TopUpNetAdapter(
                "http://topupnet",
                callback_url="http://app:8000/api/v1/payments/callbacks/TOPUPNET",
                client=biller_client,
            )
        })
        app.dependency_overrides[get_biller_port] = lambda: gateway
        client = TestClient(app)
        result = client.post(
            "/api/v1/payments",
            json={
                "wallet_id": str(wallet_id),
                "customer_id": str(customer_id),
                "biller_code": "TOPUPNET",
                "bill_reference": "01000000001",
                "amount": "100.00",
            },
            headers={"Idempotency-Key": f"wrong-biller-{uuid4()}"},
        )
        assert result.status_code == 201
        assert result.json()["status"] == "SENT_TO_BILLER"

        payment_id = result.json()["payment_id"]
        body = {
            "clientReference": f"PAY-{payment_id}",
            "eventId": str(uuid4()),
            "status": "success",
        }
        wrong = client.post("/api/v1/payments/callbacks/ELECTROCO", json=body)
        assert wrong.status_code == 422
        assert WalletService(engine).get_balance(wallet_id) == {
            "available": Decimal("1898.50"),
            "held": Decimal("101.50"),
        }
        assert not bus.published

        correct = client.post("/api/v1/payments/callbacks/TOPUPNET", json=body)
        assert correct.status_code == 200
        assert correct.json()["payment_status"] == "COMPLETED"
        assert WalletService(engine).get_balance(wallet_id) == {
            "available": Decimal("1898.50"),
            "held": Decimal("0.00"),
        }
        assert len(bus.published) == 1
