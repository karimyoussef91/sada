import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import text

from agent.investigate import (
    _generate_ranked_hypotheses,
    _reason,
    _regather,
)
from agent.llm import (
    AnthropicLLM,
    DisabledLLM,
    GeminiLLM,
    InvestigationLLMResponse,
    create_investigation_llm,
)
from agent.schemas import (
    AspectMetricEvidence,
    InvestigationEvidence,
    InvestigationHypothesis,
)
from agent.tools import compare_competitor_branches, detect_change_point, keyword_search_reviews
from core.clients import get_engine
from core.settings import Settings


class FakeReasoner:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error

    def reason(self, evidence, context, aspect, timeout_seconds, max_tokens):
        if self.error:
            raise self.error
        return self.response


def test_generate_ranked_hypotheses_is_bounded_and_cited():
    evidence = InvestigationEvidence(
        aspect_metrics=[
            AspectMetricEvidence(
                evidence_id="metric:delivery:2026-01-01:2026-01-31",
                aspect="delivery",
                before_period_start=date(2025, 12, 1),
                before_period_end=date(2025, 12, 31),
                current_period_start=date(2026, 1, 1),
                current_period_end=date(2026, 1, 31),
                before_negative_ratio=0.1,
                current_negative_ratio=0.4,
                delta=0.3,
                before_volume=20,
                current_volume=25,
            ),
            AspectMetricEvidence(
                evidence_id="metric:taste:2026-01-01:2026-01-31",
                aspect="taste",
                before_period_start=date(2025, 12, 1),
                before_period_end=date(2025, 12, 31),
                current_period_start=date(2026, 1, 1),
                current_period_end=date(2026, 1, 31),
                before_negative_ratio=0.2,
                current_negative_ratio=0.35,
                delta=0.15,
                before_volume=20,
                current_volume=20,
            ),
        ],
    )
    hypotheses = _generate_ranked_hypotheses(evidence)
    assert len(hypotheses) <= 3
    assert [item.aspect for item in hypotheses] == ["delivery", "taste"]
    assert all(set(item.evidence_ids) <= evidence.evidence_ids for item in hypotheses)


def test_reasoner_failure_falls_back_to_deterministic_state():
    state = {
        "branch_id": 1,
        "period_start": date(2026, 1, 1),
        "period_end": date(2026, 1, 31),
        "aspect": "delivery",
        "evidence": InvestigationEvidence().model_dump(mode="json"),
        "hypotheses": [],
    }
    result = _reason(state, FakeReasoner(error=TimeoutError("timeout")))
    assert result["llm_response"] is None
    assert result["step_trace"][-1]["step"] == "reason"


def test_fake_reasoner_response_is_citation_filtered():
    evidence = InvestigationEvidence(
        aspect_metrics=[
            AspectMetricEvidence(
                evidence_id="metric:delivery:2026-01-01:2026-01-31",
                aspect="delivery",
                before_period_start=date(2025, 12, 1),
                before_period_end=date(2025, 12, 31),
                current_period_start=date(2026, 1, 1),
                current_period_end=date(2026, 1, 31),
                before_negative_ratio=0.1,
                current_negative_ratio=0.3,
                delta=0.2,
                before_volume=20,
                current_volume=20,
            )
        ]
    )
    reasoner = FakeReasoner(
        InvestigationLLMResponse(
            hypotheses=[
                InvestigationHypothesis(
                    hypothesis_id="h1",
                    aspect="delivery",
                    statement="صياغة عربية مدعومة",
                    evidence_ids=["metric:delivery:2026-01-01:2026-01-31"],
                    confidence="medium",
                )
            ],
            summary_ar="يوجد ارتفاع مدعوم.",
            recommendation_ar="راجع التوصيل.",
            follow_up_kpi="نسبة الشكاوى السلبية",
        )
    )
    state = {
        "branch_id": 1,
        "period_start": date(2026, 1, 1),
        "period_end": date(2026, 1, 31),
        "aspect": "delivery",
        "evidence": evidence.model_dump(mode="json"),
        "hypotheses": [],
    }
    result = _reason(state, reasoner)
    assert result["llm_response"]["summary_ar"] == "يوجد ارتفاع مدعوم."
    assert set(result["llm_response"]["hypotheses"][0]["evidence_ids"]) <= evidence.evidence_ids


def test_gemini_reasoner_serializes_date_context_and_calls_provider():
    calls = []

    class Models:
        def generate_content(self, *, model, contents, config):
            calls.append((model, json.loads(contents[0]["parts"][0]["text"]), config))
            return SimpleNamespace(text=json.dumps({"summary_ar": "تم تحليل الأدلة."}))

    reasoner = GeminiLLM("gemini-test", "test-key", client=SimpleNamespace(models=Models()))
    result = reasoner.reason(
        InvestigationEvidence(),
        {
            "branch_id": 55,
            "period_start": date(2026, 10, 12),
            "period_end": date(2026, 11, 8),
        },
        "delivery",
        30,
        1024,
    )

    assert result is not None
    assert result.summary_ar == "تم تحليل الأدلة."
    assert len(calls) == 1
    model, payload, config = calls[0]
    assert model == "gemini-test"
    assert payload["context"]["period_start"] == "2026-10-12"
    assert payload["context"]["period_end"] == "2026-11-08"
    assert config["response_mime_type"] == "application/json"


def test_anthropic_reasoner_serializes_date_context_and_calls_provider():
    calls = []

    class Messages:
        def parse(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(
                stop_reason="end_turn",
                parsed_output=InvestigationLLMResponse(summary_ar="تم تحليل الأدلة."),
            )

    reasoner = AnthropicLLM("claude-test", "test-key", client=SimpleNamespace(messages=Messages()))
    result = reasoner.reason(
        InvestigationEvidence(),
        {
            "branch_id": 55,
            "period_start": date(2026, 10, 12),
            "period_end": date(2026, 11, 8),
        },
        "delivery",
        30,
        1024,
    )

    assert result is not None
    assert result.summary_ar == "تم تحليل الأدلة."
    assert json.loads(calls[0]["messages"][0]["content"])["context"]["period_start"] == (
        "2026-10-12"
    )


def test_investigation_llm_factory_requires_opt_in_and_uses_configured_model(monkeypatch):
    config = Settings(
        llm_provider="gemini",
        gemini_api_key="test-key",
        investigation_llm_enabled=False,
        investigation_llm_model="gemini-investigation-test",
        _env_file=None,
    )
    assert isinstance(create_investigation_llm(config), DisabledLLM)

    config.investigation_llm_enabled = True
    monkeypatch.setattr("agent.llm.genai.Client", lambda api_key: SimpleNamespace())
    reasoner = create_investigation_llm(config)

    assert isinstance(reasoner, GeminiLLM)
    assert reasoner.model == "gemini-investigation-test"


def test_regather_is_bounded_and_adds_quoted_evidence():
    engine = get_engine()
    with engine.connect() as connection:
        transaction = connection.begin()
        brand_id = connection.execute(
            text("INSERT INTO brands (name) VALUES (:name) RETURNING id"),
            {"name": f"regather-{uuid4().hex}"},
        ).scalar_one()
        branch_id = connection.execute(
            text(
                "INSERT INTO branches (brand_id, name, city) "
                "VALUES (:brand_id, 'A', 'Cairo') RETURNING id"
            ),
            {"brand_id": brand_id},
        ).scalar_one()
        source_id = connection.execute(
            text("INSERT INTO sources (kind) VALUES (:kind) RETURNING id"),
            {"kind": f"regather-{uuid4().hex}"},
        ).scalar_one()
        review_id = connection.execute(
            text(
                "INSERT INTO reviews (branch_id, source_id, external_id, content_hash, rating, "
                "rating_raw, rating_scale, text, created_at) VALUES (:branch_id, :source_id, "
                ":external_id, :content_hash, 2, '2', '1-5', "
                "'التوصيل تأخر جداً', :created_at) RETURNING id"
            ),
            {
                "branch_id": branch_id,
                "source_id": source_id,
                "external_id": uuid4().hex,
                "content_hash": uuid4().hex,
                "created_at": datetime(2026, 1, 15, tzinfo=UTC),
            },
        ).scalar_one()
        analysis_id = connection.execute(
            text(
                "INSERT INTO review_analysis "
                "(review_id, analyzer, model, version, review_hash, aspects_supported) "
                "VALUES (:review_id, 'test', 'test', 'v1', 'hash', true) RETURNING id"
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
        state = {
            "branch_id": branch_id,
            "period_start": date(2026, 1, 1),
            "period_end": date(2026, 1, 31),
            "aspect": "delivery",
            "metric_input": {
                "current_period_start": date(2026, 1, 1),
                "current_period_end": date(2026, 1, 31),
            },
            "evidence": InvestigationEvidence().model_dump(mode="json"),
            "hypotheses": [],
            "regather_attempts": 0,
        }
        first = _regather(connection, state)
        second = _regather(connection, first)
        transaction.rollback()
    assert first["regather_attempts"] == 1
    assert second["regather_attempts"] == 2
    evidence = InvestigationEvidence.model_validate(second["evidence"])
    assert evidence.keyword_search or evidence.review_quotes


def test_change_point_and_keyword_search_tools():
    engine = get_engine()
    with engine.connect() as connection:
        transaction = connection.begin()
        brand_id = connection.execute(
            text("INSERT INTO brands (name) VALUES (:name) RETURNING id"),
            {"name": f"tools-{uuid4().hex}"},
        ).scalar_one()
        branch_id = connection.execute(
            text(
                "INSERT INTO branches (brand_id, name, city) "
                "VALUES (:brand_id, 'A', 'Cairo') RETURNING id"
            ),
            {"brand_id": brand_id},
        ).scalar_one()
        for index in range(8):
            connection.execute(
                text(
                    "INSERT INTO branch_metrics "
                    "(branch_id, period_start, metric, aspect, value, volume) "
                    "VALUES (:branch_id, :period_start, 'negative_ratio', 'delivery', :value, 20)"
                ),
                {
                    "branch_id": branch_id,
                    "period_start": datetime(2026, 1, 1, tzinfo=UTC) + timedelta(weeks=index),
                    "value": 0.2 if index < 4 else 0.5,
                },
            )
        change = detect_change_point(connection, branch_id, "negative_ratio", "delivery")
        assert change["change_points"]

        source_id = connection.execute(
            text("INSERT INTO sources (kind) VALUES (:kind) RETURNING id"),
            {"kind": f"keyword-{uuid4().hex}"},
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO reviews (branch_id, source_id, external_id, content_hash, rating, "
                "rating_raw, rating_scale, text, created_at) VALUES (:branch_id, :source_id, "
                ":external_id, :content_hash, 2, '2', '1-5', 'التوصيل تأخر', :created_at)"
            ),
            {
                "branch_id": branch_id,
                "source_id": source_id,
                "external_id": uuid4().hex,
                "content_hash": uuid4().hex,
                "created_at": datetime(2026, 2, 1, tzinfo=UTC),
            },
        )
        keyword = keyword_search_reviews(
            connection,
            branch_id,
            ["توصيل", "تأخر"],
            date(2026, 1, 1),
            date(2026, 2, 28),
        )
        transaction.rollback()
    assert keyword["evidence"]


def test_nearby_competitor_tool_is_bounded():
    engine = get_engine()
    with engine.connect() as connection:
        transaction = connection.begin()
        parent_brand = connection.execute(
            text("INSERT INTO brands (name) VALUES (:name) RETURNING id"),
            {"name": f"parent-{uuid4().hex}"},
        ).scalar_one()
        main = connection.execute(
            text(
                "INSERT INTO branches (brand_id, name, city, lat, lng) "
                "VALUES (:brand_id, 'Main', 'Cairo', 30.0444, 31.2357) RETURNING id"
            ),
            {"brand_id": parent_brand},
        ).scalar_one()
        competitor_brand = connection.execute(
            text("INSERT INTO brands (name, is_competitor) VALUES (:name, true) RETURNING id"),
            {"name": f"competitor-{uuid4().hex}"},
        ).scalar_one()
        competitor = connection.execute(
            text(
                "INSERT INTO branches (brand_id, name, city, lat, lng) "
                "VALUES (:brand_id, 'Nearby', 'Cairo', 30.0500, 31.2400) RETURNING id"
            ),
            {"brand_id": competitor_brand},
        ).scalar_one()
        source_id = connection.execute(
            text("INSERT INTO sources (kind) VALUES (:kind) RETURNING id"),
            {"kind": f"competitor-{uuid4().hex}"},
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO reviews (branch_id, source_id, external_id, content_hash, rating, "
                "rating_raw, rating_scale, text, created_at) VALUES (:branch_id, :source_id, "
                ":external_id, :content_hash, 4, '4', '1-5', 'good', :created_at)"
            ),
            {
                "branch_id": competitor,
                "source_id": source_id,
                "external_id": uuid4().hex,
                "content_hash": uuid4().hex,
                "created_at": datetime(2026, 1, 15, tzinfo=UTC),
            },
        )
        result = compare_competitor_branches(
            connection,
            main,
            date(2026, 1, 1),
            date(2026, 1, 31),
            radius_km=25,
        )
        transaction.rollback()
    assert len(result["branches"]) == 1
