import json
from types import SimpleNamespace

import anthropic
import httpx
import httpx2
import pytest
from google import genai
from pydantic import ValidationError

from analysis.absa import (
    AnalysisCapabilities,
    AnalyzerVersion,
    AspectSentiment,
    Review,
    ReviewAnalysis,
    analyze_batch,
)
from analysis.anthropic_analyzer import AnthropicAnalyzer
from analysis.factory import create_analyzer
from analysis.gemini_analyzer import GeminiAnalyzer
from core.settings import Settings


class FakeAnalyzer:
    capabilities = AnalysisCapabilities(overall_sentiment=True)

    def analyze(self, reviews):
        return [
            ReviewAnalysis(review_id=review.id, overall_sentiment="positive") for review in reviews
        ]


def test_overall_only_classifier_does_not_invent_aspects():
    results = analyze_batch(FakeAnalyzer(), [Review(id=1, text="جيد")])
    assert results[0].overall_sentiment == "positive"
    assert results[0].aspects is None


def test_batch_rejects_duplicate_and_missing_ids():
    review = Review(id=1, text="good")
    with pytest.raises(ValueError, match="unique"):
        analyze_batch(FakeAnalyzer(), [review, review])

    class Missing(FakeAnalyzer):
        def analyze(self, reviews):
            return []

    with pytest.raises(ValueError, match="exactly one"):
        analyze_batch(Missing(), [review])


def test_rejects_unsupported_or_hallucinated_evidence():
    class AspectAnalyzer:
        capabilities = AnalysisCapabilities(aspects=True)

        def analyze(self, reviews):
            return [
                ReviewAnalysis(
                    review_id=1,
                    aspects=[
                        AspectSentiment(
                            aspect="taste", polarity="positive", evidence_span="not in review"
                        )
                    ],
                )
            ]

    with pytest.raises(ValueError, match="exact substring"):
        analyze_batch(AspectAnalyzer(), [Review(id=1, text="good food")])
    with pytest.raises(ValidationError):
        ReviewAnalysis(review_id=1, overall_sentiment="unsupported")


def test_anthropic_adapter_uses_structured_batch_without_network():
    expected = {
        "reviews": [
            {
                "review_id": 1,
                "overall_sentiment": "mixed",
                "aspects": [
                    {
                        "aspect": "taste",
                        "polarity": "positive",
                        "intensity": 2,
                        "evidence_span": "الأكل ممتاز",
                    },
                    {
                        "aspect": "delivery",
                        "polarity": "negative",
                        "intensity": 2,
                        "evidence_span": "التوصيل متأخر",
                    },
                ],
                "dialect": "egyptian",
                "is_sarcastic": False,
                "summary_ar": "الطعام جيد والتوصيل متأخر",
            }
        ]
    }

    def handle(request):
        payload = json.loads(request.content)
        assert payload["output_config"]["format"]["type"] == "json_schema"
        assert json.loads(payload["messages"][0]["content"]) == [
            {"id": 1, "text": "الأكل ممتاز بس التوصيل متأخر"}
        ]
        return httpx2.Response(
            200,
            json={
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "model": "test-model",
                "content": [{"type": "text", "text": json.dumps(expected, ensure_ascii=False)}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 10, "output_tokens": 10},
            },
        )

    client = anthropic.Anthropic(
        api_key="test", http_client=httpx2.Client(transport=httpx2.MockTransport(handle))
    )
    analyzer = AnthropicAnalyzer(model="test-model", client=client)
    result = analyze_batch(analyzer, [Review(id=1, text="الأكل ممتاز بس التوصيل متأخر")])
    assert [aspect.aspect for aspect in result[0].aspects] == ["taste", "delivery"]


def test_anthropic_requires_explicit_model_and_key():
    with pytest.raises(ValueError, match="ABSA_MODEL"):
        AnthropicAnalyzer(model="")
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        AnthropicAnalyzer(model="test")
    with pytest.raises(ValueError, match="Unsupported"):
        create_analyzer(Settings(llm_provider="unsupported", _env_file=None))


def test_gemini_adapter_uses_structured_json_without_network():
    expected = {
        "reviews": [
            {
                "review_id": 1,
                "overall_sentiment": "mixed",
                "aspects": [
                    {
                        "aspect": "taste",
                        "polarity": "positive",
                        "intensity": 2,
                        "evidence_span": "الأكل ممتاز",
                    },
                    {
                        "aspect": "delivery",
                        "polarity": "negative",
                        "intensity": 2,
                        "evidence_span": "التوصيل متأخر",
                    },
                ],
                "dialect": "egyptian",
                "is_sarcastic": False,
                "summary_ar": "الطعام جيد والتوصيل متأخر",
            }
        ]
    }

    class Models:
        def generate_content(self, *, model, contents, config):
            assert model == "gemini-test"
            assert config["response_mime_type"] == "application/json"
            assert config["system_instruction"]
            assert json.loads(contents[0]["parts"][0]["text"])[0]["id"] == 1
            return SimpleNamespace(text=json.dumps(expected, ensure_ascii=False))

    analyzer = GeminiAnalyzer(model="gemini-test", client=SimpleNamespace(models=Models()))
    result = analyze_batch(analyzer, [Review(id=1, text="الأكل ممتاز بس التوصيل متأخر")])
    assert [aspect.aspect for aspect in result[0].aspects] == ["taste", "delivery"]


def test_gemini_retries_only_reviews_with_duplicate_aspects():
    def item(review_id, aspects):
        return {
            "review_id": review_id,
            "overall_sentiment": "positive",
            "aspects": aspects,
            "dialect": "unknown",
            "is_sarcastic": False,
            "summary_ar": "good",
        }

    aspect = {
        "aspect": "taste",
        "polarity": "positive",
        "intensity": 2,
        "evidence_span": "good food",
    }
    calls = []

    class Models:
        def generate_content(self, *, model, contents, config):
            reviews = json.loads(contents[0]["parts"][0]["text"])
            calls.append([review["id"] for review in reviews])
            if len(calls) == 1:
                result = [item(1, [aspect, aspect]), item(2, [aspect])]
            else:
                result = [item(1, [aspect])]
            return SimpleNamespace(text=json.dumps({"reviews": result}))

    analyzer = GeminiAnalyzer(model="gemini-test", client=SimpleNamespace(models=Models()))
    results = analyze_batch(
        analyzer, [Review(id=1, text="good food"), Review(id=2, text="good food")]
    )

    assert calls == [[1, 2], [1]]
    assert [result.review_id for result in results] == [1, 2]
    assert len(results[0].aspects) == 1


def test_gemini_retries_only_reviews_with_invalid_evidence():
    calls = []

    class Models:
        def generate_content(self, *, model, contents, config):
            reviews = json.loads(contents[0]["parts"][0]["text"])
            calls.append([review["id"] for review in reviews])
            return SimpleNamespace(
                text=json.dumps(
                    {
                        "reviews": [
                            {
                                "review_id": review["id"],
                                "overall_sentiment": "positive",
                                "aspects": [
                                    {
                                        "aspect": "taste",
                                        "polarity": "positive",
                                        "intensity": 2,
                                        "evidence_span": (
                                            "invented"
                                            if len(calls) == 1 and review["id"] == 1
                                            else "good food"
                                        ),
                                    }
                                ],
                                "dialect": "unknown",
                                "is_sarcastic": False,
                                "summary_ar": "good",
                            }
                            for review in reviews
                        ]
                    }
                )
            )

    analyzer = GeminiAnalyzer(model="gemini-test", client=SimpleNamespace(models=Models()))
    results = analyze_batch(
        analyzer, [Review(id=1, text="good food"), Review(id=2, text="good food")]
    )
    assert calls == [[1, 2], [1]]
    assert [result.review_id for result in results] == [1, 2]
    assert results[0].aspects[0].evidence_span == "good food"


@pytest.mark.parametrize("retry_problem", ["duplicate", "wrong_id", "bad_evidence"])
def test_gemini_rejects_invalid_retry_without_further_calls(retry_problem):
    aspect = {
        "aspect": "taste",
        "polarity": "positive",
        "intensity": 2,
        "evidence_span": "good food",
    }
    calls = []

    class Models:
        def generate_content(self, *, model, contents, config):
            calls.append(1)
            item = {
                "review_id": 1,
                "overall_sentiment": "positive",
                "aspects": [aspect, aspect],
                "dialect": "unknown",
                "is_sarcastic": False,
                "summary_ar": "good",
            }
            if len(calls) == 2:
                if retry_problem == "wrong_id":
                    item["review_id"] = 2
                elif retry_problem == "bad_evidence":
                    item["aspects"] = [{**aspect, "evidence_span": "not present"}]
            return SimpleNamespace(text=json.dumps({"reviews": [item]}))

    analyzer = GeminiAnalyzer(model="gemini-test", client=SimpleNamespace(models=Models()))
    with pytest.raises(ValueError):
        analyze_batch(analyzer, [Review(id=1, text="good food")])
    assert len(calls) == 2


def test_gemini_requires_explicit_model_and_key():
    with pytest.raises(ValueError, match="ABSA_MODEL"):
        GeminiAnalyzer(model="")
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        GeminiAnalyzer(model="gemini-test")
    factory = create_analyzer(
        Settings(
            llm_provider="gemini", absa_model="gemini-test", gemini_api_key="test", _env_file=None
        )
    )
    assert factory.provenance.analyzer == "gemini"


def test_gemini_sdk_serializes_json_schema_without_network():
    expected = {
        "reviews": [
            {
                "review_id": 1,
                "overall_sentiment": "positive",
                "aspects": [
                    {
                        "aspect": "taste",
                        "polarity": "positive",
                        "intensity": 2,
                        "evidence_span": "good food",
                    }
                ],
                "dialect": "unknown",
                "is_sarcastic": False,
                "summary_ar": "الطعام جيد",
            }
        ]
    }

    def handle(request):
        payload = json.loads(request.content)
        generation_config = payload["generationConfig"]
        assert "responseSchema" not in generation_config
        schema = generation_config["responseJsonSchema"]
        assert schema["additionalProperties"] is False
        assert "reviews" in schema["properties"]
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"text": json.dumps(expected)}]},
                        "finishReason": "STOP",
                    }
                ]
            },
        )

    client = genai.Client(
        api_key="test-key",
        http_options={"client_args": {"transport": httpx.MockTransport(handle)}},
    )
    analyzer = GeminiAnalyzer(model="gemini-test", client=client)
    result = analyze_batch(analyzer, [Review(id=1, text="good food")])
    assert result[0].aspects[0].evidence_span == "good food"


def test_installed_analyzer_plugin_is_selectable(monkeypatch):
    class PluginAnalyzer(FakeAnalyzer):
        max_batch_size = 8
        provenance = AnalyzerVersion("camelbert", "test-model", "v1")

    class Plugin:
        def load(self):
            return lambda settings: PluginAnalyzer()

    def find_plugins(*, group, name):
        assert group == "sada.sentiment_analyzers"
        return [Plugin()] if name == "camelbert" else []

    monkeypatch.setattr("analysis.factory.entry_points", find_plugins)
    analyzer = create_analyzer(Settings(llm_provider="camelbert", _env_file=None))
    assert analyze_batch(analyzer, [Review(id=1, text="جيد")])[0].aspects is None
