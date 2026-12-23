from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from analysis.absa import Aspect, Polarity


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class InvestigationRequest(StrictModel):
    branch_id: int = Field(gt=0)
    period_start: date
    period_end: date
    aspect: Aspect | None = None
    anomaly_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def validate_period(self):
        if self.period_end < self.period_start:
            raise ValueError("period_end must be on or after period_start")
        return self


class AspectMetricEvidence(StrictModel):
    evidence_id: str = Field(min_length=1)
    aspect: Aspect
    before_period_start: date
    before_period_end: date
    current_period_start: date
    current_period_end: date
    before_negative_ratio: float = Field(ge=0, le=1)
    current_negative_ratio: float = Field(ge=0, le=1)
    delta: float
    before_volume: int = Field(ge=0)
    current_volume: int = Field(ge=0)


class ReviewQuoteEvidence(StrictModel):
    evidence_id: str = Field(min_length=1)
    review_id: int = Field(gt=0)
    source: str = Field(min_length=1)
    created_at: datetime
    aspect: Aspect
    polarity: Polarity
    quote: str = Field(min_length=1)


class SourceComparisonEvidence(StrictModel):
    evidence_id: str = Field(min_length=1)
    source: str = Field(min_length=1)
    average_rating: float | None = Field(default=None, ge=1, le=5)
    volume: int = Field(ge=0)


class BranchComparisonEvidence(StrictModel):
    evidence_id: str = Field(min_length=1)
    branch_id: int = Field(gt=0)
    branch_name: str = Field(min_length=1)
    average_rating: float | None = Field(default=None, ge=1, le=5)
    volume: int = Field(ge=0)


class ChangePointEvidence(StrictModel):
    evidence_id: str = Field(min_length=1)
    metric: Literal["avg_rating", "negative_ratio"]
    aspect: Aspect | None = None
    period_start: date
    before_value: float
    after_value: float
    change_magnitude: float


class KeywordSearchEvidence(StrictModel):
    evidence_id: str = Field(min_length=1)
    review_id: int = Field(gt=0)
    source: str = Field(min_length=1)
    created_at: datetime
    quote: str = Field(min_length=1)
    keywords: list[str] = Field(default_factory=list)


class CompetitorBranchEvidence(StrictModel):
    evidence_id: str = Field(min_length=1)
    branch_id: int = Field(gt=0)
    branch_name: str = Field(min_length=1)
    average_rating: float | None = Field(default=None, ge=1, le=5)
    volume: int = Field(ge=0)
    distance_km: float | None = Field(default=None, ge=0)


class StepTrace(StrictModel):
    step: str = Field(min_length=1)
    result: dict = Field(default_factory=dict)


class InvestigationEvidence(StrictModel):
    aspect_metrics: list[AspectMetricEvidence] = Field(default_factory=list)
    review_quotes: list[ReviewQuoteEvidence] = Field(default_factory=list)
    source_comparisons: list[SourceComparisonEvidence] = Field(default_factory=list)
    branch_comparisons: list[BranchComparisonEvidence] = Field(default_factory=list)
    change_points: list[ChangePointEvidence] = Field(default_factory=list)
    keyword_search: list[KeywordSearchEvidence] = Field(default_factory=list)
    competitor_branches: list[CompetitorBranchEvidence] = Field(default_factory=list)

    @property
    def evidence_ids(self) -> set[str]:
        return {
            item.evidence_id
            for group in (
                self.aspect_metrics,
                self.review_quotes,
                self.source_comparisons,
                self.branch_comparisons,
                self.change_points,
                self.keyword_search,
                self.competitor_branches,
            )
            for item in group
        }

    @model_validator(mode="after")
    def unique_evidence_ids(self):
        all_ids = [
            item.evidence_id
            for group in (
                self.aspect_metrics,
                self.review_quotes,
                self.source_comparisons,
                self.branch_comparisons,
                self.change_points,
                self.keyword_search,
                self.competitor_branches,
            )
            for item in group
        ]
        if len(all_ids) != len(set(all_ids)):
            raise ValueError("evidence_id values must be unique")
        return self


class InvestigationHypothesis(StrictModel):
    hypothesis_id: str = Field(min_length=1)
    aspect: Aspect | None = None
    statement: str = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=1)
    confidence: Literal["low", "medium", "high"] | None = None


class CriticDecision(StrictModel):
    supported: bool
    reason: str = Field(min_length=1)
    evidence_ids: list[str] = Field(default_factory=list)


class InvestigationReport(StrictModel):
    schema_version: Literal["1"] = "1"
    status: Literal["supported", "insufficient_evidence"]
    branch_id: int = Field(gt=0)
    period_start: date
    period_end: date
    summary_ar: str = Field(min_length=1)
    evidence: InvestigationEvidence
    hypotheses: list[InvestigationHypothesis] = Field(default_factory=list)
    critic: CriticDecision
    recommendation_ar: str | None = None
    follow_up_kpi: str | None = None

    @model_validator(mode="after")
    def validate_report_contract(self):
        if self.period_end < self.period_start:
            raise ValueError("period_end must be on or after period_start")
        valid_evidence_ids = self.evidence.evidence_ids
        cited_ids = [
            evidence_id for hypothesis in self.hypotheses for evidence_id in hypothesis.evidence_ids
        ] + self.critic.evidence_ids
        if not set(cited_ids) <= valid_evidence_ids:
            raise ValueError("hypotheses and critic may cite only supplied evidence IDs")
        if self.status == "supported":
            if not self.critic.supported or not self.hypotheses:
                raise ValueError("supported reports require a supported critic and a hypothesis")
            if not self.recommendation_ar or not self.follow_up_kpi:
                raise ValueError("supported reports require a recommendation and follow-up KPI")
        elif self.critic.supported or self.hypotheses:
            raise ValueError("insufficient-evidence reports cannot claim supported hypotheses")
        return self
