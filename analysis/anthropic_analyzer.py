import json
from pathlib import Path
from typing import Any

import anthropic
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


class LLMReviewAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    review_id: int
    overall_sentiment: Polarity
    aspects: list[AspectSentiment]
    dialect: Dialect
    is_sarcastic: bool
    summary_ar: str


class LLMBatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    reviews: list[LLMReviewAnalysis]


class AnthropicAnalyzer:
    max_batch_size = MAX_BATCH_SIZE
    capabilities = AnalysisCapabilities(
        overall_sentiment=True, aspects=True, dialect=True, is_sarcastic=True, summary_ar=True
    )

    def __init__(self, model: str, api_key: str = "", client: Any = None):
        if not model.strip():
            raise ValueError("Set ABSA_MODEL to a supported Anthropic model")
        if client is None and not api_key:
            raise ValueError("Set ANTHROPIC_API_KEY to use the Anthropic analyzer")
        self.model = model
        self.provenance = AnalyzerVersion("anthropic", model, PROMPT_VERSION)
        self.client = client if client is not None else anthropic.Anthropic(api_key=api_key)

    def analyze(self, reviews: list[Review]) -> list[ReviewAnalysis]:
        if not reviews:
            return []
        if len(reviews) > MAX_BATCH_SIZE:
            raise ValueError(f"Batch cannot exceed {MAX_BATCH_SIZE} reviews")
        payload = json.dumps([review.model_dump() for review in reviews], ensure_ascii=False)
        response = self.client.messages.parse(
            model=self.model,
            max_tokens=8192,
            system=PROMPT,
            messages=[{"role": "user", "content": payload}],
            output_format=LLMBatch,
        )
        if response.stop_reason != "end_turn" or response.parsed_output is None:
            raise ValueError("LLM did not return a complete structured analysis")
        return [
            ReviewAnalysis.model_validate(item.model_dump())
            for item in response.parsed_output.reviews
        ]
