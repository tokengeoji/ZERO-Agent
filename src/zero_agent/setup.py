"""Execute setup work, retaining only genuine identity/consent steps for the user."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta
from typing import Literal
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx

from .config import Settings
from .connectors.gov24 import CATALOG_URL, Gov24Connector
from .llm import LlmService
from .managed import ManagedSettingsError, ensure_local_auth, save_managed_settings
from .models import utcnow
from .providers import OLLAMA_BASE_URL, OPENROUTER_BASE_URL, ProviderCatalog
from .store import Store

OAUTH_URL = "https://openrouter.ai/auth"
OAUTH_EXCHANGE_URL = OPENROUTER_BASE_URL + "/auth/keys"
KEY_INFO_URL = OPENROUTER_BASE_URL + "/key"
OAUTH_DOCS = "https://openrouter.ai/docs/guides/overview/auth/oauth"
LIMIT_DOCS = "https://openrouter.ai/docs/api-reference/limits"
CALLBACK_PATH = "/api/setup/openrouter/callback"
MAX_AUTH_BYTES = 128 * 1024
PROBE_TTL = timedelta(hours=1)
ProviderPreference = Literal["auto", "openrouter_free", "ollama"]


class SetupFailure(Exception):
    """Only application-authored, non-sensitive text may be included."""


def _credential(value: str, name: str = "인증정보") -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 4096 or any(
        char.isspace() or ord(char) < 33 or ord(char) > 126 for char in value
    ):
        raise ValueError(f"{name} 형식이 올바르지 않습니다.")
    return value


def _task(task_id: str, title: str, status: str, message: str, *, optional: bool = False, **extra) -> dict:
    return {"id": task_id, "title": title, "status": status, "message": message,
            "optional": optional, **extra}


def _safe_quota(data: dict) -> dict:
    raw = data.get("free_model_daily_requests")
    raw = raw if isinstance(raw, dict) else {}
    result = {name: value if type(value := raw.get(name)) is int and 0 <= value <= 1_000_000_000 else None
              for name in ("used", "limit", "remaining")}
    if result["remaining"] is not None and result["limit"] is not None and result["remaining"] > result["limit"]:
        result["remaining"] = None
    return {**result, "source_url": KEY_INFO_URL, "basis": "provider_reported",
            "checked_at": utcnow().isoformat()}


class SetupManager:
    def __init__(self, settings: Settings, store: Store, catalog: ProviderCatalog | None = None,
                 client: httpx.AsyncClient | None = None):
        self.settings = settings
        self.store = store
        self.client = client
        self.catalog = catalog or ProviderCatalog(client=client)
        self._pending_auth: dict[str, dict] = {}

    def _base_tasks(self) -> list[dict]:
        gov = self.store.get("setup_receipt", "gov24")
        has_gov = bool(self.settings.gov24_api_key.get_secret_value())
        gov_current = bool(gov and has_gov and gov.get("key_digest") == self._gov24_fingerprint())
        gov_verified = bool(gov_current and gov.get("status") == "completed")
        return [
            _task("app_access", "접속 인증 준비", "completed" if self.settings.api_auth_token.get_secret_value() else "pending",
                  "앱이 전용 인증정보를 생성·보관합니다. 직접 입력할 필요가 없습니다."),
            _task("telemetry", "비용·작업 기록", "completed", "로컬 원장을 사용합니다. Langfuse 계정은 선택 사항입니다.",
                  mode="sqlite"),
            _task("github", "공개 과업 탐색 경로", "completed",
                  "공개 과업은 개인 토큰이나 저장소 목록 없이 탐색할 수 있습니다. 실제 조회는 목표 실행에서 진행합니다.",
                  verification="adapter_available_not_yet_fetched"),
            _task("gov24", "정부24 연결", "completed" if gov_verified else "error" if gov_current else
                  "pending" if has_gov else "waiting_user",
                  "실제 API 조회로 연결을 확인했습니다." if gov_verified else gov["message"] if gov_current else
                  "기존 인증정보를 찾았습니다. 자동 준비에서 실제 연결을 확인합니다." if has_gov else
                  "정부24를 추가하려면 공공데이터포털에서 본인 계정의 활용 신청이 필요합니다. 다른 작업은 계속 진행합니다.",
                  optional=True, url=CATALOG_URL, configured=has_gov,
                  checked_at=gov.get("checked_at") if gov_current else None),
        ]

    def _gov24_fingerprint(self) -> str:
        return hashlib.sha256(self.settings.gov24_api_key.get_secret_value().encode()).hexdigest()

    async def _refresh_existing_gov24(self) -> None:
        key = self.settings.gov24_api_key.get_secret_value()
        if not key:
            return
        receipt = self.store.get("setup_receipt", "gov24")
        if receipt and receipt.get("key_digest") == self._gov24_fingerprint() and receipt.get("status") == "completed":
            try:
                checked = datetime.fromisoformat(receipt["checked_at"])
                if utcnow() - PROBE_TTL < checked <= utcnow():
                    return
            except (KeyError, ValueError, TypeError):
                pass
        try:
            result = await self.connect_gov24(key)
        except ValueError:
            result = {"status": "error", "message": "기존 정부24 인증정보 형식을 확인하지 못했습니다.",
                      "configured": True, "source_url": CATALOG_URL, "checked_at": utcnow().isoformat()}
        if result["status"] != "completed":
            self.store.put("setup_receipt", "gov24", {**result, "key_digest": self._gov24_fingerprint()})

    def status(self) -> dict:
        previous = self.store.get("setup", "current")
        if previous:
            if self.store.get("llm_free_cost_guard", self.settings.llm_provider):
                tasks = [item for item in previous["tasks"] if item["id"] != "llm_probe"]
                tasks.append(_task("llm_probe", "무료 연결 중지", "error",
                                   "무료 호출에 0이 아닌 비용이 보고되어 연결을 중지했습니다. 비용 기록과 제공자 계정을 확인하세요."))
                return {**previous, "status": "error", "llm_ready": False, "tasks": tasks,
                        "next_action": {"id": "inspect_costs", "label": "비용 기록 확인"}}
            return previous
        return {"status": "not_started", "llm_ready": False, "provider": self.settings.llm_provider,
                "models": {"cheap": self.settings.llm_model_cheap, "strong": self.settings.llm_model_strong},
                "tasks": self._base_tasks(), "next_action": {"id": "prepare", "label": "자동 준비 시작"},
                "checked_at": None}

    def _save_status(self, *, status: str, tasks: list[dict], llm_ready: bool = False,
                     next_action: dict | None = None, **extra) -> dict:
        payload = {"status": status, "llm_ready": llm_ready, "provider": self.settings.llm_provider,
                   "models": {"cheap": self.settings.llm_model_cheap, "strong": self.settings.llm_model_strong},
                   "tasks": tasks, "next_action": next_action, "checked_at": utcnow().isoformat(), **extra}
        self.store.put("setup", "current", payload)
        return payload

    async def _json_request(self, method: str, url: str, *, body: dict | None = None, key: str = "") -> dict:
        own_client = self.client is None
        client = self.client or httpx.AsyncClient(trust_env=False, follow_redirects=False)
        response = None
        try:
            headers = {"Accept": "application/json"}
            if key:
                headers["Authorization"] = "Bearer " + key
            request = httpx.Request(method, url, headers=headers, json=body, extensions={
                "timeout": {part: 20 for part in ("connect", "read", "write", "pool")},
            })
            response = await client.send(request, stream=True, follow_redirects=False, auth=None)
            if not 200 <= response.status_code < 300:
                if response.status_code in {401, 403}:
                    raise SetupFailure("제공자 계정 연결을 확인하지 못했습니다. 다시 로그인하여 연결하세요.")
                if response.status_code == 429:
                    raise SetupFailure("제공자의 호출 한도에 도달했습니다. 자동 재시도하지 않았습니다.")
                raise SetupFailure(f"제공자 연결 요청이 HTTP {response.status_code}로 실패했습니다.")
            parts = bytearray()
            async for chunk in response.aiter_bytes():
                parts.extend(chunk)
                if len(parts) > MAX_AUTH_BYTES:
                    raise SetupFailure("제공자의 연결 응답이 허용 크기를 초과했습니다.")
            try:
                value = json.loads(parts)
            except (ValueError, UnicodeError, RecursionError):
                raise SetupFailure("제공자의 연결 응답을 해석할 수 없습니다.") from None
            if not isinstance(value, dict):
                raise SetupFailure("제공자의 연결 응답 형식이 올바르지 않습니다.")
            return value
        except httpx.HTTPError:
            raise SetupFailure("제공자에 연결하지 못했거나 응답 시간이 초과되었습니다.") from None
        finally:
            if response is not None:
                await response.aclose()
            if own_client:
                await client.aclose()

    def _fingerprint(self) -> str:
        value = {"provider": self.settings.llm_provider, "base": self.settings.llm_base_url,
                 "cheap": self.settings.llm_model_cheap, "strong": self.settings.llm_model_strong,
                 "key_digest": hashlib.sha256(self.settings.llm_api_key.get_secret_value().encode()).hexdigest()}
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    async def _probe(self, *, force: bool = False) -> dict:
        fingerprint = self._fingerprint()
        if self.store.get("llm_free_cost_guard", self.settings.llm_provider):
            blocked = {"fingerprint": fingerprint, "status": "error", "verified": False,
                       "model": self.settings.llm_model_cheap, "provider": self.settings.llm_provider,
                       "message": "무료 호출에 0이 아닌 비용이 보고되어 연결을 중지했습니다. 비용 기록과 제공자 계정을 확인하세요.",
                       "checked_at": utcnow().isoformat(), "cached_verification": False}
            self.store.put("setup_receipt", "llm_probe", blocked)
            return blocked
        receipt = self.store.get("setup_receipt", "llm_probe")
        if not force and receipt and receipt.get("fingerprint") == fingerprint and receipt.get("verified"):
            try:
                checked = datetime.fromisoformat(receipt["checked_at"])
                if utcnow() - PROBE_TTL < checked <= utcnow():
                    return {**receipt, "cached_verification": True}
            except (KeyError, ValueError, TypeError):
                pass
        tested = await LlmService(self.settings, self.store, client=self.client).probe()
        verified = tested.get("status") == "completed" and tested.get("verified") is True
        message = tested.get("message", "연결 검사 결과를 확인하세요.")
        # The LLM service supplies safe messages; redact again at the persistence boundary.
        for secret in (self.settings.llm_api_key, self.settings.api_auth_token, self.settings.gov24_api_key):
            if secret.get_secret_value():
                message = message.replace(secret.get_secret_value(), "[비공개]")
        receipt = {"fingerprint": fingerprint, "status": tested.get("status", "error"), "verified": verified,
                   "model": self.settings.llm_model_cheap, "provider": self.settings.llm_provider,
                   "message": message[:1000], "checked_at": utcnow().isoformat(),
                   "cached_verification": False}
        self.store.put("setup_receipt", "llm_probe", receipt)
        return receipt

    def _configure_free(self, provider: str, models: list[dict], *, api_key: str = "") -> None:
        # Catalog ordering is deterministic, not a benchmark or quality assertion.
        selected = models[0]
        self.settings = save_managed_settings(self.settings, {
            "llm_provider": provider, "llm_base_url": OLLAMA_BASE_URL if provider == "ollama" else OPENROUTER_BASE_URL,
            "llm_api_key": api_key, "llm_model_cheap": selected["id"], "llm_model_strong": selected["id"],
            "llm_cheap_input_usd_per_million": "0", "llm_cheap_output_usd_per_million": "0",
            "llm_strong_input_usd_per_million": "0", "llm_strong_output_usd_per_million": "0",
            "llm_daily_budget_krw": "0", "llm_run_budget_krw": "0",
        })

    async def prepare(self, provider_preference: ProviderPreference = "auto") -> dict:
        if provider_preference not in {"auto", "openrouter_free", "ollama"}:
            raise ValueError("지원하지 않는 무료 모델 연결입니다.")
        try:
            self.settings = ensure_local_auth(self.settings)
        except ManagedSettingsError:
            return self._save_status(status="error", tasks=[_task(
                "app_access", "접속 인증 준비", "error", "인증정보를 안전하게 보관하지 못했습니다. 로컬 저장 권한을 확인하세요.")])
        await self._refresh_existing_gov24()
        tasks = self._base_tasks()
        if (provider_preference == "auto" and self.settings.llm_provider == "custom"
                and self.settings.llm_api_key.get_secret_value() and self.settings.llm_model_cheap):
            tasks.append(_task("llm", "기존 모델 연결", "waiting_user",
                               "기존 사용자 설정을 보존했습니다. 무료 모델을 선택하면 앱이 무료 전용 설정으로 전환합니다."))
            return self._save_status(status="waiting_user", tasks=tasks,
                                     next_action={"id": "choose_free_provider", "label": "무료 모델로 전환"})
        preferred = provider_preference
        if preferred == "auto" and self.settings.llm_provider == "openrouter_free":
            preferred = "openrouter_free"
        catalog_result = None
        provider = "ollama"
        if preferred in {"auto", "ollama"}:
            catalog_result = await self.catalog.ollama_models()
            if preferred == "ollama" and not catalog_result.get("models"):
                tasks.append(_task("llm", "로컬 AI 확인", "waiting_user",
                                   "실행 중인 Ollama에서 설치된 로컬 모델을 찾지 못했습니다. 무료 API를 연결할 수 있습니다.",
                                   source_url=catalog_result["source"]))
                return self._save_status(status="waiting_user", tasks=tasks,
                                         next_action={"id": "connect_openrouter", "label": "무료 AI 연결"})
        if preferred == "openrouter_free" or not catalog_result or not catalog_result.get("models"):
            provider = "openrouter_free"
            catalog_result = await self.catalog.openrouter_models()
        models = catalog_result.get("models", []) if catalog_result.get("status") == "ok" else []
        catalog_summary = {"source_url": catalog_result["source"], "fetched_at": catalog_result["fetched_at"],
                           "model_count": len(models), "selected_model": models[0]["id"] if models else None}
        if not models:
            tasks.append(_task("llm_catalog", "무료 모델 확인", "error",
                               "현재 목록에서 조건이 확인된 무료 모델을 찾지 못했습니다. 유료 모델로 바꾸지 않았습니다.",
                               **catalog_summary))
            return self._save_status(status="error", tasks=tasks,
                                     next_action={"id": "prepare", "label": "무료 모델 다시 확인"})
        tasks.append(_task("llm_catalog", "무료 모델·요금 선택", "completed",
                           "현재 목록으로 모델과 무료 호출 조건을 확인했습니다. 모델 성능을 비교 측정한 결과는 아닙니다.",
                           **catalog_summary))
        key = ""
        quota = None
        if provider == "openrouter_free":
            # A custom provider key must never be sent to a different provider.
            if (self.settings.llm_provider == "openrouter_free"
                    or self.settings.llm_base_url.rstrip("/") == OPENROUTER_BASE_URL):
                key = self.settings.llm_api_key.get_secret_value()
            if not key:
                tasks.append(_task("llm_account", "무료 AI 계정 연결", "waiting_user",
                                   "한 번 로그인하여 연결을 허용하면 키 발급·저장·모델 설정·연결 검사를 앱이 진행합니다.",
                                   source_url=OAUTH_DOCS))
                return self._save_status(status="waiting_user", tasks=tasks, catalog=catalog_summary,
                                         next_action={"id": "connect_openrouter", "label": "무료 AI 연결"})
            try:
                _credential(key)
                info = await self._json_request("GET", KEY_INFO_URL, key=key)
                if not isinstance(info.get("data"), dict):
                    raise SetupFailure("제공자의 계정 연결 응답 형식이 올바르지 않습니다.")
                quota = _safe_quota(info["data"])
            except (SetupFailure, ValueError) as exc:
                tasks.append(_task("llm_account", "무료 AI 계정 연결", "error", str(exc)))
                return self._save_status(status="error", tasks=tasks,
                                         next_action={"id": "connect_openrouter", "label": "다시 연결"})
            tasks.append(_task("llm_account", "무료 AI 계정·한도 확인", "completed",
                               "계정 연결 응답을 확인했습니다. 제공자가 보고한 한도만 표시합니다.", quota=quota))
        try:
            self._configure_free(provider, models, api_key=key)
        except ManagedSettingsError:
            tasks.append(_task("llm", "연결 설정 저장", "error", "연결 설정을 안전하게 저장하지 못했습니다."))
            return self._save_status(status="error", tasks=tasks)
        if quota and quota["remaining"] == 0:
            tasks.append(_task("llm_probe", "실제 연결 검사", "waiting_user",
                               "무료 요청 잔여량이 0이어서 추론하지 않았습니다. 한도 회복 후 이어서 실행할 수 있습니다."))
            return self._save_status(status="waiting_user", tasks=tasks, quota=quota,
                                     next_action={"id": "prepare", "label": "한도 회복 후 다시 확인"})
        probe = await self._probe()
        ready = probe["verified"]
        tasks.append(_task("llm_probe", "실제 연결 검사", "completed" if ready else "error", probe["message"],
                           checked_at=probe["checked_at"], cached_verification=probe["cached_verification"]))
        next_action = None if ready else {"id": "prepare", "label": "연결 다시 확인"}
        if not ready and provider == "ollama":
            next_action = {"id": "connect_openrouter", "label": "무료 API 연결"}
        return self._save_status(status="ready" if ready else "error", tasks=tasks, llm_ready=ready,
                                 quota=quota, catalog=catalog_summary,
                                 next_action=next_action)

    def begin_openrouter(self, callback_base: str, browser_nonce: str) -> dict:
        if not isinstance(browser_nonce, str) or not 32 <= len(browser_nonce) <= 256:
            raise ValueError("브라우저 연결 세션을 확인하세요.")
        try:
            parsed = urlsplit(callback_base)
            if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
                    or parsed.path not in {"", "/"} or parsed.scheme not in {"https", "http"}
                    or (parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"})):
                raise ValueError
            _ = parsed.port
        except (ValueError, TypeError):
            raise ValueError("콜백은 현재 앱의 HTTPS 주소 또는 로컬 주소여야 합니다.") from None
        now = utcnow()
        self._pending_auth = {state: record for state, record in self._pending_auth.items() if record["expires_at"] > now}
        if len(self._pending_auth) >= 20:
            raise ValueError("진행 중인 연결이 많습니다. 기존 연결을 완료하거나 만료 후 다시 시도하세요.")
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        expires = now + timedelta(minutes=10)
        self._pending_auth[state] = {"verifier": verifier,
                                     "browser_digest": hashlib.sha256(browser_nonce.encode()).hexdigest(),
                                     "expires_at": expires}
        callback = urlunsplit((parsed.scheme, parsed.netloc, CALLBACK_PATH, "", ""))
        url = OAUTH_URL + "?" + urlencode({"callback_url": callback, "code_challenge": challenge,
                                          "code_challenge_method": "S256", "state": state, "key_label": "ZERO-Agent"})
        return {"authorization_url": url, "state": state, "expires_at": expires.isoformat()}

    async def complete_openrouter(self, state: str, code: str, browser_nonce: str) -> dict:
        if not isinstance(state, str) or not 32 <= len(state) <= 256:
            raise ValueError("연결 상태를 확인할 수 없습니다. 연결을 다시 시작하세요.")
        pending = self._pending_auth.get(state)
        if pending is None or pending["expires_at"] <= utcnow():
            self._pending_auth.pop(state, None)
            raise ValueError("연결이 만료되었거나 이미 사용되었습니다. 연결을 다시 시작하세요.")
        if (not isinstance(browser_nonce, str) or not 32 <= len(browser_nonce) <= 256
                or not hmac.compare_digest(pending["browser_digest"], hashlib.sha256(browser_nonce.encode()).hexdigest())):
            raise ValueError("연결을 시작한 브라우저에서 돌아와 주세요.")
        _credential(code, "연결 코드")
        # Consume before making the request: even provider failures cannot replay this exchange.
        self._pending_auth.pop(state)
        try:
            data = await self._json_request("POST", OAUTH_EXCHANGE_URL, body={
                "code": code, "code_verifier": pending["verifier"], "code_challenge_method": "S256",
            })
            try:
                key = _credential(data.get("key"), "제공자 인증정보")
            except ValueError:
                raise SetupFailure("제공자가 필요한 연결 정보를 반환하지 않았습니다.") from None
            self.settings = save_managed_settings(self.settings, {
                "llm_provider": "openrouter_free", "llm_base_url": OPENROUTER_BASE_URL, "llm_api_key": key,
                "llm_model_cheap": "", "llm_model_strong": "",
                "llm_cheap_input_usd_per_million": "0", "llm_cheap_output_usd_per_million": "0",
                "llm_strong_input_usd_per_million": "0", "llm_strong_output_usd_per_million": "0",
                "llm_daily_budget_krw": "0", "llm_run_budget_krw": "0",
            })
        except (SetupFailure, ManagedSettingsError) as exc:
            return self._save_status(status="error", tasks=self._base_tasks() + [
                _task("llm_account", "무료 AI 계정 연결", "error", str(exc))],
                next_action={"id": "connect_openrouter", "label": "연결 다시 시작"})
        return await self.prepare("openrouter_free")

    async def connect_gov24(self, key: str) -> dict:
        key = _credential(key.strip() if isinstance(key, str) else key)
        result = await Gov24Connector(key, client=self.client).fetch(per_page=1)
        if result.status != "ok":
            return {"status": "error", "message": result.message, "configured": False,
                    "source_url": CATALOG_URL, "checked_at": utcnow().isoformat()}
        try:
            self.settings = save_managed_settings(self.settings, {"gov24_api_key": key})
        except ManagedSettingsError:
            return {"status": "error", "message": "연결은 확인했지만 인증정보를 안전하게 보관하지 못했습니다.",
                    "configured": False, "source_url": CATALOG_URL, "checked_at": utcnow().isoformat()}
        receipt = {"status": "completed", "message": "정부24 실제 조회를 확인하고 연결을 저장했습니다.",
                   "configured": True, "source_url": CATALOG_URL, "checked_at": utcnow().isoformat(),
                   "records_observed": len(result.opportunities)}
        self.store.put("setup_receipt", "gov24", {**receipt, "key_digest": self._gov24_fingerprint()})
        previous = self.store.get("setup", "current")
        if previous:
            previous["tasks"] = self._base_tasks() + [item for item in previous["tasks"]
                                                       if item["id"] not in {"app_access", "telemetry", "github", "gov24"}]
            self.store.put("setup", "current", previous)
        return receipt
