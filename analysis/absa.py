import hashlib
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

Polarity = Literal["positive", "negative", "neutral", "mixed"]
Aspect = Literal["taste", "price", "delivery", "cleanliness", "service", "waiting_time"]
Dialect = Literal["msa", "egyptian", "gulf", "franco_arabic", "mixed", "unknown"]


@dataclass(frozen=True)
class AnalyzerVersion:
    analyzer: str
    model: str
    version: str

    def __post_init__(self):
        if not all(value.strip() for value in (self.analyzer, self.model, self.version)):
            raise ValueError("Analyzer, model, and version are required")


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: int = Field(gt=0)
    text: str = Field(min_length=1)


def review_fingerprint(review_text: str) -> str:
    return hashlib.sha256(review_text.encode("utf-8")).hexdigest()


class AspectSentiment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    aspect: Aspect
    polarity: Polarity
    intensity: int | None = Field(default=None, ge=1, le=3)
    evidence_span: str = Field(min_length=1)


class ReviewAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    review_id: int = Field(gt=0)
    overall_sentiment: Polarity | None = None
    aspects: list[AspectSentiment] | None = None
    dialect: Dialect | None = None
    is_sarcastic: bool | None = None
    summary_ar: str | None = None

    @model_validator(mode="after")
    def unique_aspects(self):
        if self.aspects is not None:
            names = [item.aspect for item in self.aspects]
            if len(names) != len(set(names)):
                raise ValueError("An aspect must appear at most once")
        return self


class AnalysisCapabilities(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    overall_sentiment: bool = False
    aspects: bool = False
    dialect: bool = False
    is_sarcastic: bool = False
    summary_ar: bool = False


class SentimentAnalyzer(Protocol):
    capabilities: AnalysisCapabilities
    provenance: AnalyzerVersion
    max_batch_size: int

    def analyze(self, reviews: list[Review]) -> list[ReviewAnalysis]: ...


def analyze_batch(analyzer: SentimentAnalyzer, reviews: list[Review]) -> list[ReviewAnalysis]:
    if not reviews:
        return []
    inputs = {review.id: review for review in reviews}
    if len(inputs) != len(reviews):
        raise ValueError("Review IDs must be unique within a batch")

    results = [ReviewAnalysis.model_validate(item) for item in analyzer.analyze(reviews)]
    result_ids = [result.review_id for result in results]
    if len(result_ids) != len(inputs) or set(result_ids) != set(inputs):
        raise ValueError("Analyzer must return exactly one result per review")
    for result in results:
        for field in AnalysisCapabilities.model_fields:
            supported = getattr(analyzer.capabilities, field)
            if supported != (getattr(result, field) is not None):
                raise ValueError(f"Analyzer capability mismatch: {field}")
        for aspect in result.aspects or []:
            if aspect.evidence_span not in inputs[result.review_id].text:
                raise ValueError("Evidence must be an exact substring of the review")
    by_id = {result.review_id: result for result in results}
    return [by_id[review.id] for review in reviews]
