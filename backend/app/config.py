"""Application settings. Every secret comes from the environment; nothing here is a real credential."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, model_validator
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
    # GEMINI_FDE_TALENT_HUNT_KEY is the name the hunt's instructions give the key; either name is read.
    gemini_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("gemini_api_key", "gemini_fde_talent_hunt_key")
    )
    # Where model requests are sent. Empty means Google's own endpoint. The hunt's key works only through the
    # organisers' endpoint, which meters the budget, limits requests per minute and logs what is sent.
    gemini_base_url: str = ""
    # Requests a minute the key allows, counted over every model and embedding call of this process.
    # 0 means no pacing. The hunt's key allows 30, and one chat turn uses three or four.
    model_requests_per_minute: int = 0
    model_timeout_s: float = 60.0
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
    kb_top_k: int = 5  # sections each search returns
    kb_max_sections: int = 8  # sections the model is shown for one search step, across its searches
    # How much of the Knowledge Base's table of contents the instructions carry: 0 none, 1 its parts,
    # 2 its parts and their sections (about 220 more input tokens on every model call).
    kb_outline_depth: int = 1

    # Alumnx Jobs portal (personal MCP link)
    alumnx_mcp_url: SecretStr | None = None
    jobs_timeout_s: float = 25.0
    # Sites a job link may point to, comma separated. A link to anywhere else is not shown.
    jobs_link_hosts: str = "alumnx.com"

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

    # Tracing and observability. Traces are stored in this app's own database and shown on the dashboard.
    trace_mode: Literal["on", "off"] = "on"
    trace_max_chars: int = 8000  # the most kept of one step's input, and of its output
    trace_retention_days: int = 30
    # Send what was asked and answered to the outside tracing tool, or only names, timings, tokens and cost.
    trace_export_content: bool = True
    # Langfuse (optional). With a secret key set, every trace is also sent there as OpenTelemetry.
    langfuse_secret_key: SecretStr | None = None
    langfuse_public_key: SecretStr | None = None
    langfuse_host: str = "https://cloud.langfuse.com"
    langfuse_project_id: str = ""  # found from the keys when left empty
    # Any other OpenTelemetry endpoint (optional), under the variable names OpenTelemetry itself uses.
    otel_exporter_otlp_endpoint: str = ""  # "/v1/traces" is added
    otel_exporter_otlp_traces_endpoint: str = ""  # used as given
    otel_exporter_otlp_headers: SecretStr | None = None  # "name=value,name=value"
    log_format: Literal["text", "json"] = "text"
    # The version that is running, for traces and logs. Render sets RENDER_GIT_COMMIT on its own.
    app_release: str = Field(default="", validation_alias=AliasChoices("app_release", "render_git_commit"))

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
