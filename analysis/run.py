import argparse

from sqlalchemy import Connection, text

from analysis.absa import AnalyzerVersion, Review, analyze_batch, review_fingerprint
from analysis.factory import create_analyzer
from analysis.store import save_results
from core.clients import get_engine
from core.settings import settings


def pending_reviews(
    connection: Connection, ids: list[int], provenance: AnalyzerVersion
) -> list[Review]:
    if len(set(ids)) != len(ids):
        raise ValueError("Review IDs must be unique")
    reviews = []
    for review_id in ids:
        row = connection.execute(
            text("SELECT id, text, content_hash FROM reviews WHERE id = :id"), {"id": review_id}
        ).one_or_none()
        if row is None:
            raise ValueError(f"Review {review_id} does not exist")
        existing = connection.execute(
            text(
                "SELECT review_hash FROM review_analysis WHERE review_id = :review_id "
                "AND analyzer = :analyzer AND model = :model AND version = :version"
            ),
            {
                "review_id": review_id,
                "analyzer": provenance.analyzer,
                "model": provenance.model,
                "version": provenance.version,
            },
        ).scalar_one_or_none()
        if existing is not None and existing != review_fingerprint(row.text):
            raise ValueError("Existing analysis is for different review content")
        if existing is None:
            reviews.append(Review(id=row.id, text=row.text))
    return reviews


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Analyze selected review IDs using the configured provider"
    )
    parser.add_argument("--review-id", type=int, action="append", required=True)
    args = parser.parse_args()
    analyzer = create_analyzer(settings)
    if len(args.review_id) > analyzer.max_batch_size:
        parser.error(f"Select at most {analyzer.max_batch_size} reviews")
    provenance = analyzer.provenance
    engine = get_engine()
    with engine.connect() as connection:
        reviews = pending_reviews(connection, args.review_id, provenance)
    if not reviews:
        print("All selected reviews have already been analyzed with this model and prompt")
        return
    results = analyze_batch(analyzer, reviews)
    with engine.begin() as connection:
        saved = save_results(connection, reviews, results, provenance)
    print(f"Analyzed {len(reviews)} reviews; saved {saved} new results")


if __name__ == "__main__":
    main()
