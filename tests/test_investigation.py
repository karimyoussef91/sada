import uuid
from datetime import UTC, date, datetime

from sqlalchemy import text

from agent.investigate import _critic, run_investigation
from agent.schemas import InvestigationEvidence
from core.clients import get_engine


def test_critic_abstains_without_supporting_evidence():
    state = {
        "hypotheses": [],
        "evidence": InvestigationEvidence().model_dump(mode="json"),
    }
    result = _critic(state)
    assert result["critic"]["supported"] is False
    assert "Insufficient evidence" in result["critic"]["reason"]


def test_investigation_persists_evidence_backed_report():
    engine = get_engine()
    with engine.connect() as connection:
        transaction = connection.begin()
        brand_id = connection.execute(
            text("INSERT INTO brands (name) VALUES (:name) RETURNING id"),
            {"name": f"investigation-test-{uuid.uuid4().hex}"},
        ).scalar_one()
        branch_id = connection.execute(
            text(
                "INSERT INTO branches (brand_id, name, city) "
                "VALUES (:brand_id, 'test-branch', 'Cairo') RETURNING id"
            ),
            {"brand_id": brand_id},
        ).scalar_one()
        other_id = connection.execute(
            text(
                "INSERT INTO branches (brand_id, name, city) "
                "VALUES (:brand_id, 'comparison-branch', 'Cairo') RETURNING id"
            ),
            {"brand_id": brand_id},
        ).scalar_one()
        source_id = connection.execute(
            text(
                "INSERT INTO sources (kind) VALUES (:kind) "
                "ON CONFLICT (kind) DO UPDATE SET kind = EXCLUDED.kind RETURNING id"
            ),
            {"kind": "investigation_test"},
        ).scalar_one()

        test_suffix = uuid.uuid4().hex
        review_id = connection.execute(
            text(
                "INSERT INTO reviews (branch_id, source_id, external_id, content_hash, "
                "rating, rating_raw, rating_scale, text, created_at) "
                "VALUES (:branch_id, :source_id, :external_id, :content_hash, "
                "2, '2', '1-5', :text, :created_at) "
                "RETURNING id"
            ),
            {
                "branch_id": branch_id,
                "source_id": source_id,
                "external_id": f"investigation-review-{test_suffix}",
                "content_hash": f"investigation-hash-{test_suffix}",
                "text": "التوصيل تأخر والدليفري بارد",
                "created_at": datetime(2026, 10, 15, tzinfo=UTC),
            },
        ).scalar_one()
        analysis_id = connection.execute(
            text(
                "INSERT INTO review_analysis (review_id, analyzer, model, version, "
                "review_hash, overall_sentiment, dialect, is_sarcastic, summary_ar, "
                "aspects_supported) "
                "VALUES (:review_id, 'test', 'test-model', 'v1', 'review-hash', "
                "'negative', 'egyptian', false, 'تأخر التوصيل', true) "
                "RETURNING id"
            ),
            {"review_id": review_id},
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO review_aspects (analysis_id, aspect, polarity, evidence_span) "
                "VALUES (:analysis_id, 'delivery', 'negative', 'التوصيل تأخر')"
            ),
            {"analysis_id": analysis_id},
        )

        connection.execute(
            text(
                "INSERT INTO reviews (branch_id, source_id, external_id, content_hash, "
                "rating, rating_raw, rating_scale, text, created_at) "
                "VALUES (:branch_id, :source_id, :external_id, :content_hash, "
                "5, '5', '1-5', 'خدمة ممتازة', :created_at) "
                "RETURNING id"
            ),
            {
                "branch_id": other_id,
                "source_id": source_id,
                "external_id": f"comparison-review-{test_suffix}",
                "content_hash": f"comparison-hash-{test_suffix}",
                "created_at": datetime(2026, 10, 15, tzinfo=UTC),
            },
        ).scalar_one()

        result = run_investigation(
            connection,
            branch_id,
            date(2026, 10, 1),
            date(2026, 10, 31),
            "delivery",
        )

        persisted = (
            connection.execute(
                text("SELECT report_md, steps_json FROM investigations WHERE id = :id"),
                {"id": result["investigation_id"]},
            )
            .mappings()
            .one()
        )

        transaction.rollback()

    assert persisted["report_md"]
    assert "التوصيل تأخر" in persisted["report_md"]
    assert persisted["steps_json"]
    report = result["report"]
    assert report["status"] == "supported"
    assert report["evidence"]["review_quotes"][0]["quote"] == "التوصيل تأخر"
    assert set(report["hypotheses"][0]["evidence_ids"]) == {
        report["evidence"]["aspect_metrics"][0]["evidence_id"],
        report["evidence"]["review_quotes"][0]["evidence_id"],
    }
    assert report["critic"]["supported"] is True
