import pytest

from crmcommon.testing import clear_published, test_env

test_env()

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def _reset():
    from crmcommon.invoke import set_test_handler

    clear_published()
    yield
    set_test_handler(None)


def deliver(client, topic, data):
    """Simule la livraison d'un événement Kafka par le sidecar Dapr."""
    r = client.post(f"/events/{topic}", json={"data": data})
    assert r.status_code == 200, r.text
    return r
