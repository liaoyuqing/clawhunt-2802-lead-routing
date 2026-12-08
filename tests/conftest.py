"""Shared fixtures: one isolated schema per test plus fictional seed data.

TEST_DATABASE_URL switches the suite onto a real PostgreSQL instance;
TEST_DB_SCHEMA scopes every table into a dedicated schema so the run never
touches tables owned by somebody else.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

# 用例走 dev 裸头模式：生产模式的验签矩阵由 tests/test_auth.py 单独覆盖。
os.environ.setdefault("CRM_AUTH_MODE", "dev")

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.db import Base, make_engine, make_sessionmaker  # noqa: E402
from app.main import create_app  # noqa: E402
from app.seed import SeedContext, seed_demo  # noqa: E402

RULES_PATH = Path(os.environ.get("TEST_RULES_PATH", REPO_ROOT / "config" / "assignment_rules.json"))
DEFAULT_DATABASE_URL = "sqlite+pysqlite:///:memory:"


def _database_url() -> str:
    return os.environ.get("TEST_DATABASE_URL", DEFAULT_DATABASE_URL)


def _connect_args(url: str) -> dict | None:
    schema = os.environ.get("TEST_DB_SCHEMA")
    if schema and not url.startswith("sqlite"):
        return {"options": f"-csearch_path={schema}"}
    return None


@pytest.fixture(scope="session")
def engine() -> Engine:
    """One schema per session; every test starts from empty tables."""
    url = _database_url()
    schema = os.environ.get("TEST_DB_SCHEMA")
    engine = make_engine(url, connect_args=_connect_args(url))
    if schema and not url.startswith("sqlite"):
        with engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture(autouse=True)
def _clean_tables(engine: Engine):
    """Delete rows after each test so fixtures always start from zero."""
    yield
    with engine.begin() as connection:
        for table in reversed(Base.metadata.sorted_tables):
            connection.execute(table.delete())


@pytest.fixture()
def client(engine: Engine) -> TestClient:
    app = create_app(engine=engine, rules_path=RULES_PATH, create_schema=False, auth_mode="dev")
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def seed(engine: Engine):
    session_factory = make_sessionmaker(engine)

    def _seed(**kwargs) -> SeedContext:
        with session_factory() as session:
            context = seed_demo(session, **kwargs)
            session.commit()
        return context

    return _seed


@pytest.fixture()
def seeded(seed) -> SeedContext:
    return seed()


@pytest.fixture()
def db(engine: Engine):
    session_factory = make_sessionmaker(engine)
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
