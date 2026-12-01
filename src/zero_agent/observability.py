"""Opt-in, metadata-only Langfuse telemetry. Never receives source text or prompts."""

from __future__ import annotations

from decimal import Decimal
from urllib.parse import urlsplit

from .config import Settings


class Telemetry:
    def __init__(self, settings: Settings):
        self._client = None
        self.state = "disabled"
        if not (settings.langfuse_public_key and settings.langfuse_secret_key.get_secret_value()):
            return
        url = urlsplit(settings.langfuse_base_url)
        if url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment:
            self.state = "invalid_configuration"
            return
        try:
            from langfuse import Langfuse

            self._client = Langfuse(
                public_key=settings.langfuse_public_key,
                secret_key=settings.langfuse_secret_key.get_secret_value(),
                base_url=settings.langfuse_base_url,
                timeout=5,
                debug=False,
                # This module never supplies input/output. This also protects against future additions.
                mask=lambda **_: "[CONTENT_NOT_COLLECTED]",
            )
            self.state = "configured_not_verified"
        except Exception:
            # Telemetry cannot prevent the local, authoritative cost ledger from working.
            self.state = "unavailable"

    def record(self, *, run_id: str, model: str, stage: str, status: str,
               input_tokens: int | None, output_tokens: int | None,
               cost_usd: Decimal | None, latency_ms: int) -> str:
        if self._client is None:
            return self.state
        try:
            usage = {}
            if input_tokens is not None:
                usage["input"] = input_tokens
            if output_tokens is not None:
                usage["output"] = output_tokens
            observation = self._client.start_observation(
                name="zero-agent-llm",
                as_type="generation",
                model=model,
                usage_details=usage or None,
                cost_details={"total": float(cost_usd)} if cost_usd is not None else None,
                metadata={
                    "run_id": run_id, "stage": stage, "status": status,
                    "latency_ms": latency_ms, "content_collection": False,
                    "cost_basis": "provider_reported_or_usage_times_verified_or_configured_prices_not_invoice",
                },
            )
            observation.end()
            self.state = "queued_not_delivery_verified"
        except Exception:
            self.state = "unavailable"
        return self.state

    def flush(self) -> None:
        if self._client is not None:
            try:
                self._client.flush()
            except Exception:
                self.state = "unavailable"
