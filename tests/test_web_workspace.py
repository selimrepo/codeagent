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
    (tmp_path / ".env.local").write_text("SECRET=2", encoding="utf-8")
    client = TestClient(create_app(tmp_path))
    assert client.get("/api/file", params={"path": ".env"}).status_code == 403
    assert client.get("/api/file", params={"path": ".env.local"}).status_code == 403
    assert client.get("/api/file", params={"path": "../outside"}).status_code == 403


def test_terminal_is_opt_in(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("CODEAGENT_WEB_ENABLE_TERMINAL", raising=False)
    client = TestClient(create_app(tmp_path))
    assert client.post("/api/terminal", json={"command": "python --version"}).status_code == 403



def test_conversations_survive_app_restart(tmp_path: Path):
    client = TestClient(create_app(tmp_path))
    created = client.post("/api/conversations", json={"title": "Persistent"}).json()
    second_client = TestClient(create_app(tmp_path))
    rows = second_client.get("/api/conversations").json()
    assert any(row["id"] == created["id"] and row["title"] == "Persistent" for row in rows)


def test_patch_hunk_parser_keeps_file_headers_and_separate_hunks():
    from codeagent.web_workspace import _patch_sections

    diff = (
        "diff --git a/src/a.py b/src/a.py\n"
        "index 1111111..2222222 100644\n"
        "--- a/src/a.py\n"
        "+++ b/src/a.py\n"
        "@@ -1,2 +1,2 @@\n"
        " a\n"
        "-b\n"
        "+B\n"
        "@@ -10,2 +10,2 @@\n"
        " x\n"
        "-y\n"
        "+Y\n"
    )
    sections = _patch_sections(diff)
    assert len(sections) == 1
    assert sections[0]["path"] == "src/a.py"
    assert len(sections[0]["hunks"]) == 2
    assert sections[0]["hunks"][1].startswith("@@ -10,2 +10,2 @@")



def test_patch_hunk_selection_persists_only_accepted_hunks(tmp_path: Path):
    import hashlib
    import json

    run_id = "a" * 32
    patch_id = "b" * 32
    engineering = tmp_path / ".codeagent" / "engineering"
    patch_dir = engineering / run_id / "patches"
    patch_dir.mkdir(parents=True)
    diff = (
        "diff --git a/src/a.py b/src/a.py\n"
        "index 1111111..2222222 100644\n"
        "--- a/src/a.py\n"
        "+++ b/src/a.py\n"
        "@@ -1,2 +1,2 @@\n"
        " a\n"
        "-b\n"
        "+B\n"
        "@@ -10,2 +10,2 @@\n"
        " x\n"
        "-y\n"
        "+Y\n"
    )
    patch = {"id": patch_id, "diff": diff, "sha256": hashlib.sha256(diff.encode()).hexdigest(),
             "base_head": "NO_GIT_HEAD", "status": "pending"}
    (patch_dir / f"{patch_id}.json").write_text(json.dumps(patch), encoding="utf-8")
    state = {"id": run_id, "patch_id": patch_id, "phase": "awaiting_approval", "task": "test"}
    (engineering / f"{run_id}.json").write_text(json.dumps(state), encoding="utf-8")

    client = TestClient(create_app(tmp_path))
    detail = client.get(f"/api/patches/{run_id}").json()
    assert len(detail["hunks"]) == 2
    selected = client.post(f"/api/patches/{run_id}/selection", json={"accepted_hunks": [1]})
    assert selected.status_code == 200
    updated = json.loads((patch_dir / f"{patch_id}.json").read_text(encoding="utf-8"))
    assert "@@ -10,2 +10,2 @@" in updated["diff"]
    assert "@@ -1,2 +1,2 @@" not in updated["diff"]
    assert updated["selected_hunks"] == [0]



def test_workspace_rejects_non_loopback_host_header(tmp_path: Path):
    client = TestClient(create_app(tmp_path))
    response = client.get("/api/health", headers={"host": "attacker.example"})
    assert response.status_code == 403



def test_monaco_is_served_locally_and_health_reports_offline_readiness(tmp_path: Path):
    from pathlib import Path as LocalPath

    client = TestClient(create_app(tmp_path))
    package_web = LocalPath(__file__).resolve().parents[1] / "src" / "codeagent" / "web"
    loader = package_web / "vendor" / "monaco" / "vs" / "loader.js"
    health = client.get("/api/health").json()
    assert health["editor"]["name"] == "Monaco"
    assert health["editor"]["offline_ready"] is loader.is_file()
    if loader.is_file():
        response = client.get("/")
        assert response.status_code == 200
        assert "cdnjs.cloudflare.com" not in response.text
        assert 'src="/vendor/monaco/vs/loader.js"' in response.text
        assert client.get("/vendor/monaco/vs/loader.js").status_code == 200
    else:
        assert client.get("/").status_code == 503


def test_desktop_launcher_is_independent_of_tkinter():
    import inspect
    from pathlib import Path
    from codeagent import desktop

    source = inspect.getsource(desktop)
    assert "import tkinter" not in source.casefold()
    assert "from tkinter" not in source.casefold()
    assert "codex_ui" not in source
    assert "webview.create_window" in source
    desktop_entry = Path(__file__).resolve().parents[1] / "scripts" / "desktop_entry.py"
    entry_source = desktop_entry.read_text(encoding="utf-8")
    assert "codeagent.desktop" in entry_source
    assert "tk_gui" not in entry_source and "codex_ui" not in entry_source
