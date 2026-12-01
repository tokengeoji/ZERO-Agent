from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False, env_ignore_empty=True)

    app_host: str = "127.0.0.1"
    app_port: int = Field(default=8000, ge=1, le=65535)
    api_auth_token: SecretStr = SecretStr("")
    data_dir: Path = Path("data")
    gov24_api_key: SecretStr = SecretStr("")
    github_token: SecretStr = SecretStr("")
    github_bounty_repos: str = ""
    ocr_language: str = "kor+eng"

    llm_api_key: SecretStr = SecretStr("")
    llm_provider: Literal["custom", "openrouter_free", "ollama"] = "custom"
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model_cheap: str = ""
    llm_model_strong: str = ""
    llm_cheap_input_usd_per_million: Decimal | None = Field(default=None, ge=0)
    llm_cheap_output_usd_per_million: Decimal | None = Field(default=None, ge=0)
    llm_strong_input_usd_per_million: Decimal | None = Field(default=None, ge=0)
    llm_strong_output_usd_per_million: Decimal | None = Field(default=None, ge=0)
    usd_krw: Decimal | None = Field(default=None, gt=0)
    llm_daily_budget_krw: Decimal = Field(default=Decimal("1000"), ge=0)
    llm_run_budget_krw: Decimal = Field(default=Decimal("100"), ge=0)
    llm_max_output_tokens: int = Field(default=1600, ge=128, le=16000)
    llm_max_input_bytes: int = Field(default=48000, ge=1024, le=200000)
    llm_cache_ttl_seconds: int = Field(default=3600, ge=0, le=86400)
    llm_free_daily_limit: int = Field(default=40, ge=1, le=1000)
    llm_free_per_minute_limit: int = Field(default=10, ge=1, le=20)
    langfuse_public_key: str = ""
    langfuse_secret_key: SecretStr = SecretStr("")
    langfuse_base_url: str = "https://cloud.langfuse.com"

    @model_validator(mode="after")
    def compatible_model_prices(self):
        if self.llm_model_cheap and self.llm_model_cheap == self.llm_model_strong:
            pairs = [
                (self.llm_cheap_input_usd_per_million, self.llm_strong_input_usd_per_million),
                (self.llm_cheap_output_usd_per_million, self.llm_strong_output_usd_per_million),
            ]
            if any(a is not None and b is not None and a != b for a, b in pairs):
                raise ValueError("The same model must use the same price in both routing tiers")
        return self

    @property
    def bounty_repos(self) -> list[str]:
        return [value.strip() for value in self.github_bounty_repos.split(",") if value.strip()]

    def public_status(self) -> dict:
        prices = [self.llm_cheap_input_usd_per_million, self.llm_cheap_output_usd_per_million,
                  self.llm_strong_input_usd_per_million, self.llm_strong_output_usd_per_million]
        prices_known = all(value is not None for value in prices)
        return {
            "gov24_configured": bool(self.gov24_api_key.get_secret_value()),
            "github_repositories_configured": bool(self.bounty_repos),
            "github_authenticated": bool(self.github_token.get_secret_value()),
            "github_public_discovery_available": True,
            "llm_configured": bool(self.llm_model_cheap and (
                self.llm_provider == "ollama" or self.llm_api_key.get_secret_value())),
            "llm_provider": self.llm_provider,
            "llm_model_cheap": self.llm_model_cheap,
            "llm_model_strong": self.llm_model_strong,
            "llm_prices_configured": prices_known and (all(value == 0 for value in prices) or self.usd_krw is not None),
            "free_daily_request_limit": self.llm_free_daily_limit,
            "free_per_minute_request_limit": self.llm_free_per_minute_limit,
            "local_telemetry_available": True,
            "langfuse_configured": bool(self.langfuse_public_key and self.langfuse_secret_key.get_secret_value()),
            "authentication_enabled": bool(self.api_auth_token.get_secret_value()),
            "daily_budget_krw": str(self.llm_daily_budget_krw),
            "run_budget_krw": str(self.llm_run_budget_krw),
            "external_submission_supported": False,
            "builder_integration_verified": False,
        }
