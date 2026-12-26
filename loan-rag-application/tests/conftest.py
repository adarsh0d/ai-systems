import os
import tempfile
import pytest
from fastapi.testclient import TestClient

# Import after setting a test database URL in the environment in normal isolated runs.
from app.api.main import app
from app.infrastructure.database import init_db


@pytest.fixture()
def client():
    init_db()
    with TestClient(app) as test_client:
        yield test_client
