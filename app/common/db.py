import os
from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

DEFAULT_DATABASE_URL = "postgresql+psycopg://paylink:paylink_dev@localhost:5432/paylink"


class Base(DeclarativeBase):
    pass


def get_database_url() -> str:
    return os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    return create_engine(get_database_url())


def reset_engine_cache() -> None:
    get_engine.cache_clear()


def get_session_factory() -> sessionmaker:
    return sessionmaker(bind=get_engine())
