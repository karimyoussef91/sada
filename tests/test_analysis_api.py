import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import api.main
from core.clients import get_engine


@pytest.fixture
def analysis_api(monkeypatch):
    engine = get_engine()
    with engine.connect() as connection:
        transaction = connection.begin()
        token = uuid.uuid4().hex
        brand_id = connection.execute(
            text("INSERT INTO brands (name) VALUES (:name) RETURNING id"),
            {"name": f"analysis-api-{token}"},
        ).scalar_one()
        branch_id = connection.execute(
            text(
                "INSERT INTO branches (brand_id, name, city) "
                "VALUES (:brand, 'test', 'Cairo') RETURNING id"
            ),
            {"brand": brand_id},
        ).scalar_one()
        source_id = connection.execute(
            text("INSERT INTO sources (kind) VALUES (:kind) RETURNING id"),
            {"kind": f"analysis_api_{token}"},
        ).scalar_one()
        now = datetime.now(UTC)
        review_ids = []
        for index, content in enumerate(("good food, slow delivery", "clean restaurant")):
            review_ids.append(
                connection.execute(
                    text(
                        "INSERT INTO reviews (branch_id, source_id, external_id, text, rating, "
                        "created_at, content_hash) VALUES (:branch, :source, :external, :text, "
                        ":rating, :created, :hash) RETURNING id"
                    ),
                    {
                        "branch": branch_id,
                        "source": source_id,
                        "external": f"review-{index}",
                        "text": content,
                        "rating": 4,
                        "created": now - timedelta(days=index),
                        "hash": f"{token}-{index}",
                    },
                ).scalar_one()
            )

        def add_analysis(review_id, analyzer, model, version, created_at, overall, aspects):
            analysis_id = connection.execute(
                text(
                    "INSERT INTO review_analysis (review_id, analyzer, model, version, "
                    "review_hash, overall_sentiment, dialect, is_sarcastic, summary_ar, "
                    "aspects_supported, created_at) "
                    "VALUES (:review, :analyzer, :model, :version, :hash, "
                    " :overall, 'egyptian', "
                    "false, 'ملخص', true, :created) RETURNING id"
                ),
                {
                    "review": review_id,
                    "analyzer": analyzer,
                    "model": model,
                    "version": version,
                    "hash": f"fingerprint-{review_id}",
                    "overall": overall,
                    "created": created_at,
                },
            ).scalar_one()
            for aspect, polarity, evidence in aspects:
                connection.execute(
                    text(
                        "INSERT INTO review_aspects (analysis_id, aspect, polarity, evidence_span) "
                        "VALUES (:analysis, :aspect, :polarity, :evidence)"
                    ),
                    {
                        "analysis": analysis_id,
                        "aspect": aspect,
                        "polarity": polarity,
                        "evidence": evidence,
                    },
                )
            return analysis_id

        add_analysis(
            review_ids[0],
            "gemini",
            "old-model",
            "v1",
            now - timedelta(hours=2),
            "positive",
            [("taste", "positive", "good food"), ("delivery", "negative", "slow delivery")],
        )
        add_analysis(
            review_ids[0],
            "gemini",
            "new-model",
            "v2",
            now - timedelta(hours=1),
            "mixed",
            [("taste", "positive", "good food"), ("delivery", "negative", "slow delivery")],
        )
        add_analysis(
            review_ids[1],
            "gemini",
            "new-model",
            "v2",
            now,
            "positive",
            [("cleanliness", "positive", "clean restaurant")],
        )

        class TestEngine:
            @contextmanager
            def connect(self):
                yield connection

        monkeypatch.setattr(api.main, "get_engine", lambda: TestEngine())
        yield TestClient(api.main.app), branch_id, review_ids
        transaction.rollback()


def test_branch_sentiment_paginates_and_defaults_to_latest_analysis(analysis_api):
    client, branch_id, review_ids = analysis_api
    first = client.get(f"/branches/{branch_id}/sentiment", params={"limit": 1})
    assert first.status_code == 200
    body = first.json()
    assert body["limit"] == 1
    assert len(body["items"]) == 1
    assert body["items"][0]["review_id"] == review_ids[0]
    assert body["items"][0]["analysis"]["model"] == "new-model"

    second = client.get(f"/branches/{branch_id}/sentiment", params={"limit": 1, "offset": 1})
    assert second.json()["items"][0]["review_id"] == review_ids[1]
    assert second.json()["items"][0]["analysis"]["version"] == "v2"


def test_branch_sentiment_filters_aspect_polarity_and_model(analysis_api):
    client, branch_id, review_ids = analysis_api
    response = client.get(
        f"/branches/{branch_id}/sentiment",
        params={"model": "new-model", "aspect": "delivery", "polarity": "negative"},
    )
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["review_id"] for item in items] == [review_ids[0]]
    assert items[0]["analysis"]["aspects"] == [
        {
            "aspect": "delivery",
            "polarity": "negative",
            "intensity": None,
            "evidence_span": "slow delivery",
        }
    ]

    polarity_only = client.get(f"/branches/{branch_id}/sentiment", params={"polarity": "negative"})
    assert [item["review_id"] for item in polarity_only.json()["items"]] == [review_ids[0]]


def test_branch_sentiment_filters_by_inclusive_date_range(analysis_api):
    client, branch_id, review_ids = analysis_api
    today = datetime.now(UTC).date().isoformat()
    response = client.get(
        f"/branches/{branch_id}/sentiment",
        params={"start_date": today, "end_date": today},
    )
    assert response.status_code == 200
    assert [item["review_id"] for item in response.json()["items"]] == [review_ids[0]]


def test_review_sentiment_selects_requested_model_version(analysis_api):
    client, _, review_ids = analysis_api
    response = client.get(
        f"/reviews/{review_ids[0]}/sentiment",
        params={"model": "old-model", "version": "v1"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["analysis"]["overall_sentiment"] == "positive"
    assert body["analysis"]["version"] == "v1"
    assert {aspect["aspect"] for aspect in body["analysis"]["aspects"]} == {
        "taste",
        "delivery",
    }


def test_sentiment_endpoints_return_404_for_missing_records(analysis_api):
    client, _, _ = analysis_api
    assert client.get("/branches/999999999/sentiment").status_code == 404
    assert client.get("/reviews/999999999/sentiment").status_code == 404


def test_branch_sentiment_validates_pagination(analysis_api):
    client, branch_id, _ = analysis_api
    assert client.get(f"/branches/{branch_id}/sentiment?limit=0").status_code == 422
    assert client.get(f"/branches/{branch_id}/sentiment?offset=-1").status_code == 422
