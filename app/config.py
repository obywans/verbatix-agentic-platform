from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    secret_key: str
    access_token_minutes: int = 60
    log_level: str = "INFO"
    bootstrap_admin_email: str = ""
    bootstrap_admin_password: str = ""

    # LLM providers
    anthropic_api_key: str = ""
    anthropic_base_url: str = "https://api.anthropic.com"
    ollama_base_url: str = "http://localhost:11434"
    # The deterministic "test" provider is for automated tests and demos only. Off by default.
    enable_test_provider: bool = False

    # Embeddings
    embeddings_provider: str = "fastembed"
    embeddings_model: str = "BAAI/bge-small-en-v1.5"

    # Tools
    http_get_allowed_domains: str = ""  # comma separated; empty = http_get denies everything
    http_get_max_bytes: int = 200_000
    http_get_timeout: float = 10.0
    mcp_allowed_commands: str = "python,python3,npx,uvx,node"
    mcp_call_timeout: float = 30.0

    # Execution
    run_execution: str = "thread"  # "thread" (background pool) or "inline" (used by tests)
    max_workers: int = 4
    log_truncate: int = 2000

    @field_validator("secret_key")
    @classmethod
    def _strong_secret(cls, v: str) -> str:
        if len(v) < 32 or "replace-with" in v:
            raise ValueError("SECRET_KEY must be >= 32 chars and not the placeholder")
        return v

    @property
    def http_domains(self) -> list[str]:
        return [d.strip().lower() for d in self.http_get_allowed_domains.split(",") if d.strip()]

    @property
    def mcp_commands(self) -> list[str]:
        return [c.strip() for c in self.mcp_allowed_commands.split(",") if c.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
