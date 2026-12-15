"""Customer-facing biller catalog endpoints."""

from collections import defaultdict
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.billers.models import Biller, BillerRequiredField, BillerService
from app.common.deps import get_session_factory

router = APIRouter(prefix="/api/v1/billers", tags=["Biller Catalog"])


class RequiredFieldResponse(BaseModel):
    field_name: str
    field_type: str
    is_required: bool


class BillerServiceResponse(BaseModel):
    service_id: UUID
    code: str
    name: str
    min_amount: str
    max_amount: str
    required_fields: list[RequiredFieldResponse]


class BillerCatalogResponse(BaseModel):
    biller_id: UUID
    code: str
    name: str
    status: Literal["ACTIVE", "UNAVAILABLE"]
    services: list[BillerServiceResponse]


@router.get("", response_model=list[BillerCatalogResponse])
def list_billers(
    session_factory: sessionmaker = Depends(get_session_factory),
) -> list[BillerCatalogResponse]:
    with session_factory() as session:
        billers = session.execute(select(Biller).order_by(Biller.code)).scalars().all()
        if not billers:
            return []

        active_biller_ids = [
            biller.biller_id for biller in billers if biller.is_active
        ]
        services = []
        if active_biller_ids:
            services = (
                session.execute(
                    select(BillerService)
                    .where(
                        BillerService.biller_id.in_(active_biller_ids),
                        BillerService.is_active.is_(True),
                    )
                    .order_by(BillerService.code)
                )
                .scalars()
                .all()
            )
        service_ids = [service.service_id for service in services]
        fields_by_service: dict[UUID, list[RequiredFieldResponse]] = defaultdict(list)
        if service_ids:
            required_fields = session.execute(
                select(BillerRequiredField)
                .where(
                    BillerRequiredField.service_id.in_(service_ids),
                    BillerRequiredField.is_required.is_(True),
                )
                .order_by(BillerRequiredField.field_name)
            ).scalars()
            for field in required_fields:
                fields_by_service[field.service_id].append(
                    RequiredFieldResponse(
                        field_name=field.field_name,
                        field_type=field.field_type,
                        is_required=field.is_required,
                    )
                )

        services_by_biller: dict[UUID, list[BillerServiceResponse]] = defaultdict(list)
        for service in services:
            services_by_biller[service.biller_id].append(
                BillerServiceResponse(
                    service_id=service.service_id,
                    code=service.code,
                    name=service.name,
                    min_amount=f"{service.min_amount:.2f}",
                    max_amount=f"{service.max_amount:.2f}",
                    required_fields=fields_by_service[service.service_id],
                )
            )

        return [
            BillerCatalogResponse(
                biller_id=biller.biller_id,
                code=biller.code,
                name=biller.name,
                status="ACTIVE" if biller.is_active else "UNAVAILABLE",
                services=services_by_biller[biller.biller_id],
            )
            for biller in billers
        ]
