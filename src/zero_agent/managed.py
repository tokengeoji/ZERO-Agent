"""Private, atomic storage for settings the agent can configure itself.

Runtime paths and network binding are deliberately outside this contract. Values
are never returned by public setup status endpoints.
"""

from __future__ import annotations

import json
import os
import secrets
import stat
import tempfile
from decimal import Decimal
from pathlib import Path

from pydantic import SecretStr, ValidationError

from .config import Settings

MANAGED_FILENAME = "managed-settings.json"
MAX_SETTINGS_BYTES = 128 * 1024
MANAGED_FIELDS = frozenset({
    "api_auth_token", "gov24_api_key", "github_token", "github_bounty_repos",
    "llm_provider", "llm_api_key", "llm_base_url", "llm_model_cheap", "llm_model_strong",
    "llm_cheap_input_usd_per_million", "llm_cheap_output_usd_per_million",
    "llm_strong_input_usd_per_million", "llm_strong_output_usd_per_million",
    "llm_daily_budget_krw", "llm_run_budget_krw", "llm_free_daily_limit", "llm_free_per_minute_limit",
})


class ManagedSettingsError(ValueError):
    """Safe errors: never include the offending value, credentials, or file contents."""


def _path(settings: Settings, *, create: bool = False) -> Path:
    directory = Path(os.path.abspath(settings.data_dir))
    for component in (*reversed(directory.parents), directory):
        if component.is_symlink():
            raise ManagedSettingsError("자동 설정 경로에는 심볼릭 링크를 사용할 수 없습니다.")
    if create:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.exists() and not directory.is_dir():
        raise ManagedSettingsError("자동 설정을 저장할 폴더를 확인하세요.")
    path = directory / MANAGED_FILENAME
    if path.is_symlink():
        raise ManagedSettingsError("자동 설정 파일에 심볼릭 링크를 사용할 수 없습니다.")
    return path


def _read(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "r", encoding="utf-8") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_SETTINGS_BYTES:
                raise ManagedSettingsError("자동 설정 파일의 형식 또는 크기를 확인하세요.")
            if os.name == "posix" and info.st_mode & 0o077:
                raise ManagedSettingsError("자동 설정 파일의 접근권한을 소유자 전용(0600)으로 제한하세요.")
            data = json.loads(handle.read(MAX_SETTINGS_BYTES + 1))
    except ManagedSettingsError:
        raise
    except (OSError, ValueError, UnicodeError, RecursionError):
        raise ManagedSettingsError("자동 설정 파일을 안전하게 읽을 수 없습니다.") from None
    if (not isinstance(data, dict) or set(data) != {"version", "values"}
            or type(data["version"]) is not int or data["version"] != 1
            or not isinstance(data["values"], dict) or not set(data["values"]) <= MANAGED_FIELDS):
        raise ManagedSettingsError("자동 설정 파일이 지원하는 규격과 다릅니다.")
    return data["values"]


def _validated(settings: Settings, values: dict) -> Settings:
    try:
        return Settings.model_validate({**settings.model_dump(), **values})
    except (ValidationError, ValueError, TypeError):
        raise ManagedSettingsError("자동 설정 값이 유효하지 않습니다. 비밀정보는 오류에 포함하지 않았습니다.") from None


def _encode(value):
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    if isinstance(value, Decimal):
        return str(value)
    return value


def load_managed_settings(settings: Settings) -> Settings:
    """Apply agent-managed connection values over initial .env values.

    Explicit app host, port, paths, and observability settings remain untouched.
    Existing .env-only installations work until the user selects a managed
    provider. A saved connection then wins consistently across restarts.
    """
    return _validated(settings, _read(_path(settings)))


def save_managed_settings(settings: Settings, updates: dict) -> Settings:
    if not isinstance(updates, dict) or not set(updates) <= MANAGED_FIELDS:
        raise ManagedSettingsError("허용되지 않은 자동 설정 항목입니다.")
    path = _path(settings, create=True)
    old = _read(path)
    updated = {**old, **updates}
    validated = _validated(settings, updated)
    values = {name: _encode(getattr(validated, name)) for name in updated}
    try:
        encoded = json.dumps({"version": 1, "values": values}, ensure_ascii=False, indent=2) + "\n"
        if len(encoded.encode("utf-8")) > MAX_SETTINGS_BYTES:
            raise ManagedSettingsError("자동 설정이 허용 크기를 초과했습니다.")
        descriptor, temporary = tempfile.mkstemp(prefix=".settings-", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                os.fchmod(handle.fileno(), 0o600)
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            # Recheck a changed directory/file before publishing a complete snapshot.
            _path(settings)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    except ManagedSettingsError:
        raise
    except (OSError, ValueError, TypeError):
        raise ManagedSettingsError("자동 설정을 안전하게 저장하지 못했습니다.") from None
    return validated


def ensure_local_auth(settings: Settings) -> Settings:
    """Generate and retain a workspace access secret without asking the user to type it."""
    loaded = load_managed_settings(settings)
    if loaded.api_auth_token.get_secret_value():
        return loaded
    return save_managed_settings(loaded, {"api_auth_token": secrets.token_urlsafe(48)})
