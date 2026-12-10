from app.billers import models as biller_models
from app.common.db import Base
from app.payments import models as payment_models


def test_catalog_models_register_and_reference_each_other():
    assert biller_models.Biller.__tablename__ == "billers"
    assert payment_models.Payment.__tablename__ == "payments"

    assert {
        "billers",
        "biller_services",
        "biller_required_fields",
        "biller_callbacks",
        "payments",
    }.issubset(Base.metadata.tables)

    payment_service_fk = next(
        iter(Base.metadata.tables["payments"].c.service_id.foreign_keys)
    )
    callback_payment_fk = next(
        iter(Base.metadata.tables["biller_callbacks"].c.payment_id.foreign_keys)
    )

    assert payment_service_fk.target_fullname == "biller_services.service_id"
    assert callback_payment_fk.target_fullname == "payments.payment_id"
