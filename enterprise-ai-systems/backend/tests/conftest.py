import os
import tempfile

# Must be set before app imports: isolated SQLite file per test session.
_tmp = tempfile.mkdtemp(prefix="enterprise-day1-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ.pop("REDIS_URL", None)
os.environ["AUTH_SECRET"] = "test-secret"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


def login(client, email, password):
    resp = client.post("/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="session")
def acme_admin(client):
    return login(client, "admin@acme.example", "admin123")


@pytest.fixture(scope="session")
def acme_operator(client):
    return login(client, "operator@acme.example", "operator123")


@pytest.fixture(scope="session")
def acme_viewer(client):
    return login(client, "viewer@acme.example", "viewer123")


@pytest.fixture(scope="session")
def globex_admin(client):
    return login(client, "admin@globex.example", "admin123")
