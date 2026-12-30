"""Application settings. Every secret comes from the environment; nothing here is a real credential."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
DEV_SECRET = "dev-only-secret-change-me-before-deploying"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(REPO_ROOT / ".env", ".env"), extra="ignore")

    app_env: Literal["development", "production", "test"] = "development"
    database_url: str = "sqlite+aiosqlite:///./alumnx.db"
    db_pool_size: int = 5  # PostgreSQL only
    db_max_overflow: int = 10
    secret_key: SecretStr = SecretStr(DEV_SECRET)
    session_hours: int = 24 * 7

    # Models. Names and prices are configuration so that a change needs no code edit.
    gemini_api_key: SecretStr | None = None
    # Model names checked against the provider's model and deprecation pages on 29 and 30 Dec 2026.
    # One model for every text step: gemini-3.1-flash-lite, the cheapest current model that calls tools and
    # returns JSON to a schema, and the one the organisers prefer. It shuts down on 7 May 2027; its
    # successor is gemini-3.5-flash-lite. The two settings stay separate so that the evaluation can put a
    # stronger model on the reply (CHAT_MODEL) without paying more for labels and summaries (LIGHT_MODEL).
    chat_model: str = "gemini-3.1-flash-lite"  # the agent's steps, the resume profile, job ranking
    light_model: str = "gemini-3.1-flash-lite"  # question type, sentiment, conversation summary
    embedding_model: str = "gemini-embedding-001"
    # minimal | low | medium | high for the chat model; empty leaves the model's own default.
    # Thinking tokens are billed as output and the ledger records them separately.
    thinking_level: str = ""
    pricing_json: str | None = None  # optional override, see app/llm/pricing.py

    # Knowledge Base
    kb_doc_id: str = "12lz4L7rbOod86ouZ_ir5pd_uwySbnuw6uUKwNaZcd84"
    kb_snapshot: Path = REPO_ROOT / "data" / "kb" / "alumnx_kb.md"
    kb_mode: Literal["hybrid", "full"] = "hybrid"
    kb_top_k: int = 5

    # Alumnx Jobs portal (personal MCP link)
    alumnx_mcp_url: SecretStr | None = None
    jobs_timeout_s: float = 25.0

    # Agent
    max_agent_steps: int = 4
    recent_messages: int = 10
    analyst_mode: Literal["background", "inline", "off"] = "background"

    # Guard rails on spend and abuse
    rate_limit_per_minute: int = 12
    user_daily_messages: int = 150
    daily_cost_cap_usd: float = 2.0
    max_upload_mb: int = 5
    max_resume_pages: int = 8
    max_message_chars: int = 2000

    # Seeded accounts (optional)
    admin_email: str | None = None
    admin_password: SecretStr | None = None
    demo_email: str | None = None
    demo_password: SecretStr | None = None

    cors_origins: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _production_needs_real_secret(self) -> Settings:
        if self.app_env == "production" and self.secret_key.get_secret_value() == DEV_SECRET:
            raise ValueError("SECRET_KEY must be set in production")
        return self

    @property
    def pricing_override(self) -> dict | None:
        return json.loads(self.pricing_json) if self.pricing_json else None

    @property
    def kb_export_url(self) -> str:
        return f"https://docs.google.com/document/d/{self.kb_doc_id}/export?format=md"


@lru_cache
def get_settings() -> Settings:
    return Settings()
