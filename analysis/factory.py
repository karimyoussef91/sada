from importlib.metadata import entry_points

from analysis.absa import SentimentAnalyzer
from analysis.anthropic_analyzer import AnthropicAnalyzer
from core.settings import Settings


def create_analyzer(settings: Settings) -> SentimentAnalyzer:
    if settings.llm_provider == "anthropic":
        return AnthropicAnalyzer(model=settings.absa_model, api_key=settings.anthropic_api_key)
    plugins = entry_points(group="sada.sentiment_analyzers", name=settings.llm_provider)
    if len(plugins) > 1:
        raise ValueError(f"Multiple sentiment analyzers registered: {settings.llm_provider}")
    if plugins:
        return plugins[0].load()(settings)
    raise ValueError(f"Unsupported sentiment analyzer: {settings.llm_provider}")
