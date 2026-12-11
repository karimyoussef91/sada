import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from analysis.absa import AnalyzerVersion, AspectSentiment, Review, ReviewAnalysis
from analysis.run import pending_reviews
from analysis.store import save_results
from core.clients import get_engine


@pytest.fixture
def stored_review():
    config = Config(str(Path(__file__).parent.parent / "core" / "alembic.ini"))
    command.upgrade(config, "head")
    with get_engine().connect() as connection:
        transaction = connection.begin()
        identifier = uuid.uuid4().hex
        brand = connection.execute(
            text("INSERT INTO brands (name) VALUES (:name) RETURNING id"), {"name": identifier}
        ).scalar_one()
        branch = connection.execute(
            text(
                "INSERT INTO branches (brand_id, name, city) "
                "VALUES (:brand, 'test', 'Cairo') RETURNING id"
            ),
            {"brand": brand},
        ).scalar_one()
        source = connection.execute(
            text("INSERT INTO sources (kind) VALUES (:kind) RETURNING id"), {"kind": identifier}
        ).scalar_one()
        review_id = connection.execute(
            text(
                "INSERT INTO reviews "
                "(branch_id, source_id, external_id, text, created_at, content_hash) "
                "VALUES (:branch, :source, 'id', 'good food', now(), :hash) RETURNING id"
            ),
            {"branch": branch, "source": source, "hash": identifier},
        ).scalar_one()
        yield connection, Review(id=review_id, text="good food")
        transaction.rollback()


def test_versioned_persistence_and_partial_classifier(stored_review):
    connection, review = stored_review
    provenance = AnalyzerVersion("classifier", "model-a", "v1")
    result = ReviewAnalysis(review_id=review.id, overall_sentiment="positive")
    assert pending_reviews(connection, [review.id], provenance) == [review]
    assert save_results(connection, [review], [result], provenance) == 1
    assert save_results(connection, [review], [result], provenance) == 0
    assert pending_reviews(connection, [review.id], provenance) == []
    supported = connection.execute(
        text("SELECT aspects_supported FROM review_analysis WHERE review_id = :id"),
        {"id": review.id},
    ).scalar_one()
    assert supported is False
    other = AnalyzerVersion("llm", "model-b", "v1")
    aspect = AspectSentiment(aspect="taste", polarity="positive", evidence_span="good food")
    full = ReviewAnalysis(review_id=review.id, overall_sentiment="positive", aspects=[aspect])
    assert save_results(connection, [review], [full], other) == 1
    aspect_count = connection.execute(
        text(
            "SELECT count(*) FROM review_aspects a JOIN review_analysis r ON r.id = a.analysis_id "
            "WHERE r.review_id = :id"
        ),
        {"id": review.id},
    ).scalar_one()
    assert aspect_count == 1


def test_persistence_rejects_changed_review(stored_review):
    connection, review = stored_review
    connection.execute(
        text("UPDATE reviews SET text = 'changed' WHERE id = :id"), {"id": review.id}
    )
    with pytest.raises(ValueError, match="missing or changed"):
        save_results(
            connection,
            [review],
            [ReviewAnalysis(review_id=review.id)],
            AnalyzerVersion("x", "y", "z"),
        )


def test_pending_rejects_changed_text_even_if_content_hash_is_unchanged(stored_review):
    connection, review = stored_review
    provenance = AnalyzerVersion("x", "y", "z")
    save_results(connection, [review], [ReviewAnalysis(review_id=review.id)], provenance)
    connection.execute(
        text("UPDATE reviews SET text = 'changed' WHERE id = :id"), {"id": review.id}
    )
    with pytest.raises(ValueError, match="different review content"):
        pending_reviews(connection, [review.id], provenance)
