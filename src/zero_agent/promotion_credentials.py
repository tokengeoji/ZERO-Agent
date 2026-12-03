"""Local age-encrypted promotion credentials; never store plaintext provider tokens."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from contextlib import contextmanager
from pathlib import Path

PLATFORMS = frozenset({"telegram", "discord", "slack", "x", "reddit"})
OAUTH_PLATFORMS = frozenset({"x", "reddit", "slack"})
MAX_TOKEN_BYTES = 8192
MAX_PLAINTEXT_BYTES = 64 * 1024
MAX_CIPHERTEXT_BYTES = 96 * 1024
MAX_IDENTITY_BYTES = 16 * 1024
_REPOSITORY = Path(__file__).resolve().parents[2]
_IDENTITY_ENV = "ZERO_PROMOTION_VAULT_IDENTITY"
_EXECUTABLES = {"age": "ZERO_PROMOTION_AGE_BIN", "age-keygen": "ZERO_PROMOTION_AGE_KEYGEN_BIN"}


class VaultError(ValueError):
    """Generic vault failure; never include provider tokens or subprocess output."""


def _fail() -> VaultError:
    return VaultError("프로모션 암호화 저장소의 도구·키·파일 권한과 설정을 확인하세요.")


def _scope(platform: str, purpose: str) -> str:
    if not isinstance(platform, str) or platform not in PLATFORMS or purpose not in {"token", "oauth"}:
        raise _fail()
    if purpose == "oauth" and platform not in OAUTH_PLATFORMS:
        raise _fail()
    return hashlib.sha256(f"zero-agent:promotion:v1:{platform}:{purpose}".encode()).hexdigest()


def vault_dir(data_dir: Path, *, create: bool = False) -> Path:
    """Return the vault directory; create only when explicitly requested by a writer."""
    base = Path(data_dir).expanduser().resolve()
    directory = base / "private" / "promotion-credentials"
    if create:
        base.mkdir(parents=True, exist_ok=True)
        _secure_directory(base / "private", create=True)
        _secure_directory(directory, create=True)
    return directory


def _secure_directory(directory: Path, *, create: bool = False) -> None:
    if create:
        try:
            directory.mkdir(mode=0o700, parents=True)
        except FileExistsError:
            pass
    metadata = directory.lstat()
    if (not stat.S_ISDIR(metadata.st_mode) or stat.S_IMODE(metadata.st_mode) & 0o077
            or metadata.st_uid != os.getuid()):
        raise _fail()


def _metadata(path: Path, limit: int) -> os.stat_result:
    metadata = path.lstat()
    if (not stat.S_ISREG(metadata.st_mode) or stat.S_IMODE(metadata.st_mode) & 0o077
            or not metadata.st_mode & stat.S_IRUSR or metadata.st_uid != os.getuid()
            or not 0 < metadata.st_size <= limit):
        raise _fail()
    return metadata


def _read_private(path: Path, limit: int) -> bytes:
    previous = _metadata(path, limit)
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(descriptor, "rb") as file:
        current = os.fstat(file.fileno())
        if (current.st_dev, current.st_ino) != (previous.st_dev, previous.st_ino):
            raise _fail()
        result = file.read(limit + 1)
    if not 0 < len(result) <= limit:
        raise _fail()
    return result


def _identity_path(data_dir: Path, environment: Mapping[str, str]) -> Path:
    configured = environment.get(_IDENTITY_ENV)
    if configured:
        path = Path(configured).expanduser()
    else:
        config = Path(environment.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        path = config / "zero-agent" / "promotion-vault" / "identity.agekey"
    if not path.is_absolute() or any(ord(character) < 32 for character in str(path)):
        raise _fail()
    path = path.parent.resolve() / path.name
    if path.is_relative_to(_REPOSITORY) or path.is_relative_to(Path(data_dir).expanduser().resolve()):
        raise _fail()
    return path


def _validated_identity(data_dir: Path, environment: Mapping[str, str]) -> Path:
    path = _identity_path(data_dir, environment)
    _secure_directory(path.parent)
    raw = _read_private(path, MAX_IDENTITY_BYTES).decode("ascii")
    lines = [line for line in raw.splitlines() if line and not line.startswith("#")]
    # Native identities only: plugin identities must never start arbitrary helpers.
    if len(lines) != 1 or not re.fullmatch(r"AGE-SECRET-KEY-(?:PQ-)?1[A-Z0-9]{20,16000}", lines[0]):
        raise _fail()
    return path


def _executable(name: str, environment: Mapping[str, str]) -> str:
    configured = environment.get(_EXECUTABLES[name]) or name
    if not isinstance(configured, str) or any(ord(character) < 32 for character in configured):
        raise _fail()
    if Path(configured).is_absolute():
        result = configured
    else:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", configured):
            raise _fail()
        result = shutil.which(configured, path=environment.get("PATH", os.environ.get("PATH", os.defpath)))
    if not result:
        raise _fail()
    path = Path(result).resolve(strict=True)
    mode = path.stat().st_mode
    if not stat.S_ISREG(mode) or mode & 0o022 or not os.access(path, os.X_OK):
        raise _fail()
    return str(path)


def _run(arguments: list[str], environment: Mapping[str, str], *, input_bytes: bytes = b"", stdout=None) -> bytes:
    child_environment = {"PATH": environment.get("PATH", os.defpath), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
    try:
        result = subprocess.run(
            arguments, input=input_bytes, stdout=stdout if stdout is not None else subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=15, check=False, shell=False, env=child_environment,
        )
    except (OSError, subprocess.SubprocessError):
        raise _fail() from None
    output = result.stdout if stdout is None else b""
    if result.returncode != 0 or len(output) > MAX_CIPHERTEXT_BYTES or len(result.stderr) > MAX_CIPHERTEXT_BYTES:
        raise _fail()
    return output


def _recipient(identity: Path, environment: Mapping[str, str]) -> str:
    recipient = _run([_executable("age-keygen", environment), "-y", str(identity)], environment).decode("ascii").strip()
    if not re.fullmatch(r"age1[a-z0-9]{20,8192}", recipient):
        raise _fail()
    return recipient


@contextmanager
def _lock(directory: Path, name: str):
    import fcntl

    if not re.fullmatch(r"\.[a-z0-9-]{1,100}\.lock", name):
        raise _fail()
    path = directory / name
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        metadata = os.fstat(descriptor)
        if (not stat.S_ISREG(metadata.st_mode) or stat.S_IMODE(metadata.st_mode) != 0o600
                or metadata.st_uid != os.getuid()):
            raise _fail()
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


@contextmanager
def vault_refresh_lock(platform: str, data_dir: Path):
    """Serialize an outbound OAuth rotation with a terminal reconnect; crash releases it."""
    try:
        _scope(platform, "oauth")
        directory = vault_dir(data_dir, create=True)
        with _lock(directory, f".{platform}-oauth-refresh.lock"):
            yield
    except (OSError, ValueError, ImportError, AttributeError):
        raise _fail() from None


def _credential_path(platform: str, purpose: str, data_dir: Path) -> Path:
    return vault_dir(data_dir) / f"{_scope(platform, purpose)}.age"


def _has(platform: str, purpose: str, data_dir: Path, environment: Mapping[str, str]) -> bool:
    try:
        path = _credential_path(platform, purpose, data_dir)
        _secure_directory(path.parent.parent)
        _secure_directory(path.parent)
        _metadata(path, MAX_CIPHERTEXT_BYTES)
        identity = _identity_path(data_dir, environment)
        _secure_directory(identity.parent)
        _metadata(identity, MAX_IDENTITY_BYTES)
        return True
    except (VaultError, OSError, ValueError, AttributeError):
        return False


def vault_has_token(platform: str, data_dir: Path, environment: Mapping[str, str]) -> bool:
    """Check private file metadata only; this does not test credential usability."""
    return _has(platform, "token", data_dir, environment)


def vault_has_oauth(platform: str, data_dir: Path, environment: Mapping[str, str]) -> bool:
    return _has(platform, "oauth", data_dir, environment)


def _token(value: object) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_TOKEN_BYTES or not re.fullmatch(r"[!-~]+", value):
        raise _fail()
    return value


def _oauth(platform: str, value: object) -> dict:
    if platform not in OAUTH_PLATFORMS or not isinstance(value, dict):
        raise _fail()
    allowed = {"client_id", "client_secret", "refresh_token", "access_token", "expires_at", "scope", "scopes",
               "refresh_state"}
    if set(value) - allowed or not {"client_id", "refresh_token"} <= value.keys():
        raise _fail()
    result = dict(value)
    for key in ("client_id", "refresh_token", "client_secret", "access_token"):
        if key in result:
            _token(result[key])
    if platform == "slack" and not result.get("client_secret"):
        raise _fail()
    expiry = result.get("expires_at")
    if "expires_at" in result and (type(expiry) not in {int, float} or not math.isfinite(expiry)
                                   or not 0 <= expiry <= 253402300799):
        raise _fail()
    if "scope" in result and (not isinstance(result["scope"], str) or len(result["scope"]) > 2048
                              or any(not 32 <= ord(character) <= 126 for character in result["scope"])):
        raise _fail()
    if "scopes" in result and (not isinstance(result["scopes"], list) or len(result["scopes"]) > 100
                               or any(not isinstance(scope, str) or not re.fullmatch(r"[!-~]{1,128}", scope)
                                      for scope in result["scopes"])):
        raise _fail()
    if "scope" in result and "scopes" in result:
        raise _fail()
    if "refresh_state" in result and result["refresh_state"] not in {"pending", "reauthorize"}:
        raise _fail()
    return result


def init_vault(data_dir: Path, environment: Mapping[str, str]) -> None:
    """Create a private native age identity outside the checkout and encrypted data."""
    temporary = None
    try:
        directory = vault_dir(data_dir, create=True)
        identity = _identity_path(data_dir, environment)
        _secure_directory(identity.parent, create=True)
        with _lock(identity.parent, ".identity-init.lock"):
            if identity.exists() or identity.is_symlink():
                _recipient(_validated_identity(data_dir, environment), environment)
                return
            if any(directory.glob("*.age")):
                # Existing encrypted backups require their original identity, never a replacement.
                raise _fail()
            descriptor, name = tempfile.mkstemp(prefix=".identity-", dir=identity.parent)
            temporary = Path(name)
            with os.fdopen(descriptor, "wb") as file:
                os.fchmod(file.fileno(), 0o600)
                _run([_executable("age-keygen", environment)], environment, stdout=file)
                file.flush()
                os.fsync(file.fileno())
            _metadata(temporary, MAX_IDENTITY_BYTES)
            _recipient(temporary, environment)
            # Exclusive publication: never replace a pre-existing identity.
            os.link(temporary, identity)
        _secure_directory(directory)
    except (OSError, ValueError, UnicodeError, AttributeError):
        raise _fail() from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _write(platform: str, purpose: str, value: object, data_dir: Path, environment: Mapping[str, str]) -> None:
    temporary = None
    try:
        scope = _scope(platform, purpose)
        value = _token(value) if purpose == "token" else _oauth(platform, value)
        plaintext = json.dumps({"version": 1, "platform": platform, "purpose": purpose,
                                "scope": scope, "value": value}, ensure_ascii=True, allow_nan=False).encode()
        if len(plaintext) > MAX_PLAINTEXT_BYTES:
            raise _fail()
        identity = _validated_identity(data_dir, environment)
        directory = vault_dir(data_dir, create=True)
        path = _credential_path(platform, purpose, data_dir)
        with _lock(directory, f".{scope}.lock"):
            if path.exists() or path.is_symlink():
                _metadata(path, MAX_CIPHERTEXT_BYTES)
            ciphertext = _run([_executable("age", environment), "--encrypt", "--recipient",
                               _recipient(identity, environment)], environment, input_bytes=plaintext)
            if not 0 < len(ciphertext) <= MAX_CIPHERTEXT_BYTES:
                raise _fail()
            descriptor, name = tempfile.mkstemp(prefix=".cipher-", dir=directory)
            temporary = Path(name)
            with os.fdopen(descriptor, "wb") as file:
                os.fchmod(file.fileno(), 0o600)
                file.write(ciphertext)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, path)
    except (OSError, ValueError, UnicodeError, AttributeError):
        raise _fail() from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _read(platform: str, purpose: str, data_dir: Path, environment: Mapping[str, str]):
    try:
        scope = _scope(platform, purpose)
        path = _credential_path(platform, purpose, data_dir)
        if not path.exists() and not path.is_symlink():
            return None
        _secure_directory(path.parent.parent)
        _secure_directory(path.parent)
        ciphertext = _read_private(path, MAX_CIPHERTEXT_BYTES)
        identity = _validated_identity(data_dir, environment)
        plaintext = _run([_executable("age", environment), "--decrypt", "--identity", str(identity)],
                         environment, input_bytes=ciphertext)
        if not 0 < len(plaintext) <= MAX_PLAINTEXT_BYTES:
            raise _fail()
        envelope = json.loads(plaintext)
        if (not isinstance(envelope, dict) or set(envelope) != {"version", "platform", "purpose", "scope", "value"}
                or type(envelope["version"]) is not int or envelope["version"] != 1
                or envelope["platform"] != platform or envelope["purpose"] != purpose or envelope["scope"] != scope):
            raise _fail()
        return _token(envelope["value"]) if purpose == "token" else _oauth(platform, envelope["value"])
    except (OSError, ValueError, UnicodeError, AttributeError, RecursionError):
        raise _fail() from None


def get_vault_token(platform: str, data_dir: Path, environment: Mapping[str, str]) -> str | None:
    return _read(platform, "token", data_dir, environment)


def set_vault_token(platform: str, token: str, data_dir: Path, environment: Mapping[str, str]) -> None:
    _write(platform, "token", token, data_dir, environment)


def get_vault_oauth(platform: str, data_dir: Path, environment: Mapping[str, str]) -> dict | None:
    return _read(platform, "oauth", data_dir, environment)


def set_vault_oauth(platform: str, bundle: dict, data_dir: Path, environment: Mapping[str, str]) -> None:
    _write(platform, "oauth", bundle, data_dir, environment)


def main() -> None:
    parser = argparse.ArgumentParser(description="프로모션 자격증명을 로컬 age 저장소에 암호화해 보관")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    commands.add_parser("set").add_argument("platform", choices=sorted(PLATFORMS))
    commands.add_parser("set-oauth").add_argument("platform", choices=sorted(OAUTH_PLATFORMS))
    options = parser.parse_args()
    try:
        from .config import Settings
        from dotenv import dotenv_values

        data_dir = Settings().data_dir
        environment = {key: value for key, value in dotenv_values(".env").items() if isinstance(value, str)}
        environment.update(os.environ)
        if options.command == "init":
            init_vault(data_dir, environment)
        else:
            if not sys.stdin.isatty() or not sys.stderr.isatty():
                raise VaultError("자격증명은 본인 터미널의 숨김 입력으로만 등록하세요.")
            if options.command == "set":
                set_vault_token(options.platform, getpass.getpass("토큰 (숨김 입력): "), data_dir, environment)
            else:
                with vault_refresh_lock(options.platform, data_dir):
                    bundle = {"client_id": getpass.getpass("OAuth client ID (숨김 입력): "),
                              "refresh_token": getpass.getpass("OAuth refresh token (숨김 입력): ")}
                    client_secret = getpass.getpass("OAuth client secret (공개 클라이언트면 비워 두기): ")
                    if client_secret:
                        bundle["client_secret"] = client_secret
                    set_vault_oauth(options.platform, bundle, data_dir, environment)
        print("프로모션 암호화 저장소 설정을 완료했습니다.")
    except (VaultError, OSError, ValueError, EOFError):
        parser.exit(2, "프로모션 암호화 저장소 설정을 완료하지 못했습니다. 도구·키·권한과 입력을 확인하세요.\n")


if __name__ == "__main__":
    main()
