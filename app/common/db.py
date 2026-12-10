from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


## the models will inherit from this base class, which is used to define the database schema and manage the database session.
