from sqlalchemy import Connection, text

from analysis.absa import AnalyzerVersion, Review, ReviewAnalysis, review_fingerprint


def save_results(
    connection: Connection,
    reviews: list[Review],
    results: list[ReviewAnalysis],
    provenance: AnalyzerVersion,
) -> int:
    inputs = {review.id: review for review in reviews}
    if len(inputs) != len(reviews) or len(results) != len(reviews):
        raise ValueError("Review and result counts must match")
    if len({result.review_id for result in results}) != len(results):
        raise ValueError("Result IDs must be unique")
    if {result.review_id for result in results} != set(inputs):
        raise ValueError("Result IDs must match review IDs")
    saved = 0
    for result in results:
        review = inputs[result.review_id]
        row = connection.execute(
            text("SELECT content_hash FROM reviews WHERE id = :id AND text = :text FOR UPDATE"),
            {"id": review.id, "text": review.text},
        ).one_or_none()
        if row is None:
            raise ValueError("Review is missing or changed since analysis")
        for aspect in result.aspects or []:
            if aspect.evidence_span not in review.text:
                raise ValueError("Evidence must be an exact substring of the review")
        params = {
            "review_id": review.id,
            "analyzer": provenance.analyzer,
            "model": provenance.model,
            "version": provenance.version,
            "review_hash": review_fingerprint(review.text),
            "overall_sentiment": result.overall_sentiment,
            "dialect": result.dialect,
            "is_sarcastic": result.is_sarcastic,
            "summary_ar": result.summary_ar,
            "aspects_supported": result.aspects is not None,
        }
        analysis_id = connection.execute(
            text(
                "INSERT INTO review_analysis (review_id, analyzer, model, version, review_hash, "
                "overall_sentiment, dialect, is_sarcastic, summary_ar, aspects_supported) "
                "VALUES (:review_id, :analyzer, :model, :version, :review_hash, "
                ":overall_sentiment, :dialect, :is_sarcastic, :summary_ar, :aspects_supported) "
                "ON CONFLICT (review_id, analyzer, model, version) DO NOTHING RETURNING id"
            ),
            params,
        ).scalar_one_or_none()
        if analysis_id is None:
            existing_hash = connection.execute(
                text(
                    "SELECT review_hash FROM review_analysis WHERE review_id = :review_id "
                    "AND analyzer = :analyzer AND model = :model AND version = :version"
                ),
                params,
            ).scalar_one()
            if existing_hash != params["review_hash"]:
                raise ValueError("Existing analysis is for different review content")
            continue
        for aspect in result.aspects or []:
            connection.execute(
                text(
                    "INSERT INTO review_aspects "
                    "(analysis_id, aspect, polarity, intensity, evidence_span) "
                    "VALUES (:analysis_id, :aspect, :polarity, :intensity, :evidence_span)"
                ),
                {"analysis_id": analysis_id, **aspect.model_dump()},
            )
        saved += 1
    return saved
