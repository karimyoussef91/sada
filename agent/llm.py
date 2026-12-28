import json
from typing import Protocol

import anthropic
from google import genai
from pydantic import BaseModel, ConfigDict, Field

from agent.schemas import InvestigationEvidence, InvestigationHypothesis
from core.settings import Settings, settings


class InvestigationLLMResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hypotheses: list[InvestigationHypothesis] = Field(default_factory=list)
    summary_ar: str | None = None
    recommendation_ar: str | None = None
    follow_up_kpi: str | None = None


class InvestigationLLM(Protocol):
    def reason(
        self,
        evidence: InvestigationEvidence,
        context: dict,
        aspect: str,
        timeout_seconds: float,
        max_tokens: int,
    ) -> InvestigationLLMResponse | None: ...


class DisabledLLM:
    def reason(
        self,
        evidence: InvestigationEvidence,
        context: dict,
        aspect: str,
        timeout_seconds: float,
        max_tokens: int,
    ) -> InvestigationLLMResponse | None:
        return None


class AnthropicLLM:
    def __init__(self, model: str, api_key: str, timeout_seconds: float = 30, client=None):
        self.model = model
        self.client = client or anthropic.Anthropic(api_key=api_key, timeout=timeout_seconds)

    def reason(
        self,
        evidence: InvestigationEvidence,
        context: dict,
        aspect: str,
        timeout_seconds: float,
        max_tokens: int,
    ) -> InvestigationLLMResponse | None:
        payload = json.dumps(
            {"evidence": evidence.model_dump(mode="json"), "context": context, "aspect": aspect},
            ensure_ascii=False,
            default=str,
        )
        try:
            response = self.client.messages.parse(
                model=self.model,
                max_tokens=max_tokens,
                system=(
                    "Return evidence-grounded Arabic investigation output only. "
                    "Every hypothesis evidence_id must exist in supplied evidence. "
                    "Do not invent causes or facts. Rank at most three hypotheses."
                ),
                messages=[{"role": "user", "content": payload}],
                output_format=InvestigationLLMResponse,
            )
            if response.stop_reason != "end_turn" or response.parsed_output is None:
                return None
            return _filter_response(response.parsed_output, evidence)
        except Exception:
            return None


class GeminiLLM:
    def __init__(self, model: str, api_key: str, timeout_seconds: float = 30, client=None):
        self.model = model
        self.client = client or genai.Client(api_key=api_key)

    def reason(
        self,
        evidence: InvestigationEvidence,
        context: dict,
        aspect: str,
        timeout_seconds: float,
        max_tokens: int,
    ) -> InvestigationLLMResponse | None:
        payload = json.dumps(
            {
                "evidence": evidence.model_dump(mode="json"),
                "context": context,
                "aspect": aspect,
            },
            ensure_ascii=False,
            default=str,
        )
        try:
            response = self.client.models.generate_content(
                model=self.model,
                contents=[{"role": "user", "parts": [{"text": payload}]}],
                config={
                    "system_instruction": (
                        "Return evidence-grounded Arabic investigation output only. "
                        "Every hypothesis evidence_id must exist in supplied evidence. "
                        "Do not invent causes or facts. Rank at most three hypotheses."
                    ),
                    "response_mime_type": "application/json",
                    "response_json_schema": InvestigationLLMResponse.model_json_schema(),
                    "max_output_tokens": max_tokens,
                },
            )
            if not response.text:
                return None
            parsed = InvestigationLLMResponse.model_validate_json(response.text)
            return _filter_response(parsed, evidence)
        except Exception:
            return None


def _filter_response(
    response: InvestigationLLMResponse,
    evidence: InvestigationEvidence,
) -> InvestigationLLMResponse:
    valid_ids = evidence.evidence_ids
    hypotheses = [
        hypothesis
        for hypothesis in response.hypotheses
        if set(hypothesis.evidence_ids) <= valid_ids
    ]
    return response.model_copy(update={"hypotheses": hypotheses[:3]})


def create_investigation_llm(config: Settings | None = None) -> InvestigationLLM:
    active = config or settings
    if not active.investigation_llm_enabled:
        return DisabledLLM()
    model = active.investigation_llm_model or active.absa_model
    if not model:
        return DisabledLLM()
    if active.llm_provider == "anthropic" and active.anthropic_api_key:
        return AnthropicLLM(model, active.anthropic_api_key, active.investigation_timeout_seconds)
    if active.llm_provider == "gemini" and active.gemini_api_key:
        return GeminiLLM(model, active.gemini_api_key, active.investigation_timeout_seconds)
    return DisabledLLM()
