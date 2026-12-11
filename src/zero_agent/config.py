"""Configuration for the MCP-only server; inference belongs to the connected host."""

from decimal import Decimal
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Deprecated .env values are ignored, so a v0.3 workspace can still be opened.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False, env_ignore_empty=True)

    data_dir: Path = Path("data")
    zero_public_discovery: bool = False
    zero_public_host: str | None = None
    api_auth_token: SecretStr = SecretStr("")
    gov24_api_key: SecretStr = SecretStr("")
    github_token: SecretStr = SecretStr("")
    github_bounty_repos: str = ""
    usd_krw: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=6)
    ocr_language: str = Field(default="kor+eng", pattern=r"^[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*$", max_length=100)

    @property
    def bounty_repos(self) -> list[str]:
        return [value.strip() for value in self.github_bounty_repos.split(",") if value.strip()]

    def public_status(self) -> dict:
        return {
            "surface": "mcp_only",
            "inference_mode": "host",
            "server_llm_supported": False,
            "gov24_configured": bool(self.gov24_api_key.get_secret_value()),
            "github_repositories_configured": bool(self.bounty_repos),
            "github_authenticated": bool(self.github_token.get_secret_value()),
            "github_public_discovery_available": True,
            "currency_conversion_configured": self.usd_krw is not None,
            "local_telemetry_available": True,
            "authentication_enabled": bool(self.api_auth_token.get_secret_value()),
            "external_submission_supported": False,
            "payment_execution_supported": False,
            "builder_integration_verified": False,
        }
