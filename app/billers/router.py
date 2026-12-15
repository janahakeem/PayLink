"""Customer-facing biller catalog endpoints."""

from collections import defaultdict
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.accounts_wallet.models import AuditLog
from app.billers.models import Biller, BillerRequiredField, BillerService
from app.common.deps import get_session_factory, require_admin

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


class RequiredFieldCreate(BaseModel):
    field_name: str = Field(..., min_length=1, max_length=80)
    field_type: str = Field(default="string", min_length=1, max_length=30)
    is_required: bool = True


class BillerServiceCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=60)
    name: str = Field(..., min_length=1, max_length=120)
    min_amount: Decimal = Field(..., ge=Decimal("0"))
    max_amount: Decimal = Field(..., ge=Decimal("0"))
    required_fields: list[RequiredFieldCreate] = Field(default_factory=list)


class BillerCreateRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=50)
    name: str = Field(..., min_length=1, max_length=120)
    protocol: str = Field(..., min_length=1, max_length=30)
    adapter_key: str = Field(..., min_length=1, max_length=60)
    services: list[BillerServiceCreate] = Field(..., min_length=1)
    reason: str = Field(..., min_length=1)


class BillerCreateResponse(BaseModel):
    biller_id: UUID
    code: str
    status: Literal["ACTIVE"]


class BillerStatusUpdateRequest(BaseModel):
    is_active: bool
    reason: str = Field(..., min_length=1)


class BillerStatusResponse(BaseModel):
    code: str
    status: Literal["ACTIVE", "UNAVAILABLE"]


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


@router.post(
    "",
    response_model=BillerCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_biller(
    body: BillerCreateRequest,
    actor_id: UUID = Depends(require_admin),
    session_factory: sessionmaker = Depends(get_session_factory),
) -> BillerCreateResponse:
    for service in body.services:
        if service.max_amount < service.min_amount:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="max_amount must be greater than or equal to min_amount",
            )

    biller = Biller(
        code=body.code,
        name=body.name,
        protocol=body.protocol,
        adapter_key=body.adapter_key,
        is_active=True,
    )
    after_state = {
        "code": body.code,
        "name": body.name,
        "protocol": body.protocol,
        "adapter_key": body.adapter_key,
        "services": [
            {
                "code": service.code,
                "name": service.name,
                "min_amount": str(service.min_amount),
                "max_amount": str(service.max_amount),
                "required_fields": [
                    {
                        "field_name": field.field_name,
                        "field_type": field.field_type,
                        "is_required": field.is_required,
                    }
                    for field in service.required_fields
                ],
            }
            for service in body.services
        ],
    }

    with session_factory() as session:
        try:
            session.add(biller)
            session.flush()
            biller_id = biller.biller_id
            for service_input in body.services:
                service = BillerService(
                    biller_id=biller_id,
                    code=service_input.code,
                    name=service_input.name,
                    min_amount=service_input.min_amount,
                    max_amount=service_input.max_amount,
                    is_active=True,
                )
                session.add(service)
                session.flush()
                session.add_all(
                    [
                        BillerRequiredField(
                            service_id=service.service_id,
                            field_name=field.field_name,
                            field_type=field.field_type,
                            is_required=field.is_required,
                        )
                        for field in service_input.required_fields
                    ]
                )

            session.add(
                AuditLog(
                    actor_id=actor_id,
                    actor_type="ADMIN",
                    action="BILLER_CREATE",
                    entity_type="BILLER",
                    entity_id=biller_id,
                    reason=body.reason,
                    after_state=after_state,
                )
            )
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Biller or service configuration already exists",
            ) from exc

    return BillerCreateResponse(
        biller_id=biller_id,
        code=body.code,
        status="ACTIVE",
    )


@router.patch(
    "/{biller_code}/status",
    response_model=BillerStatusResponse,
)
def update_biller_status(
    biller_code: str,
    body: BillerStatusUpdateRequest,
    actor_id: UUID = Depends(require_admin),
    session_factory: sessionmaker = Depends(get_session_factory),
) -> BillerStatusResponse:
    with session_factory() as session:
        biller = session.execute(
            select(Biller).where(Biller.code == biller_code)
        ).scalar_one_or_none()
        if biller is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Biller {biller_code} was not found",
            )

        before_state = {"is_active": biller.is_active}
        biller.is_active = body.is_active
        session.add(
            AuditLog(
                actor_id=actor_id,
                actor_type="ADMIN",
                action="BILLER_STATUS_UPDATE",
                entity_type="BILLER",
                entity_id=biller.biller_id,
                reason=body.reason,
                before_state=before_state,
                after_state={"is_active": body.is_active},
            )
        )
        session.commit()
        status_value = "ACTIVE" if biller.is_active else "UNAVAILABLE"

    return BillerStatusResponse(code=biller_code, status=status_value)
