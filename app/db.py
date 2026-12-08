"""Database plumbing shared by the API process and the test-suite."""
from __future__ import annotations

import os

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool

DEFAULT_DATABASE_URL = "sqlite+pysqlite:///:memory:"


class Base(DeclarativeBase):
    """Declarative base for the lead-assignment slice."""


def database_url() -> str:
    """Resolve the connection string; credentials stay in the environment."""
    return os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)


def make_engine(url: str, connect_args: dict | None = None) -> Engine:
    """Build an engine that behaves the same for SQLite and PostgreSQL."""
    if url.startswith("sqlite"):
        merged = {"check_same_thread": False}
        merged.update(connect_args or {})
        engine = create_engine(
            url,
            future=True,
            poolclass=StaticPool,
            connect_args=merged,
        )

        @event.listens_for(engine, "connect")
        def _enable_foreign_keys(dbapi_connection, _connection_record) -> None:
            """SQLite ships with foreign keys off; match PostgreSQL behaviour."""
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        return engine
    return create_engine(
        url,
        future=True,
        pool_pre_ping=True,
        connect_args=connect_args or {},
    )


def make_sessionmaker(engine: Engine) -> sessionmaker:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)

