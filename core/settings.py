from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://sada:sada@localhost:5433/sada"
    redis_url: str = "redis://localhost:6379/0"
    llm_provider: str = "anthropic"
    absa_model: str = ""
    anthropic_api_key: str = ""
    gemini_api_key: str = ""
    openai_api_key: str = ""
    serpapi_api_key: str = ""
    analysis_stream: str = "sada:analyze"
    analysis_dead_letter_stream: str = "sada:analyze:dead-letter"
    analysis_consumer_group: str = "sada-analysis-workers"
    analysis_batch_size: int = 20
    analysis_max_attempts: int = 5
    analysis_claim_idle_ms: int = 60000
    outbox_dispatch_batch_size: int = 100


settings = Settings()
