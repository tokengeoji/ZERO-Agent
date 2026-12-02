"""Verify generated client commands without changing a real user's client configuration."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("connect_client", Path(__file__).parents[1] / "scripts/connect_client.py")
client = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(client)


@pytest.fixture
def launch():
    return {"command": "/path with space/uv", "args": ["--directory", "/project with space/ZERO", "run", "--frozen", "zero-mcp"],
            "env": {"DATA_DIR": "/project with space/ZERO/data"}}


def test_both_clients_preserve_paths_as_single_argv_and_forward_no_secret(launch, monkeypatch):
    monkeypatch.setattr(client.shutil, "which", lambda name: "/bin/" + name)
    codex = client.registration_command("codex", launch)
    claude = client.registration_command("claude", launch)
    assert codex[:4] == ["/bin/codex", "mcp", "add", "zero-agent"]
    assert claude.index("--transport") > claude.index("--env")
    for command in (codex, claude):
        assert command[command.index("--")+1:] == [launch["command"], *launch["args"]]
        assert "DATA_DIR=/project with space/ZERO/data" in command
        assert all("LLM_API_KEY" not in arg for arg in command)


def test_default_print_is_read_only(launch, monkeypatch, capsys):
    monkeypatch.setattr(client, "local_client_configuration", lambda: {"mcpServers": {"zero-agent": launch}})
    monkeypatch.setattr(client.subprocess, "run", lambda *a, **k: pytest.fail("Preview must not install"))
    monkeypatch.setattr(sys, "argv", ["connect_client.py", "codex"])
    client.main()
    assert json.loads(capsys.readouterr().out)["installed"] is False


def test_explicit_install_uses_no_shell_and_known_project(launch, monkeypatch):
    monkeypatch.setattr(client, "local_client_configuration", lambda: {"mcpServers": {"zero-agent": launch}})
    monkeypatch.setattr(client.shutil, "which", lambda name: "/bin/" + name)
    calls = []
    monkeypatch.setattr(client.subprocess, "run", lambda *args, **kwargs: calls.append((args, kwargs)))
    monkeypatch.setattr(sys, "argv", ["connect_client.py", "claude", "--scope", "user", "--install"])
    client.main()
    assert len(calls) == 1
    command, options = calls[0][0][0], calls[0][1]
    assert command[command.index("--scope") + 1] == "user"
    assert options["shell"] is False
    assert options["cwd"] == Path(__file__).resolve().parents[1]


def test_extra_secret_environment_is_rejected(launch):
    launch["env"]["API_AUTH_TOKEN"] = "synthetic-forbidden"
    with pytest.raises(ValueError):
        client.registration_command("codex", launch)
