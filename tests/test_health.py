from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)


def test_health_reports_db_and_redis():
    response = client.get("/health")
    body = response.json()
    assert response.status_code == 200, body
    assert body["status"] == "ok"
    assert body["db"] == "ok"
    assert body["redis"] == "ok"
