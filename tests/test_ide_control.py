import pytest

from codeagent.ide_control import IDEControlClient, IDEControlError


def test_ide_config_requires_token(monkeypatch):
    monkeypatch.delenv("CODEAGENT_UNITY_TOKEN", raising=False)
    with pytest.raises(IDEControlError, match="token is missing"):
        IDEControlClient._config("unity")


def test_ide_config_rejects_non_loopback(monkeypatch):
    monkeypatch.setenv("CODEAGENT_UNITY_URL", "http://192.168.1.20:47831")
    monkeypatch.setenv("CODEAGENT_UNITY_TOKEN", "secret")
    with pytest.raises(ValueError, match="loopback"):
        IDEControlClient._config("unity")


def test_ide_config_uses_loopback_and_token(monkeypatch):
    monkeypatch.setenv("CODEAGENT_VSCODE_URL", "http://127.0.0.1:47832")
    monkeypatch.setenv("CODEAGENT_VSCODE_TOKEN", "secret")
    assert IDEControlClient._config("vscode") == ("http://127.0.0.1:47832", "secret")


def test_command_allowlist_rejects_arbitrary_command(monkeypatch):
    monkeypatch.setenv("CODEAGENT_UNITY_TOKEN", "secret")
    with pytest.raises(ValueError, match="not allowlisted"):
        import asyncio
        asyncio.run(IDEControlClient().execute("unity", "unity.execute_shell", {"command": "whoami"}))


def test_unknown_adapter_is_rejected():
    with pytest.raises(ValueError, match="Unsupported IDE"):
        IDEControlClient._config("unknown")


def test_mutating_command_requires_operator_permission(monkeypatch):
    monkeypatch.setenv("CODEAGENT_UNITY_TOKEN", "secret")
    import asyncio
    with pytest.raises(PermissionError, match="--allow-write"):
        asyncio.run(IDEControlClient().execute("unity", "unity.gameobject.create", {"name": "Enemy"}))



def test_vscode_breakpoint_commands_are_allowlisted_and_mutations_are_gated(monkeypatch):
    import asyncio

    monkeypatch.setenv("CODEAGENT_VSCODE_TOKEN", "secret")
    with pytest.raises(PermissionError, match="--allow-write"):
        asyncio.run(IDEControlClient().execute(
            "vscode", "vscode.debug.breakpoints.add",
            {"approved": True, "file": "src/main.py", "line": 12}))
