import subprocess
from pathlib import Path

import pytest

from codeagent.git_changes import commit_staged, diff_for_path, list_changes, stage_path, unstage_path


def init_repo(path: Path) -> None:
    subprocess.run(["git", "init"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "codeagent@example.invalid"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "CodeAgent Tests"], cwd=path, check=True)
    (path / "hello.txt").write_text("before\n", encoding="utf-8")
    subprocess.run(["git", "add", "hello.txt"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=path, check=True, capture_output=True)


def test_lists_paths_with_spaces_and_untracked_files(tmp_path: Path) -> None:
    init_repo(tmp_path)
    (tmp_path / "file with spaces.txt").write_text("new\n", encoding="utf-8")
    (tmp_path / "hello.txt").write_text("after\n", encoding="utf-8")

    changes = list_changes(tmp_path)

    assert {item["path"] for item in changes} == {"hello.txt", "file with spaces.txt"}
    assert next(item for item in changes if item["path"] == "file with spaces.txt")["untracked"]


def test_diff_includes_tracked_and_untracked_content(tmp_path: Path) -> None:
    init_repo(tmp_path)
    (tmp_path / "hello.txt").write_text("after\n", encoding="utf-8")
    assert "-before" in diff_for_path(tmp_path, "hello.txt")
    assert "+after" in diff_for_path(tmp_path, "hello.txt")

    (tmp_path / "new.txt").write_text("brand new\n", encoding="utf-8")
    assert "+brand new" in diff_for_path(tmp_path, "new.txt")


def test_diff_works_before_first_commit(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "first.py").write_text("print('first')\\n", encoding="utf-8")

    assert "+print('first')" in diff_for_path(tmp_path, "first.py")


def test_stage_unstage_and_commit_only_staged_changes(tmp_path: Path) -> None:
    init_repo(tmp_path)
    (tmp_path / "hello.txt").write_text("after\n", encoding="utf-8")
    stage_path(tmp_path, "hello.txt")
    assert list_changes(tmp_path)[0]["staged"]
    unstage_path(tmp_path, "hello.txt")
    assert not list_changes(tmp_path)[0]["staged"]
    stage_path(tmp_path, "hello.txt")
    output = commit_staged(tmp_path, "update hello")
    assert "update hello" in output
    assert list_changes(tmp_path) == []


def test_git_operations_reject_workspace_escape(tmp_path: Path) -> None:
    init_repo(tmp_path)
    with pytest.raises(Exception):
        stage_path(tmp_path, "../outside.txt")
