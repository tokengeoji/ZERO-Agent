"""POSIX vault tests using synthetic tokens and temporary test-only age identities."""

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from zero_agent import promotion_credentials as vault

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Vault requires verified POSIX private file modes")

AGE = Path("/workspace/zero-cloud/bin/age")
KEYGEN = Path("/workspace/zero-cloud/bin/age-keygen")
TOKEN = "synthetic-promotion-token-not-a-live-credential"


@pytest.fixture
def configured(tmp_path):
    if not AGE.is_file() or not KEYGEN.is_file():
        pytest.skip("The verified age smoke-test binaries are not available")
    data = tmp_path / "data"
    environment = {
        "ZERO_PROMOTION_VAULT_IDENTITY": str(tmp_path / "identity" / "promotion.agekey"),
        "ZERO_PROMOTION_AGE_BIN": str(AGE), "ZERO_PROMOTION_AGE_KEYGEN_BIN": str(KEYGEN),
    }
    vault.init_vault(data, environment)
    return data, environment


def bundle(**changes):
    return {"client_id": "123456.123456", "refresh_token": "synthetic-refresh-token",
            "client_secret": "synthetic-client-secret", "access_token": "synthetic-cached-access",
            "expires_at": 1796300000, "scope": "read write", **changes}


def test_real_age_roundtrip_persists_only_ciphertext_and_private_modes(configured):
    data, environment = configured
    vault.set_vault_token("x", TOKEN, data, environment)
    assert vault.get_vault_token("x", data, environment) == TOKEN
    assert vault.get_vault_token("reddit", data, environment) is None
    directory = vault.vault_dir(data)
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE(directory.parent.stat().st_mode) == 0o700
    files = list(directory.glob("*.age"))
    assert len(files) == 1 and files[0].suffix == ".age"
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert TOKEN.encode() not in files[0].read_bytes()
    assert stat.S_IMODE(Path(environment["ZERO_PROMOTION_VAULT_IDENTITY"]).stat().st_mode) == 0o600
    assert not list(directory.glob(".cipher-*"))
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in directory.glob("*.lock"))


def test_presence_checks_do_not_decrypt_or_start_any_process(configured, monkeypatch):
    data, environment = configured
    vault.set_vault_token("x", TOKEN, data, environment)
    vault.set_vault_oauth("slack", bundle(), data, environment)

    def forbidden(*args, **kwargs):
        raise AssertionError("Connection status must inspect metadata only")

    monkeypatch.setattr(vault, "_run", forbidden)
    monkeypatch.setattr(vault, "_read_private", forbidden)
    assert vault.vault_has_token("x", data, environment)
    assert vault.vault_has_oauth("slack", data, environment)
    assert not vault.vault_has_token("reddit", data, environment)


@pytest.mark.parametrize("platform", ["x", "reddit", "slack"])
def test_oauth_bundle_and_rotation_marker_are_encrypted_and_can_be_atomically_replaced(configured, platform):
    data, environment = configured
    initial = bundle(refresh_state="pending")
    if platform in {"x", "reddit"}:
        del initial["client_secret"]
    vault.set_vault_oauth(platform, initial, data, environment)
    assert vault.get_vault_oauth(platform, data, environment) == initial
    rotated = {**initial, "refresh_token": "synthetic-rotated-refresh", "expires_at": 1796300000.5}
    del rotated["refresh_state"]
    vault.set_vault_oauth(platform, rotated, data, environment)
    assert vault.get_vault_oauth(platform, data, environment) == rotated
    contents = b"".join(path.read_bytes() for path in vault.vault_dir(data).glob("*.age"))
    for value in ("synthetic-refresh-token", "synthetic-rotated-refresh", "synthetic-client-secret"):
        assert value.encode() not in contents


def test_copying_ciphertext_to_another_platform_or_purpose_cannot_substitute_credentials(configured):
    data, environment = configured
    vault.set_vault_token("x", TOKEN, data, environment)
    original = vault._credential_path("x", "token", data).read_bytes()
    for platform, purpose in [("slack", "token"), ("x", "oauth")]:
        destination = vault._credential_path(platform, purpose, data)
        destination.write_bytes(original)
        destination.chmod(0o600)
        getter = vault.get_vault_token if purpose == "token" else vault.get_vault_oauth
        with pytest.raises(vault.VaultError):
            getter(platform, data, environment)


def test_encrypted_backup_restores_to_a_different_data_directory_with_the_separate_identity(configured, tmp_path):
    data, environment = configured
    vault.set_vault_token("x", TOKEN, data, environment)
    restored = tmp_path / "restored-data"
    vault.vault_dir(restored, create=True)
    source = vault._credential_path("x", "token", data)
    destination = vault._credential_path("x", "token", restored)
    destination.write_bytes(source.read_bytes())
    destination.chmod(0o600)
    assert vault.get_vault_token("x", restored, environment) == TOKEN


def test_init_does_not_replace_missing_identity_when_ciphertext_already_exists(configured):
    data, environment = configured
    vault.set_vault_token("x", TOKEN, data, environment)
    identity = Path(environment["ZERO_PROMOTION_VAULT_IDENTITY"])
    identity.unlink()
    with pytest.raises(vault.VaultError):
        vault.init_vault(data, environment)
    assert not identity.exists()
    assert vault._credential_path("x", "token", data).is_file()


def test_identity_is_stable_on_repeat_init_and_missing_token_never_initializes_storage(configured, tmp_path):
    data, environment = configured
    before = Path(environment["ZERO_PROMOTION_VAULT_IDENTITY"]).stat()
    vault.init_vault(data, environment)
    assert Path(environment["ZERO_PROMOTION_VAULT_IDENTITY"]).stat().st_ino == before.st_ino
    absent = tmp_path / "absent"
    assert vault.get_vault_token("x", absent, environment) is None
    assert not vault.vault_has_token("x", absent, environment) and not absent.exists()


@pytest.mark.parametrize("changes", [
    {"refresh_state": "send_anyway"}, {"expires_at": float("nan")}, {"expires_at": True},
    {"client_id": "client\nprivate"}, {"refresh_token": ""}, {"scope": "read\nwrite"},
    {"scopes": ["read"], "scope": "read"}, {"token_endpoint": "https://untrusted.example"},
])
def test_oauth_schema_rejects_ambiguous_or_unsafe_fields(configured, changes):
    data, environment = configured
    with pytest.raises(vault.VaultError):
        vault.set_vault_oauth("x", bundle(**changes), data, environment)
    assert not list(vault.vault_dir(data).glob("*.age"))


def test_slack_requires_a_client_secret_while_public_reddit_and_x_clients_do_not(configured):
    data, environment = configured
    value = {"client_id": "1234.5678", "refresh_token": "synthetic-refresh"}
    with pytest.raises(vault.VaultError):
        vault.set_vault_oauth("slack", value, data, environment)
    for platform in ("reddit", "x"):
        vault.set_vault_oauth(platform, value, data, environment)
        assert vault.get_vault_oauth(platform, data, environment) == value


@pytest.mark.parametrize("platform,token", [
    ("../x", TOKEN), ("telegram/../../x", TOKEN), ("X", TOKEN), ("x", ""),
    ("x", "bad\nsecret"), ("x", "한글"), ("x", "a" * (vault.MAX_TOKEN_BYTES + 1)),
])
def test_platform_and_plaintext_caps_are_checked_before_any_process(configured, monkeypatch, platform, token):
    data, environment = configured

    def forbidden(*args, **kwargs):
        raise AssertionError("Invalid input must not invoke age")

    monkeypatch.setattr(vault, "_run", forbidden)
    with pytest.raises(vault.VaultError):
        vault.set_vault_token(platform, token, data, environment)


def test_symlinks_and_public_read_permissions_are_refused(configured, tmp_path):
    data, environment = configured
    vault.set_vault_token("x", TOKEN, data, environment)
    path = vault._credential_path("x", "token", data)
    path.chmod(0o644)
    assert not vault.vault_has_token("x", data, environment)
    with pytest.raises(vault.VaultError):
        vault.get_vault_token("x", data, environment)
    external = tmp_path / "external.age"
    path.rename(external)
    path.symlink_to(external)
    with pytest.raises(vault.VaultError):
        vault.get_vault_token("x", data, environment)


def test_corrupt_ciphertext_is_configured_metadata_but_not_a_valid_credential(configured):
    data, environment = configured
    path = vault._credential_path("x", "token", data)
    path.write_bytes(b"synthetic corrupt ciphertext, not a token")
    path.chmod(0o600)
    assert vault.vault_has_token("x", data, environment)
    with pytest.raises(vault.VaultError) as error:
        vault.get_vault_token("x", data, environment)
    assert "ciphertext" not in str(error.value)


def test_failed_atomic_replace_preserves_the_original_credential_and_cleans_tempfiles(configured, monkeypatch):
    data, environment = configured
    vault.set_vault_token("x", TOKEN, data, environment)
    original = vault._credential_path("x", "token", data).read_bytes()

    def fail(*args):
        raise OSError("synthetic-private-subprocess-output")

    monkeypatch.setattr(vault.os, "replace", fail)
    with pytest.raises(vault.VaultError) as error:
        vault.set_vault_token("x", "synthetic-new-token", data, environment)
    assert "synthetic-private" not in str(error.value)
    assert vault._credential_path("x", "token", data).read_bytes() == original
    assert not list(vault.vault_dir(data).glob(".cipher-*"))
    assert all(path.stat().st_size == 0 for path in vault.vault_dir(data).glob("*.lock"))


def test_age_gets_tokens_only_on_stdin_and_no_provider_secrets_in_arguments_environment_or_output(configured, monkeypatch, capsys):
    data, environment = configured
    environment = {**environment, "ZERO_PROMOTION_X_USER_TOKEN": "synthetic-existing-env-token"}
    original = subprocess.run
    calls = []

    def spy(arguments, **kwargs):
        calls.append((arguments, kwargs.get("env", {})))
        return original(arguments, **kwargs)

    monkeypatch.setattr(vault.subprocess, "run", spy)
    vault.set_vault_token("x", TOKEN, data, environment)
    assert vault.get_vault_token("x", data, environment) == TOKEN
    for arguments, child_environment in calls:
        assert TOKEN not in " ".join(arguments)
        assert "ZERO_PROMOTION_X_USER_TOKEN" not in child_environment
    captured = capsys.readouterr()
    assert TOKEN not in captured.out + captured.err


def test_active_write_lock_prevents_another_write_and_is_reusable_after_release(configured):
    data, environment = configured
    name = f".{vault._scope('x', 'token')}.lock"
    with vault._lock(vault.vault_dir(data), name):
        with pytest.raises(vault.VaultError):
            vault.set_vault_token("x", TOKEN, data, environment)
    assert not vault._credential_path("x", "token", data).exists()
    vault.set_vault_token("x", TOKEN, data, environment)
    assert vault.get_vault_token("x", data, environment) == TOKEN


def test_refresh_lock_serializes_manual_reconnect_without_nesting_in_bundle_writer(configured):
    data, environment = configured
    with vault.vault_refresh_lock("slack", data):
        vault.set_vault_oauth("slack", bundle(refresh_state="pending"), data, environment)
        with pytest.raises(vault.VaultError):
            with vault.vault_refresh_lock("slack", data):
                pytest.fail("A concurrent refresh must not acquire the same lock")
    with vault.vault_refresh_lock("slack", data):
        vault.set_vault_oauth("slack", bundle(), data, environment)
    assert "refresh_state" not in vault.get_vault_oauth("slack", data, environment)


def test_cli_requires_a_tty_before_prompting_or_writing(configured, monkeypatch, capsys):
    data, environment = configured
    for key, value in {**environment, "DATA_DIR": str(data)}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(sys, "argv", ["promotion_credentials", "set", "x"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(vault.getpass, "getpass", lambda prompt: pytest.fail("Must not read a token without a TTY"))
    with pytest.raises(SystemExit) as error:
        vault.main()
    assert error.value.code == 2 and not list(vault.vault_dir(data).glob("*.age"))
    assert TOKEN not in capsys.readouterr().err


def test_cli_reads_nonsecret_age_paths_from_dotenv_and_uses_hidden_input(configured, monkeypatch, tmp_path, capsys):
    data, environment = configured
    monkeypatch.chdir(tmp_path)
    for key in environment:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DATA_DIR", str(data))
    (tmp_path / ".env").write_text("\n".join(f"{key}={value}" for key, value in environment.items()))
    monkeypatch.setattr(sys, "argv", ["promotion_credentials", "set", "x"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    monkeypatch.setattr(vault.getpass, "getpass", lambda prompt: TOKEN)
    vault.main()
    assert vault.get_vault_token("x", data, environment) == TOKEN
    captured = capsys.readouterr()
    assert TOKEN not in captured.out + captured.err
