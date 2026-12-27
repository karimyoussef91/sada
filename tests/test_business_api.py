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


def test_branch_metrics_and_alerts_are_scoped_and_paginated(business_api):
    client, connection = business_api
    brand = client.post("/brands", json={"name": f"Metrics {uuid.uuid4().hex}"}).json()
    branches = [
        client.post(
            "/branches", json={"brand_id": brand["id"], "name": name, "city": "Cairo"}
        ).json()
        for name in ("one", "two")
    ]
    for branch in branches:
        connection.execute(
            text(
                "INSERT INTO branch_metrics (branch_id, period_start, metric, value, volume) "
                "VALUES (:branch_id, '2026-12-14T00:00:00Z', 'avg_rating', 4, 5)"
            ),
            {"branch_id": branch["id"]},
        )
        connection.execute(
            text(
                "INSERT INTO anomalies (branch_id, metric, period_start, window_start, "
                "current_value, baseline_value, z_score) VALUES "
                "(:branch_id, 'avg_rating', '2026-12-14T00:00:00Z', '2026-11-23T00:00:00Z', "
                "4, 5, -10)"
            ),
            {"branch_id": branch["id"]},
        )
    branch_id = branches[0]["id"]
    metrics = client.get(f"/branches/{branch_id}/metrics").json()["items"]
    alerts = client.get(f"/branches/{branch_id}/alerts").json()["items"]
    assert len(metrics) == len(alerts) == 1
    assert metrics[0]["value"] == 4
    assert alerts[0]["baseline_value"] == 5
    assert alerts[0]["qualification_state"] == "active"
    assert alerts[0]["evaluated_at"]
    assert client.get(f"/branches/{branch_id}/metrics?offset=1").json()["items"] == []
    assert client.get(f"/branches/{branch_id}/alerts?limit=0").status_code == 422
    assert client.get("/branches/999999999/metrics").status_code == 404
    assert client.get("/branches/999999999/alerts").status_code == 404


def test_investigation_api_starts_and_reuses_an_alert_report(business_api, monkeypatch):
    client, connection = business_api
    monkeypatch.setattr("agent.investigate.settings.investigation_llm_enabled", False)
    brand = client.post("/brands", json={"name": f"Investigation {uuid.uuid4().hex}"}).json()
    branch = client.post(
        "/branches", json={"brand_id": brand["id"], "name": "one", "city": "Cairo"}
    ).json()
    other = client.post(
        "/branches", json={"brand_id": brand["id"], "name": "two", "city": "Cairo"}
    ).json()
    anomaly_id = connection.execute(
        text(
            "INSERT INTO anomalies (branch_id, metric, period_start, window_start, "
            "current_value, baseline_value, z_score) VALUES "
            "(:branch_id, 'avg_rating', '2026-12-14T00:00:00Z', '2026-11-23T00:00:00Z', "
            "3, 5, -4) RETURNING id"
        ),
        {"branch_id": branch["id"]},
    ).scalar_one()

    first = client.post("/investigations", json={"anomaly_id": anomaly_id})
    assert first.status_code == 200
    investigation_id = first.json()["investigation_id"]
    report = client.get(f"/investigations/{investigation_id}")
    assert report.status_code == 200
    assert report.json()["status"] == "completed"
    assert report.json()["branch_id"] == branch["id"]
    assert report.json()["anomaly_id"] == anomaly_id
    assert report.json()["report_md"]
    assert isinstance(report.json()["step_trace"], list)
    repeat = client.post("/investigations", json={"anomaly_id": anomaly_id})
    assert repeat.status_code == 200
    assert repeat.json()["investigation_id"] == investigation_id
    assert repeat.json()["reused"] is True
    refreshed = client.post("/investigations", json={"anomaly_id": anomaly_id, "refresh": True})
    assert refreshed.status_code == 200
    refreshed_id = refreshed.json()["investigation_id"]
    assert refreshed_id != investigation_id
    assert refreshed.json()["reused"] is False
    assert client.get(f"/investigations/{investigation_id}").status_code == 200
    assert client.post("/investigations", json={"anomaly_id": anomaly_id}).json() == {
        "investigation_id": refreshed_id,
        "status": "completed",
        "reused": True,
    }
    assert (
        client.post(
            "/investigations", json={"branch_id": other["id"], "anomaly_id": anomaly_id}
        ).status_code
        == 409
    )
    assert client.get("/investigations/999999999").status_code == 404
    assert client.post("/investigations", json={"anomaly_id": 999999999}).status_code == 404
    assert client.post("/investigations", json={}).status_code == 422
    assert (
        client.post(
            "/investigations",
            json={
                "branch_id": branch["id"],
                "period_start": "2026-12-20",
                "period_end": "2026-12-14",
            },
        ).status_code
        == 422
    )


def test_investigation_api_accepts_manual_branch_and_date_range(business_api, monkeypatch):
    client, _ = business_api
    monkeypatch.setattr("agent.investigate.settings.investigation_llm_enabled", False)
    brand = client.post("/brands", json={"name": f"Manual {uuid.uuid4().hex}"}).json()
    branch = client.post(
        "/branches", json={"brand_id": brand["id"], "name": "one", "city": "Cairo"}
    ).json()
    response = client.post(
        "/investigations",
        json={
            "branch_id": branch["id"],
            "period_start": "2026-12-14",
            "period_end": "2026-12-20",
            "aspect": "delivery",
        },
    )
    assert response.status_code == 200
    assert response.json()["reused"] is False
    report = client.get(f"/investigations/{response.json()['investigation_id']}").json()
    assert report["branch_id"] == branch["id"]
    assert report["anomaly_id"] is None
    assert report["report"]["status"] == "insufficient_evidence"


def test_branch_metrics_support_filtered_weekly_series_with_missing_weeks(business_api):
    client, connection = business_api
    brand = client.post("/brands", json={"name": f"Series {uuid.uuid4().hex}"}).json()
    branch = client.post(
        "/branches", json={"brand_id": brand["id"], "name": "one", "city": "Cairo"}
    ).json()
    connection.execute(
        text(
            "INSERT INTO branch_metrics (branch_id, period_start, metric, aspect, value, volume) "
            "VALUES (:branch_id, '2026-12-14T00:00:00Z', 'avg_rating', 'delivery', 3.5, 2), "
            "(:branch_id, '2026-12-28T00:00:00Z', 'avg_rating', 'delivery', 4, 3), "
            "(:branch_id, '2026-12-14T00:00:00Z', 'negative_ratio', 'delivery', 0.5, 4)"
        ),
        {"branch_id": branch["id"]},
    )

    response = client.get(
        f"/branches/{branch['id']}/metrics",
        params={
            "start_date": "2026-12-15",
            "end_date": "2026-12-27",
            "metric": "avg_rating",
            "aspect": "delivery",
            "limit": 100,
        },
    )
    assert response.status_code == 200
    assert response.json()["items"] == [
        {
            "period_start": "2026-12-14T00:00:00Z",
            "metric": "avg_rating",
            "aspect": "delivery",
            "value": 3.5,
            "volume": 2,
        },
        {
            "period_start": "2026-12-21T00:00:00Z",
            "metric": "avg_rating",
            "aspect": "delivery",
            "value": None,
            "volume": 0,
        },
    ]
    assert (
        client.get(
            f"/branches/{branch['id']}/metrics", params={"start_date": "2026-12-14"}
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/branches/{branch['id']}/metrics",
            params={"start_date": "2026-12-28", "end_date": "2026-12-14"},
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/branches/{branch['id']}/metrics", params={"metric": "unknown_metric"}
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/branches/{branch['id']}/metrics", params={"aspect": "unknown_aspect"}
        ).status_code
        == 422
    )


def test_dashboard_summary_aggregates_branch_metrics_aspects_and_alerts(business_api):
    client, connection = business_api
    brand = client.post("/brands", json={"name": f"Dashboard {uuid.uuid4().hex}"}).json()
    branches = [
        client.post(
            "/branches", json={"brand_id": brand["id"], "name": name, "city": "Cairo"}
        ).json()
        for name in ("rated", "empty")
    ]
    connection.execute(
        text(
            "INSERT INTO branch_metrics (branch_id, period_start, metric, aspect, value, volume) "
            "VALUES (:branch_id, '2026-12-14T00:00:00Z', 'avg_rating', NULL, 4.2, 12), "
            "(:branch_id, '2026-12-14T00:00:00Z', 'negative_ratio', 'delivery', 0.5, 8), "
            "(:branch_id, '2026-12-14T00:00:00Z', 'negative_ratio', 'taste', 0.25, 4), "
            "(:branch_id, '2026-12-21T00:00:00Z', 'avg_rating', NULL, 3.8, 10), "
            "(:branch_id, '2026-12-21T00:00:00Z', 'negative_ratio', 'delivery', 0.6, 10)"
        ),
        {"branch_id": branches[0]["id"]},
    )
    connection.execute(
        text(
            "INSERT INTO anomalies (branch_id, metric, period_start, window_start, "
            "current_value, baseline_value, z_score, qualification_state) VALUES "
            "(:branch_id, 'avg_rating', '2026-12-14T00:00:00Z', '2026-11-23T00:00:00Z', "
            "3.8, 4.5, -2.5, 'active'), "
            "(:branch_id, 'avg_rating', '2026-12-21T00:00:00Z', '2026-11-30T00:00:00Z', "
            "3.8, 4.5, -2.5, 'cleared')"
        ),
        {"branch_id": branches[0]["id"]},
    )

    response = client.get(
        "/dashboard/branches",
        params={"start_date": "2026-12-15", "end_date": "2026-12-27"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["period_start"] == "2026-12-14"
    assert payload["period_end"] == "2026-12-27"
    rated = next(item for item in payload["items"] if item["branch_id"] == branches[0]["id"])
    empty = next(item for item in payload["items"] if item["branch_id"] == branches[1]["id"])
    assert rated["latest_rating"] == 3.8
    assert rated["rating_volume"] == 10
    assert [item["aspect"] for item in rated["top_negative_aspects"]] == ["delivery", "taste"]
    assert rated["top_negative_aspects"][0]["negative_ratio"] == pytest.approx(10 / 18)
    assert rated["top_negative_aspects"][0]["volume"] == 18
    assert rated["top_negative_aspects"][1] == {
        "aspect": "taste",
        "negative_ratio": 0.25,
        "volume": 4,
    }
    assert rated["active_alert_count"] == 1
    assert rated["latest_active_alert"]["qualification_state"] == "active"
    assert empty["latest_rating"] is None
    assert empty["rating_volume"] == 0
    assert empty["top_negative_aspects"] == []
    assert empty["active_alert_count"] == 0
    assert client.get("/dashboard/branches", params={"start_date": "2026-12-15"}).status_code == 422
