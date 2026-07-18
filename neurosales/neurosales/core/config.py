"""
neurosales/core/config.py
─────────────────────────
All environment variables loaded via pydantic-settings.
Never hardcode API keys — put them in a .env file.
"""

from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    # ── API Keys ────────────────────────────────────────────
    openrouter_api_key: str = ""
    tavily_api_key: str = ""
    firecrawl_api_key: str = ""

    # ── LLM Model Selection ──────────────────────────────────
    model_fast: str = "openai/gpt-4o-mini"
    model_premium: str = "openai/gpt-4o"
    
    pinecone_api_key: str = ""
    pinecone_index:   str = "neurosales"
    pinecone_region:  str = "us-east-1"
   

    # ── Research Limits ──────────────────────────────────────
    max_research_iterations: int = 4
    confidence_threshold: float = 0.72
    max_search_queries: int = 6
    max_results_per_query: int = 4
    max_pages_to_scrape: int = 6
    max_gap_queries: int = 3

    # ── Stability ────────────────────────────────────────────
    max_concurrent_llm_calls: int = 1
    request_timeout_seconds: int = 40

    # ── Orchestration ────────────────────────────────────────
    orch_max_concurrent: int = 2
    orch_daily_token_budget: int = 200_000
    orch_cache_ttl_seconds: int = 1800   # 30 min

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = False


@lru_cache()
def get_settings() -> Settings:
    return Settings()


# Convenience singleton used across the package
settings = get_settings()
