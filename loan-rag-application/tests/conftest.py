"""Isolated test database: a fresh temp SQLite file per test session,
tables cleared per test, so reruns never collide on idempotency keys."""
import os
import tempfile

_fd, _path = tempfile.mkstemp(prefix="loan-rag-test-", suffix=".db")
os.close(_fd)
os.environ["DATABASE_URL"] = f"sqlite:///{_path}"
os.environ.setdefault("AGENT_RETRY_BASE_SECONDS", "0")
os.environ.setdefault("MODEL_RETRY_BASE_SECONDS", "0")

import pytest
from fastapi.testclient import TestClient

from app.api.main import app, service
from app.infrastructure.database import Base, engine, init_db


@pytest.fixture()
def client():
    init_db()
    with engine.begin() as connection:
        for table in reversed(Base.metadata.sorted_tables):
            connection.execute(table.delete())
    service._injected_failures.clear()
    with TestClient(app) as test_client:
        yield test_client
