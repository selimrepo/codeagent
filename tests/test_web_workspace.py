from pathlib import Path

from fastapi.testclient import TestClient

from codeagent.web_workspace import create_app


def test_workspace_api_conversations_and_file_conflict(tmp_path: Path, monkeypatch):
    (tmp_path / "hello.py").write_text("print('hello')\n", encoding="utf-8")
    monkeypatch.setenv("CODEAGENT_ALLOW_WRITE", "true")
    client = TestClient(create_app(tmp_path))
    assert client.get("/api/health").status_code == 200
    file_data = client.get("/api/file", params={"path": "hello.py"}).json()
    assert file_data["content"] == "print('hello')\n"
    conflict = client.put("/api/file", params={"path": "hello.py"},
                          json={"content": "changed", "expected_sha256": "0" * 64})
    assert conflict.status_code == 409
    saved = client.put("/api/file", params={"path": "hello.py"},
                       json={"content": "print('changed')\n", "expected_sha256": file_data["sha256"]})
    assert saved.status_code == 200
    assert (tmp_path / "hello.py").read_text(encoding="utf-8") == "print('changed')\n"
    convo = client.post("/api/conversations", json={"title": "Test"}).json()
    assert client.get(f"/api/conversations/{convo['id']}/messages").json() == []


def test_workspace_blocks_escape_and_sensitive_files(tmp_path: Path):
    (tmp_path / ".env").write_text("SECRET=1", encoding="utf-8")
    client = TestClient(create_app(tmp_path))
    assert client.get("/api/file", params={"path": ".env"}).status_code == 403
    assert client.get("/api/file", params={"path": "../outside"}).status_code == 403


def test_terminal_is_opt_in(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("CODEAGENT_WEB_ENABLE_TERMINAL", raising=False)
    client = TestClient(create_app(tmp_path))
    assert client.post("/api/terminal", json={"command": "python --version"}).status_code == 403
