"""Private workspace state, with synthetic credentials only."""
import json
import os
import stat

import pytest

from zero_agent.config import Settings
from zero_agent.managed import MANAGED_FILENAME, ManagedSettingsError, ensure_local_auth, load_managed_settings, save_managed_settings


def settings(tmp_path, **values):
    return Settings(_env_file=None, data_dir=tmp_path, **values)


def test_http_token_survives_restart_and_status_never_exposes_it(tmp_path):
    config = settings(tmp_path)
    first = ensure_local_auth(config)
    assert len(first.api_auth_token.get_secret_value()) >= 64
    assert ensure_local_auth(config).api_auth_token == first.api_auth_token
    assert first.api_auth_token.get_secret_value() not in json.dumps(first.public_status())
    if os.name == "posix":
        assert stat.S_IMODE((tmp_path / MANAGED_FILENAME).stat().st_mode) == 0o600


def test_explicit_token_needs_no_managed_file(tmp_path):
    config = settings(tmp_path, api_auth_token="synthetic-only-token")
    assert ensure_local_auth(config).api_auth_token == config.api_auth_token
    assert not (tmp_path / MANAGED_FILENAME).exists()


def test_legacy_model_settings_are_ignored_without_destroying_old_file(tmp_path):
    path = tmp_path / MANAGED_FILENAME
    content = json.dumps({"version": 1, "values": {"api_auth_token": "synthetic-token",
                         "llm_api_key": "synthetic-obsolete-secret", "llm_provider": "openrouter_free"}})
    path.write_text(content)
    if os.name == "posix":
        path.chmod(0o600)
    config = load_managed_settings(settings(tmp_path))
    assert config.api_auth_token.get_secret_value() == "synthetic-token"
    assert not hasattr(config, "llm_api_key")
    assert config.public_status()["server_llm_supported"] is False
    assert path.read_text() == content
    assert "synthetic-obsolete-secret" not in repr(config)


@pytest.mark.parametrize("updates", [{"data_dir": "/other"}, {"app_host": "0.0.0.0"}, {"llm_api_key": "synthetic"}])
def test_removed_or_operating_settings_cannot_be_written(tmp_path, updates):
    with pytest.raises(ManagedSettingsError):
        save_managed_settings(settings(tmp_path), updates)
    assert not (tmp_path / MANAGED_FILENAME).exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission and symlink contract")
def test_world_readable_or_symlink_credentials_are_rejected(tmp_path):
    path = tmp_path / MANAGED_FILENAME
    path.write_text('{"version":1,"values":{}}')
    path.chmod(0o644)
    with pytest.raises(ManagedSettingsError):
        load_managed_settings(settings(tmp_path))
    path.unlink()
    target = tmp_path / "other.json"
    target.write_text("{}")
    path.symlink_to(target)
    with pytest.raises(ManagedSettingsError):
        ensure_local_auth(settings(tmp_path))
    assert target.read_text() == "{}"


def test_bad_managed_values_never_echo_credentials(tmp_path):
    path = tmp_path / MANAGED_FILENAME
    path.write_text(json.dumps({"version": 1, "values": {"github_token": {"invalid": "synthetic-secret"}}}))
    if os.name == "posix":
        path.chmod(0o600)
    with pytest.raises(ManagedSettingsError) as error:
        load_managed_settings(settings(tmp_path))
    assert "synthetic-secret" not in str(error.value)


def test_empty_env_is_optional_and_legacy_fields_do_not_enable_inference(tmp_path):
    path = tmp_path / "config.env"
    path.write_text("GOV24_API_KEY=\nGITHUB_TOKEN=\nUSD_KRW=\nLLM_API_KEY=synthetic-ignored\n")
    config = Settings(_env_file=path, data_dir=tmp_path)
    assert config.usd_krw is None
    assert config.public_status()["gov24_configured"] is False
    assert config.public_status()["server_llm_supported"] is False
    assert "synthetic-ignored" not in repr(config)
