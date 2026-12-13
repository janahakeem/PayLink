"""account_blocks.block_type (FR-21): MANUAL and VELOCITY only."""
import uuid

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.accounts_wallet.models import AccountBlock, User


def add_block(engine, **fields):
    unique = uuid.uuid4().hex[:12]
    with Session(engine) as session, session.begin():
        user = User(
            full_name="Blocked User",
            phone_number=unique,
            national_id=unique,
            password_hash="not-a-real-hash",
            role="CUSTOMER",
        )
        session.add(user)
        session.flush()
        block = AccountBlock(user_id=user.user_id, reason="test", **fields)
        session.add(block)
        session.flush()
        return block.block_type


def test_block_type_defaults_to_manual(clean_db, engine):
    assert add_block(engine) == "MANUAL"


def test_velocity_block_is_accepted(clean_db, engine):
    assert add_block(engine, block_type="VELOCITY") == "VELOCITY"


def test_unknown_block_type_is_rejected(clean_db, engine):
    with pytest.raises(IntegrityError, match="ck_account_blocks_type"):
        add_block(engine, block_type="MANUEL")