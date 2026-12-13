from fastapi import FastAPI

from app.fees.router import router as fees_router
from app.notifications.router import router as notifications_router
from app.reconciliation.router import router as reconciliation_router

app = FastAPI(title="PayLink ", version="0.1.0")
app.include_router(fees_router)
app.include_router(notifications_router)
app.include_router(reconciliation_router)


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "paylink"}
