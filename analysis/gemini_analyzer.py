import json
from pathlib import Path
from typing import Any

from google import genai
from pydantic import BaseModel, ConfigDict

from analysis.absa import (
    AnalysisCapabilities,
    AnalyzerVersion,
    AspectSentiment,
    Dialect,
    Polarity,
    Review,
    ReviewAnalysis,
)

PROMPT_VERSION = "absa_v1"
PROMPT = (Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.txt").read_text(encoding="utf-8")
MAX_BATCH_SIZE = 20


class GeminiReviewAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    review_id: int
    overall_sentiment: Polarity
    aspects: list[AspectSentiment]
    dialect: Dialect
    is_sarcastic: bool
    summary_ar: str


class GeminiBatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    reviews: list[GeminiReviewAnalysis]


class GeminiAnalyzer:
    max_batch_size = MAX_BATCH_SIZE
    capabilities = AnalysisCapabilities(
        overall_sentiment=True,
        aspects=True,
        dialect=True,
        is_sarcastic=True,
        summary_ar=True,
    )

    def __init__(self, model: str, api_key: str = "", client: Any = None):
        if not model.strip():
            raise ValueError("Set ABSA_MODEL to a supported Gemini model")
        if client is None and not api_key:
            raise ValueError("Set GEMINI_API_KEY to use the Gemini analyzer")
        self.model = model
        self.provenance = AnalyzerVersion("gemini", model, PROMPT_VERSION)
        self.client = client if client is not None else genai.Client(api_key=api_key)

    def analyze(self, reviews: list[Review]) -> list[ReviewAnalysis]:
        if not reviews:
            return []
        if len(reviews) > MAX_BATCH_SIZE:
            raise ValueError(f"Batch cannot exceed {MAX_BATCH_SIZE} reviews")
        batch = self._request(reviews, PROMPT)
        inputs = {review.id: review for review in reviews}
        result_ids = [item.review_id for item in batch.reviews]
        if (
            len(inputs) != len(reviews)
            or len(result_ids) != len(inputs)
            or set(result_ids) != set(inputs)
        ):
            raise ValueError("Analyzer must return exactly one result per review")

        results = {}
        retry_reviews = []
        for item in batch.reviews:
            names = [aspect.aspect for aspect in item.aspects]
            invalid_evidence = any(
                aspect.evidence_span not in inputs[item.review_id].text for aspect in item.aspects
            )
            if len(names) != len(set(names)) or invalid_evidence:
                retry_reviews.append(inputs[item.review_id])
            else:
                results[item.review_id] = ReviewAnalysis.model_validate(item.model_dump())

        if retry_reviews:
            retry_prompt = (
                PROMPT + "\nReturn each aspect name at most once per review. "
                "Copy each evidence_span exactly from that review."
            )
            retry_batch = self._request(retry_reviews, retry_prompt)
            retry_ids = [item.review_id for item in retry_batch.reviews]
            expected_ids = {review.id for review in retry_reviews}
            if len(retry_ids) != len(expected_ids) or set(retry_ids) != expected_ids:
                raise ValueError("Analyzer must return exactly one result per review")
            for item in retry_batch.reviews:
                results[item.review_id] = ReviewAnalysis.model_validate(item.model_dump())
        return [results[review.id] for review in reviews]

    def _request(self, reviews: list[Review], prompt: str) -> GeminiBatch:
        payload = json.dumps([review.model_dump() for review in reviews], ensure_ascii=False)
        response = self.client.models.generate_content(
            model=self.model,
            contents=[{"role": "user", "parts": [{"text": payload}]}],
            config={
                "system_instruction": prompt,
                "response_mime_type": "application/json",
                "response_json_schema": GeminiBatch.model_json_schema(),
                "max_output_tokens": 8192,
            },
        )
        text = getattr(response, "text", None)
        if not text:
            raise ValueError("Gemini did not return complete structured text")
        try:
            return GeminiBatch.model_validate_json(text)
        except Exception as exc:
            raise ValueError("Gemini returned malformed structured output") from exc
