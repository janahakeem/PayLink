
import os
from functools import lru_cache

from fastapi import Depends, FastAPI, status
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.accounts_wallet.router import router as accounts_wallet_router
from app.billers.router import router as billers_router
from app.fees.router import router as fees_router
from app.notifications.router import router as notifications_router
from app.reconciliation.router import router as reconciliation_router
from app.payments.router import refund_router, router as payments_router

app = FastAPI(title="PayLink ", version="0.1.0")

app.include_router(accounts_wallet_router)
app.include_router(billers_router)
app.include_router(fees_router)
app.include_router(notifications_router)
app.include_router(reconciliation_router)
app.include_router(payments_router)
app.include_router(refund_router)


@lru_cache(maxsize=4)
def _get_health_engine(database_url: str) -> Engine:
    connect_args = (
        {"connect_timeout": 3} if database_url.startswith("postgresql") else {}
    )
    return create_engine(database_url, pool_pre_ping=True, connect_args=connect_args)


def check_database() -> bool:
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        return False
    try:
        engine = _get_health_engine(database_url)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except SQLAlchemyError:
        return False


@app.get("/health")
def health_check(db_ok: bool = Depends(check_database)):
    if not db_ok:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "unavailable",
                "service": "paylink",
                "database": "unreachable",
            },
        )
    return {"status": "ok", "service": "paylink"}
