import uuid
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import api.main
from core.clients import get_engine


@pytest.fixture
def business_api(monkeypatch):
    with get_engine().connect() as connection:
        transaction = connection.begin()

        class TestEngine:
            @contextmanager
            def connect(self):
                yield connection

            @contextmanager
            def begin(self):
                yield connection

        monkeypatch.setattr(api.main, "get_engine", lambda: TestEngine())
        yield TestClient(api.main.app), connection
        transaction.rollback()


def test_create_brand_and_branch_and_list_them(business_api):
    client, connection = business_api
    brand_name = f"Real business {uuid.uuid4().hex}"

    created_brand = client.post(
        "/brands", json={"name": f"  {brand_name}  ", "is_competitor": False}
    )
    assert created_brand.status_code == 201
    brand = created_brand.json()
    assert brand["name"] == brand_name
    assert brand["is_competitor"] is False
    assert any(item["id"] == brand["id"] for item in client.get("/brands").json()["items"])

    created_branch = client.post(
        "/branches",
        json={
            "brand_id": brand["id"],
            "name": "Downtown",
            "city": "Cairo",
            "lat": 30.0444,
            "lng": 31.2357,
            "google_place_id": "ChIJbranch123",
        },
    )
    assert created_branch.status_code == 201
    branch = created_branch.json()
    assert branch == {
        "id": branch["id"],
        "brand_id": brand["id"],
        "name": "Downtown",
        "city": "Cairo",
        "lat": 30.0444,
        "lng": 31.2357,
        "google_place_id": "ChIJbranch123",
    }
    listed_branch = next(
        item for item in client.get("/branches").json()["items"] if item["id"] == branch["id"]
    )
    assert listed_branch == {
        "id": branch["id"],
        "brand": brand_name,
        "name": "Downtown",
        "city": "Cairo",
        "google_place_id": "ChIJbranch123",
    }
    assert (
        connection.execute(
            text("SELECT count(*) FROM branches WHERE id = :id"), {"id": branch["id"]}
        ).scalar_one()
        == 1
    )


def test_brand_creation_rejects_duplicate_and_blank_names(business_api):
    client, _ = business_api
    name = f"Duplicate {uuid.uuid4().hex}"
    assert client.post("/brands", json={"name": name}).status_code == 201
    assert client.post("/brands", json={"name": name}).status_code == 409
    assert client.post("/brands", json={"name": "   "}).status_code == 422


def test_branch_creation_rejects_missing_brand_duplicate_and_invalid_coordinates(business_api):
    client, _ = business_api
    response = client.post(
        "/branches", json={"brand_id": 999999999, "name": "Downtown", "city": "Cairo"}
    )
    assert response.status_code == 404

    brand = client.post("/brands", json={"name": f"Branch test {uuid.uuid4().hex}"}).json()
    payload = {"brand_id": brand["id"], "name": "Downtown", "city": "Cairo"}
    assert client.post("/branches", json=payload).status_code == 201
    assert client.post("/branches", json=payload).status_code == 409
    assert client.post("/branches", json={**payload, "lat": 91}).status_code == 422
    assert client.post("/branches", json={**payload, "city": "   "}).status_code == 422
